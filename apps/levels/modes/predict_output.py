"""Predict the output: students read a fixed snippet and predict what it does.

Config (``Level.mode_config``):

- ``snippet``: the block program students read (shown as blocks, or as Python with </>).
- ``inputs``: optional input tapes for the snippet; without it the level's own inputs are used.
- ``answer_type``: ``"final"`` (the values on each output tape) or ``"steps"`` (a trace table:
  the values of the ``track``ed variables each time one of them changes).
- ``track``: variable names for the ``"steps"`` table.
- ``prompt``: optional question shown to the student.

The expected answer is never typed by the teacher: it is computed by running the snippet in
the engine (in-process, like the schema's solution check, because the teacher authored it).
Answers are normalised (whitespace, case, list brackets and separators, quotes) before
comparing, and a wrong prediction reports the first step where it diverges, tagged with the
concept of the block that ran there. Hints are conceptual and never give values.
"""

from __future__ import annotations

import copy
import re

from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError

from apps.engine import blocks as B
from apps.engine.interpreter import Status, run
from apps.engine.program import Issue, is_scalar, validate_program
from apps.engine.pycode import PythonConversionError, _literal, from_python, program_to_python
from contracts.diagnosis import BLOCK_CONCEPTS, Concept, ErrorType

from .base import Mode, Outcome
from .registry import register

FINAL = "final"
STEPS = "steps"
ANSWER_TYPES = {FINAL: "Final output (the values on each output tape)", STEPS: "Step-by-step table (values of chosen variables)"}

MAX_TRACK = 3
MAX_ROWS = 40  # a longer trace table is not a reasonable exercise
MAX_INPUT_VALUES = 50
MAX_CELL = 100
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

# The contract's ErrorType for "misread the program". Until contracts/diagnosis.py has
# COMPREHENSION_ERROR, wrong predictions are classified as WRONG_OUTPUT; the outcome details
# still say "comprehension_error" and carry the concept.
COMPREHENSION_ERROR = getattr(ErrorType, "COMPREHENSION_ERROR", ErrorType.WRONG_OUTPUT)

# Most specific first: the concept a wrong prediction is tagged with.
CONCEPT_PRIORITY = (Concept.LOOP, Concept.CONDITIONAL, Concept.OPERATOR, Concept.VARIABLE, Concept.SEQUENCE)

HINTS = {
    Concept.LOOP: "Follow the loop one pass at a time. How many times does its body run, and what changes on each pass?",
    Concept.CONDITIONAL: "Check the condition with the values at that moment. Is it true or false, and which branch runs?",
    Concept.OPERATOR: "Work the calculation out one operation at a time. Remember: // keeps only the whole part, % is the remainder.",
    Concept.VARIABLE: "A variable only keeps its latest value. What does it hold just before that block runs?",
    Concept.SEQUENCE: "Blocks run from top to bottom, one at a time. Follow them in order and keep track of every value.",
}


# --- normalising answers ------------------------------------------------------------


def normalize_value(value) -> str:
    """One value as a comparable string: case and spacing ignored, quotes dropped, types kept (4 != 4.0)."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    text = " ".join(str(value).split())
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = " ".join(text[1:-1].split())
    return text.casefold()


def split_values(text: str) -> list[str]:
    """'[1, 2, 3]', '1,2,3', '1 2 3', '"a b", c' -> normalised values. Quotes protect separators."""
    text = text.strip()
    if len(text) >= 2 and text[0] + text[-1] in ("[]", "()"):
        text = text[1:-1]
    any_comma = "," in re.sub(r"\"[^\"]*\"|'[^']*'", "", text)  # a comma outside quotes
    separators = {","} if any_comma else {" ", "\t", "\n", "\r"}
    tokens: list[str] = []
    current, quote = "", None
    for ch in text:
        if quote:
            current += ch
            quote = None if ch == quote else quote
        elif ch in "\"'":
            quote = ch
            current += ch
        elif ch in separators:
            tokens.append(current)
            current = ""
        else:
            current += ch
    tokens.append(current)
    if not any_comma:
        tokens = [t for t in tokens if t.strip()]
    elif all(not t.strip() for t in tokens):
        return []
    return [normalize_value(t) for t in tokens]


def _cells(row) -> list[str]:
    if isinstance(row, list):
        return [normalize_value(cell)[:MAX_CELL] if isinstance(cell, str) else normalize_value(cell) for cell in row]
    if isinstance(row, str):
        return split_values(row[: MAX_CELL * MAX_TRACK])
    return []


# --- running the snippet -------------------------------------------------------------


def _inputs(config: dict, spec) -> list[list]:
    return config["inputs"] if "inputs" in config else spec.inputs


def run_snippet(config: dict, spec) -> dict:
    """The engine's result for the snippet on the configured inputs (the only source of truth)."""
    limits = settings.ENGINE_SANDBOX
    return run(
        copy.deepcopy(config["snippet"]),
        copy.deepcopy(_inputs(config, spec)),
        [[] for _ in spec.expected_outputs],
        allowed=spec.allowed,
        limits={"max_steps": limits["MAX_STEPS"], "max_output_items": limits["MAX_OUTPUT_ITEMS"]},
    )


def expected_final(result: dict) -> list[list]:
    return [tape["actual"] for tape in result["tapes"]["outputs"]]


def expected_steps(result: dict, track: list[str]) -> list[tuple[list[str], str | None]]:
    """Trace-table rows: (tracked values, block that set them), one per change of a tracked variable."""
    rows: list[tuple[list[str], str | None]] = []
    last = None
    for snap in result["trace"]:
        values = snap["vars"]
        if not any(name in values for name in track):
            continue
        row = [normalize_value(values[name]) if name in values else "" for name in track]
        if row != last:
            rows.append((row, snap.get("block")))
            last = row
    return rows


def _write_block(result: dict, tape: int, position: int) -> str | None:
    """The block that wrote value `position` (0-based) of output `tape`, from the trace."""
    for snap in result["trace"]:
        if snap["out"][tape] > position:
            return snap.get("block")
    return None


# --- concepts -------------------------------------------------------------------------


def _children(node: dict):
    for child in node.get("args", {}).values():
        if isinstance(child, dict):
            yield child
    for body in B.BLOCKS[node["type"]].bodies:
        yield from node.get(body) or []


def _path_to(nodes: list, block_id: str) -> list[dict] | None:
    for node in nodes:
        if node.get("id") == block_id:
            return [node]
        below = _path_to(list(_children(node)), block_id)
        if below:
            return [node, *below]
    return None


def _types(node: dict) -> set[str]:
    found = {node["type"]}
    for child in _children(node):
        found |= _types(child)
    return found


def _most_specific(types: set[str]) -> Concept:
    concepts = set().union(*(BLOCK_CONCEPTS.get(t, frozenset()) for t in types)) if types else set()
    return next((c for c in CONCEPT_PRIORITY if c in concepts), Concept.SEQUENCE)


def concept_for(snippet: list, block_id: str | None) -> Concept:
    """The concept to blame for a misprediction at `block_id`.

    The innermost loop or `if` around the block wins (that is what changes the flow); otherwise
    the most specific concept among the block's own parts (e.g. a `math` inside a `write`).
    """
    path = _path_to(snippet, block_id) if block_id else None
    if not path:
        return _most_specific(set().union(*(_types(n) for n in snippet)) if snippet else set())
    for node in reversed(path[:-1]):
        if node["type"] in ("while", "repeat"):
            return Concept.LOOP
        if node["type"] == "if":
            return Concept.CONDITIONAL
    target = path[-1]
    if target["type"] in ("if", "while", "repeat"):
        return _most_specific({target["type"]})
    parts = {t for child in target.get("args", {}).values() if isinstance(child, dict) for t in _types(child)}
    concept = _most_specific(parts)
    if concept == Concept.SEQUENCE and target["type"] == "set":
        return Concept.VARIABLE
    return concept


# --- teacher form -----------------------------------------------------------------------


class PredictOutputConfigForm(forms.Form):
    prompt = forms.CharField(
        required=False, max_length=500, widget=forms.Textarea(attrs={"rows": 2}), help_text="Optional question students see."
    )
    snippet_code = forms.CharField(
        label="Snippet (Python)",
        help_text="The program students read. It uses only the allowed blocks. Students can't change what runs.",
        widget=forms.Textarea(attrs={"rows": 6, "class": "mono code-input", "spellcheck": "false"}),
    )
    inputs = forms.CharField(
        required=False,
        label="Input values",
        help_text="One tape per line (line 1 is CT_INPUT_1). Blank = the level's input tapes.",
        widget=forms.Textarea(attrs={"rows": 2, "class": "mono", "spellcheck": "false"}),
    )
    answer_type = forms.ChoiceField(choices=list(ANSWER_TYPES.items()), initial=FINAL, label="Students predict")
    track = forms.CharField(
        required=False,
        label="Variables in the table",
        help_text=f"For the step-by-step table: up to {MAX_TRACK} variable names, comma-separated.",
    )


@register
class PredictOutputMode(Mode):
    name = "predict_output"
    label = "Predict the output"
    description = "Students read a program and predict its output, or fill in a step-by-step table. The engine computes the answer."
    ui = "modes/predict_output.js"
    config_form = PredictOutputConfigForm
    config_schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["snippet", "answer_type"],
        "properties": {
            "snippet": {"type": "program"},
            "inputs": {"type": "array", "maxItems": B.MAX_TAPES, "items": {"type": "array", "maxItems": MAX_INPUT_VALUES}},
            "answer_type": {"type": "string", "enum": [FINAL, STEPS]},
            "track": {"type": "array", "maxItems": MAX_TRACK, "items": {"type": "string", "minLength": 1, "maxLength": B.MAX_VAR_LENGTH}},
            "prompt": {"type": "string", "maxLength": 500},
        },
    }
    error_types = {"correct": None, "misread": COMPREHENSION_ERROR, "blank": ErrorType.EMPTY_PROGRAM}

    # --- config ---------------------------------------------------------------

    def check_config(self, config, spec):
        issues: list[Issue] = []
        inputs = _inputs(config, spec)
        for i, tape in enumerate(config.get("inputs", [])):
            for j, value in enumerate(tape):
                if not is_scalar(value):
                    issues.append(Issue(f"inputs[{i}][{j}]", "tape values must be numbers, text or true/false"))
        if not config["snippet"]:
            issues.append(Issue("snippet", "the snippet has no blocks"))
        if issues:
            return issues
        issues = validate_program(
            config["snippet"], n_inputs=len(inputs), n_outputs=len(spec.expected_outputs), allowed=spec.allowed, root="snippet"
        )
        if issues:
            return issues

        track = config.get("track", [])
        if config["answer_type"] == STEPS:
            if not track:
                return [Issue("track", "choose at least one variable for the step-by-step table")]
            bad = [name for name in track if not IDENTIFIER.fullmatch(name)]
            if bad:
                return [Issue("track", f"not a variable name: {', '.join(bad)}")]

        result = run_snippet(config, spec)
        if result["status"] not in (Status.PASSED, Status.FAILED):
            error = result["error"] or {}
            return [Issue("snippet", f"the snippet must run without errors; it stops with {error.get('type')}: {error.get('message')}")]
        if config["answer_type"] == FINAL:
            outputs = expected_final(result)
            if not any(outputs):
                return [Issue("snippet", "the snippet writes nothing, so there is nothing to predict")]
            if outputs == [list(t) for t in spec.expected_outputs]:
                return [Issue("snippet", "the level's expected output tapes equal the snippet's output, and the game screen shows them: change the level's tapes")]
        else:
            if result["trace_truncated"]:
                return [Issue("snippet", "the snippet runs too long for a step-by-step table")]
            rows = expected_steps(result, track)
            missing = [name for name in track if name not in result["variables"]]
            if missing:
                return [Issue("track", f"the snippet never sets {', '.join(missing)}")]
            if len(rows) > MAX_ROWS:
                return [Issue("track", f"the table would have {len(rows)} rows; keep it to {MAX_ROWS}")]
        return []

    def form_initial(self, config, spec):
        initial = {"prompt": config.get("prompt", ""), "answer_type": config.get("answer_type", FINAL)}
        if config.get("snippet"):
            initial["snippet_code"] = program_to_python(config["snippet"])
        if "inputs" in config:
            initial["inputs"] = "\n".join(", ".join(_literal(v) for v in tape) or "[]" for tape in config["inputs"])
        if config.get("track"):
            initial["track"] = ", ".join(config["track"])
        return initial

    def config_from_form(self, cleaned_data, spec):
        from apps.levels.forms import parse_tapes  # forms imports the modes: import here, not at the top

        config: dict = {"answer_type": cleaned_data["answer_type"]}
        prompt = (cleaned_data.get("prompt") or "").strip()
        if prompt:
            config["prompt"] = prompt
        text = cleaned_data.get("inputs") or ""
        if text.strip():
            config["inputs"] = list(parse_tapes(text, "CT_INPUT").values())
        n_inputs = len(_inputs(config, spec))
        try:
            config["snippet"], _ = from_python(
                cleaned_data.get("snippet_code") or "",
                n_inputs=n_inputs,
                n_outputs=len(spec.expected_outputs),
                allowed=spec.allowed,
                labels={block.type: block.label for block in spec.blocks},
            )
        except PythonConversionError as exc:
            raise ValidationError({"snippet_code": str(exc)}) from exc
        track = [name.strip() for name in (cleaned_data.get("track") or "").split(",") if name.strip()]
        if track:
            config["track"] = track
        problems = self.validate(config, spec)
        if problems:
            field = {"track": "track", "inputs": "inputs"}.get(problems[0].path.split(".")[0].split("[")[0], "snippet_code")
            raise ValidationError({field: [issue.message for issue in problems]})
        return config

    def public_config(self, config, spec):
        """Never the expected answer: only what the answer form needs."""
        data = {"answer_type": config["answer_type"], "outputs": [f"CT_OUTPUT_{i + 1}" for i in range(len(spec.expected_outputs))]}
        if config.get("prompt"):
            data["prompt"] = config["prompt"]
        if config["answer_type"] == STEPS:
            data["track"] = list(config.get("track", []))
        if "inputs" in config:
            data["inputs"] = config["inputs"]  # the snippet's inputs are part of the question
        return data

    def snippet(self, config, spec):
        return config["snippet"]

    # --- the validator ----------------------------------------------------------

    def check(self, config, spec, data):
        result = run_snippet(config, spec)
        if config["answer_type"] == FINAL:
            return self._check_final(config, result, data.get("answer"))
        return self._check_steps(config, result, data.get("table"))

    def _misread(self, config, block_id, step: int, where: str, steps: int) -> Outcome:
        concept = concept_for(config["snippet"], block_id)
        return Outcome(
            "misread",
            f"Your prediction first differs at {where}.",
            steps=steps,
            details={"error_type": "comprehension_error", "concept": concept.value, "step": step, "where": where, "block": block_id},
        )

    def _check_final(self, config, result, answer) -> Outcome:
        expected = [[normalize_value(v) for v in tape] for tape in expected_final(result)]
        if isinstance(answer, str):
            answer = [answer]
        if not isinstance(answer, list):
            answer = []
        predicted = [split_values(a[:2000]) if isinstance(a, str) else [] for a in answer[: len(expected)]]
        predicted += [[] for _ in range(len(expected) - len(predicted))]
        if not any(predicted):
            return Outcome("blank", "Type your prediction first.")
        for t, (want, got) in enumerate(zip(expected, predicted)):
            for p in range(max(len(want), len(got))):
                if p >= len(want) or p >= len(got) or want[p] != got[p]:
                    block = _write_block(result, t, p) if p < len(want) else _write_block(result, t, len(want) - 1)
                    where = f"value {p + 1} of CT_OUTPUT_{t + 1}"
                    return self._misread(config, block, p + 1, where, result["steps"])
        return Outcome("correct", steps=result["steps"])

    def _check_steps(self, config, result, table) -> Outcome:
        expected = expected_steps(result, config.get("track", []))
        rows = [_cells(row) for row in table[:MAX_ROWS * 2]] if isinstance(table, list) else []
        while rows and not any(rows[-1]):
            rows.pop()  # empty rows at the end of the table don't count
        if not rows:
            return Outcome("blank", "Fill in the table first.")
        for i in range(max(len(expected), len(rows))):
            if i >= len(expected) or i >= len(rows) or expected[i][0] != rows[i]:
                block = expected[min(i, len(expected) - 1)][1] if expected else None
                return self._misread(config, block, i + 1, f"step {i + 1} of the table", result["steps"])
        return Outcome("correct", steps=result["steps"])

    def summary(self, outcome, result):
        if outcome.name == "correct":
            return {"text": "Spot on! You traced the program exactly.", "mood": "happy"}
        if outcome.name == "blank":
            return {"text": outcome.message, "mood": "neutral"}
        concept = Concept(outcome.details["concept"])
        return {"text": f"{outcome.message} {HINTS[concept]}", "mood": "neutral"}
