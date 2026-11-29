"""fill_condition mode: the teacher's program has gaps where conditions go; the student fills them.

The teacher writes the program in Python with ``...`` as the condition of each ``if``/``while``
to fill (``if ...:``). Each gap gets either a list of choices or a small builder
(variable / operator / value). Students pick or assemble a condition for every gap; the
program then runs on every test case (the level's own tapes are case 1). A case passes when
the outputs equal the ones the teacher's conditions give.

Config (``Level.mode_config``)::

    prompt   optional text
    snippet  block program; the gap blocks have no "condition"
    slots    one per gap, in program order:
             {"block": id, "kind": "choices", "choices": [condition block, ...], "answer": i}
             {"block": id, "kind": "builder", "variables": [...], "operators": [...],
              "values": [...], "answer": {"variable": i, "op": j, "value": k}}
    cases    extra test cases: [{"inputs": [[...], ...], "expected": [[...], ...]}]

Student payload: ``{"conditions": [{"choice": i} | {"variable": i, "op": j, "value": k}, ...]}``.

The answers never leave the server: the browser gets the snippet with its gaps, the choices
as text (sorted, so their order says nothing) and the builder pieces. Feedback names the case
that failed and the gap to look at, never the condition.

Programs run in-process on the step-limited interpreter: every piece of them (snippet, choices,
builder parts) is written by the teacher, like a level's reference solution.
"""

from __future__ import annotations

import ast
import copy
import json

from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError

from apps.engine import blocks as B
from apps.engine import interpreter
from apps.engine.program import IDENTIFIER_RE, Issue, is_scalar, validate_program
from apps.engine.pycode import PythonConversionError, from_python, program_to_python
from contracts.diagnosis import ErrorType

from .base import Mode, Outcome
from .registry import register

GAP_TYPES = ("if", "while")
MAX_SLOTS = 6
MAX_CHOICES = 8
MAX_PIECES = 10  # per builder list
MAX_CASES = 10
CHOICES, BUILDER = "choices", "builder"


# --- programs with gaps -------------------------------------------------------------------


def _statements(program):
    """Every statement node, in program order (pre-order)."""
    for node in program if isinstance(program, list) else []:
        if isinstance(node, dict):
            yield node
            for key in ("body", "else"):
                yield from _statements(node.get(key) or [])


def gaps(program) -> list[dict]:
    """The if/while blocks whose condition is missing, in program order."""
    return [n for n in _statements(program) if n.get("type") in GAP_TYPES and "condition" not in (n.get("args") or {})]


def fill(snippet: list, slots: list, conditions: list) -> list:
    """A copy of `snippet` with conditions[i] in slots[i]'s gap."""
    program = copy.deepcopy(snippet)
    by_id = {n.get("id"): n for n in _statements(program)}
    for slot, condition in zip(slots, conditions):
        by_id[slot["block"]].setdefault("args", {})["condition"] = copy.deepcopy(condition)
    return program


def _reid(node, prefix: str):
    """Give a condition block (and its children) ids that can't clash with the snippet's."""
    if not isinstance(node, dict):
        return node
    node = dict(node)
    if node.get("id"):
        node["id"] = f"{prefix}{node['id']}"
    node["args"] = {k: _reid(v, prefix) for k, v in (node.get("args") or {}).items()}
    return node


def condition_text(node) -> str:
    """A condition block as Python, e.g. ``x > 0``."""
    line = program_to_python([{"type": "if", "params": {}, "args": {"condition": node}, "body": []}]).splitlines()[0]
    return line[len("if ") : -1]


def literal_text(value) -> str:
    return json.dumps(value, ensure_ascii=False) if isinstance(value, str) else str(value)


def _index(value, items) -> int | None:
    ok = isinstance(value, int) and not isinstance(value, bool) and 0 <= value < len(items)
    return value if ok else None


def condition_for(slot: dict, answer, n: int) -> dict | None:
    """The condition block an answer (payload shape) stands for, or None if it isn't one."""
    if not isinstance(answer, dict):
        return None
    if slot["kind"] == CHOICES:
        i = _index(answer.get("choice"), slot["choices"])
        return slot["choices"][i] if i is not None else None
    v = _index(answer.get("variable"), slot["variables"])
    o = _index(answer.get("op"), slot["operators"])
    k = _index(answer.get("value"), slot["values"])
    if None in (v, o, k):
        return None
    value = slot["values"][k]
    return {
        "id": f"g{n}c",
        "type": "compare",
        "params": {"op": slot["operators"][o]},
        "args": {
            "left": {"id": f"g{n}v", "type": "variable", "params": {"var": slot["variables"][v]}, "args": {}},
            "right": {"id": f"g{n}k", "type": "text" if isinstance(value, str) else "number", "params": {"value": value}, "args": {}},
        },
    }


def answer_payload(slot: dict) -> dict:
    """The teacher's answer for a slot, in the shape a student sends."""
    return {"choice": slot["answer"]} if slot["kind"] == CHOICES else dict(slot["answer"])


def all_cases(config: dict, spec) -> list[dict]:
    return [{"inputs": spec.inputs, "expected": spec.expected_outputs}, *config.get("cases", [])]


def run_case(program: list, case: dict) -> dict:
    engine = settings.ENGINE_SANDBOX
    limits = {"max_steps": engine["MAX_STEPS"], "max_output_items": engine["MAX_OUTPUT_ITEMS"]}
    return interpreter.run(program, case["inputs"], case["expected"], limits=limits)


def outputs_of(program: list, inputs: list, n_outputs: int) -> tuple[list | None, str]:
    """(output tapes, "") when the program runs to the end, else (None, why it stopped)."""
    result = run_case(program, {"inputs": inputs, "expected": [[] for _ in range(n_outputs)]})
    if result["status"] in ("passed", "failed"):
        return [tape["actual"] for tape in result["tapes"]["outputs"]], ""
    error = result.get("error") or {}
    return None, f"{error.get('type') or result['status']}: {error.get('message', '')}".strip(": ")


# --- the teacher's form --------------------------------------------------------------------


SLOTS_HELP = (
    "One line per gap (…), in order. Choices: x > 0* | x >= 0 | x < 0 (mark the right one with *). "
    "Builder: build: x, total | >, >=, < | 0, 10 | x > 0 (variables | operators | values | the right condition)."
)


class FillConditionConfigForm(forms.Form):
    prompt = forms.CharField(
        required=False, max_length=500, widget=forms.Textarea(attrs={"rows": 2}), help_text="What students should make the program do."
    )
    snippet_code = forms.CharField(
        label="Program (Python)",
        help_text="Write ... for each condition to fill in, e.g. `if ...:` or `while ...:`.",
        widget=forms.Textarea(attrs={"rows": 7, "class": "mono code-input", "spellcheck": "false"}),
    )
    slots_text = forms.CharField(
        label="Gaps", help_text=SLOTS_HELP, widget=forms.Textarea(attrs={"rows": 3, "class": "mono", "spellcheck": "false"})
    )
    cases_text = forms.CharField(
        required=False,
        label="More test cases",
        help_text="One per line: the input values (separate input tapes with ;). The level's own tapes are always case 1. "
        "Expected outputs come from the right conditions.",
        widget=forms.Textarea(attrs={"rows": 3, "class": "mono", "spellcheck": "false"}),
    )


def _parse_condition(text: str, spec) -> dict:
    try:
        program, _ = from_python(f"if {text}:\n    pass\n", n_inputs=len(spec.inputs), n_outputs=len(spec.expected_outputs))
    except PythonConversionError as exc:
        raise ValueError(f"`{text}`: {exc}") from None
    if len(program) != 1 or program[0]["type"] != "if" or "condition" not in program[0]["args"]:
        raise ValueError(f"`{text}` is not a condition")
    return program[0]["args"]["condition"]


def _parse_choices(line: str, n: int, spec) -> dict:
    texts = [t.strip() for t in line.split("|")]
    if any(not t for t in texts):
        raise ValueError("empty choice between |")
    starred = [i for i, t in enumerate(texts) if t.startswith("*") or t.endswith("*")]
    if len(starred) != 1:
        raise ValueError("mark exactly one choice, the right one, with *")
    texts = [t.strip("*").strip() for t in texts]
    if len(texts) < 2:
        raise ValueError("give at least two choices")
    if len(texts) > MAX_CHOICES:
        raise ValueError(f"at most {MAX_CHOICES} choices")
    parsed = [_parse_condition(t, spec) for t in texts]
    shown = [condition_text(c) for c in parsed]
    if len(set(shown)) != len(shown):
        raise ValueError("two choices are the same")
    right = shown[starred[0]]
    order = sorted(range(len(parsed)), key=lambda i: shown[i])  # the right one's place says nothing
    choices = [_reid(parsed[i], f"s{n}c{j}_") for j, i in enumerate(order)]
    return {"kind": CHOICES, "choices": choices, "answer": [shown[i] for i in order].index(right)}


def _split_list(text: str, *, values: bool = False) -> list:
    tokens = [t.strip() for t in text.replace(" ", ",").split(",")] if not values else [t.strip() for t in text.split(",")]
    tokens = [t for t in tokens if t]
    if not values:
        return tokens
    parsed = []
    for token in tokens:
        try:
            value = ast.literal_eval(token)
        except (ValueError, SyntaxError):
            value = token  # a bare word is text, as in the level's tapes
        parsed.append(value)
    return parsed


def _parse_builder(line: str, spec) -> dict:
    parts = line.split("|")
    if len(parts) != 4:
        raise ValueError("a builder line is: build: variables | operators | values | the right condition")
    variables, operators, values = _split_list(parts[0]), _split_list(parts[1]), _split_list(parts[2], values=True)
    answer = _parse_condition(parts[3].strip(), spec)
    left, right = (answer.get("args") or {}).get("left"), (answer.get("args") or {}).get("right")
    if answer["type"] != "compare" or not left or not right or left["type"] != "variable" or right["type"] not in ("number", "text"):
        raise ValueError("the right condition must look like `variable operator value`, e.g. x > 0")
    try:
        index = {
            "variable": variables.index(left["params"]["var"]),
            "op": operators.index(answer["params"]["op"]),
            "value": values.index(right["params"]["value"]),
        }
    except ValueError:
        raise ValueError("the right condition must use a variable, an operator and a value from the lists") from None
    return {"kind": BUILDER, "variables": variables, "operators": operators, "values": values, "answer": index}


def _parse_slot(line: str, n: int, spec) -> dict:
    text = line.strip()
    if text.lower().startswith("build:"):
        return _parse_builder(text[len("build:") :], spec)
    return _parse_choices(text, n, spec)


def _parse_case(line: str, n_inputs: int) -> list:
    from ..forms import _parse_values  # the level editor's tape syntax (lazy: forms imports the modes)

    tapes = [_parse_values(part.strip()) for part in line.split(";")]
    if len(tapes) != n_inputs:
        raise ValueError(f"this level has {n_inputs} input tape{'s' if n_inputs != 1 else ''}; separate them with ;")
    return tapes


def _slot_line(slot: dict) -> str:
    if slot["kind"] == CHOICES:
        return " | ".join(condition_text(c) + ("*" if i == slot["answer"] else "") for i, c in enumerate(slot["choices"]))
    a = slot["answer"]
    right = f"{slot['variables'][a['variable']]} {slot['operators'][a['op']]} {literal_text(slot['values'][a['value']])}"
    return "build: " + " | ".join(
        [", ".join(slot["variables"]), ", ".join(slot["operators"]), ", ".join(literal_text(v) for v in slot["values"]), right]
    )


# --- the mode --------------------------------------------------------------------------------


_SLOT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["block", "kind", "answer"],
    "properties": {
        "block": {"type": "string", "minLength": 1, "maxLength": 40},
        "kind": {"type": "string", "enum": [CHOICES, BUILDER]},
        "choices": {"type": "array", "maxItems": MAX_CHOICES, "items": {"type": "object"}},
        "variables": {"type": "array", "maxItems": MAX_PIECES, "items": {"type": "string", "minLength": 1, "maxLength": B.MAX_VAR_LENGTH}},
        "operators": {"type": "array", "maxItems": len(B.COMPARE_OPS), "items": {"type": "string", "enum": list(B.COMPARE_OPS)}},
        "values": {"type": "array", "maxItems": MAX_PIECES},
        "answer": {},  # int for choices, {variable, op, value} for builders: checked in check_config
    },
}


@register
class FillConditionMode(Mode):
    name = "fill_condition"
    label = "Fill in the condition"
    description = "Students complete the conditions of your program, picking from choices or building them, and check them against test cases."
    ui = "modes/fill_condition.js"
    config_form = FillConditionConfigForm
    config_schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["snippet", "slots"],
        "properties": {
            "prompt": {"type": "string", "maxLength": 500},
            "snippet": {"type": "program"},
            "slots": {"type": "array", "maxItems": MAX_SLOTS, "items": _SLOT_SCHEMA},
            "cases": {
                "type": "array",
                "maxItems": MAX_CASES,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["inputs", "expected"],
                    "properties": {"inputs": {"type": "array"}, "expected": {"type": "array"}},
                },
            },
        },
    }
    # TODO(contracts): WRONG_CONDITION. contracts.diagnosis.ErrorType has no such kind yet, so a
    # wrong condition is logged as WRONG_OUTPUT (what the engine would say about the same
    # program). The outcome is already called "wrong_condition" and carries the failing case.
    error_types = {"correct": None, "wrong_condition": ErrorType.WRONG_OUTPUT, "incomplete": ErrorType.UNCONNECTED_BLOCKS}

    # --- config ---------------------------------------------------------------

    def check_config(self, config, spec):
        issues: list[Issue] = []
        snippet, slots = config["snippet"], config["slots"]
        holes = gaps(snippet)
        if not slots:
            return [Issue("slots", "add at least one gap (`if ...:` or `while ...:`)")]
        if [h.get("id") for h in holes] != [s["block"] for s in slots]:
            return [Issue("slots", f"the program has {len(holes)} gap(s) but {len(slots)} slot(s) describe them")]
        for n, slot in enumerate(slots):
            issues += [Issue(f"slots[{n}].{path}", message) for path, message in self._slot_problems(slot)]
        if issues:
            return issues
        answers = [condition_for(s, answer_payload(s), n) for n, s in enumerate(slots)]
        solution = fill(snippet, slots, answers)
        n_in, n_out = len(spec.inputs), len(spec.expected_outputs)
        issues = validate_program(solution, n_inputs=n_in, n_outputs=n_out, allowed=None, root="snippet")
        for n, slot in enumerate(slots):
            for i, choice in enumerate(slot.get("choices", []) if slot["kind"] == CHOICES else []):
                other = fill(snippet, slots, [choice if m == n else a for m, a in enumerate(answers)])
                issues += validate_program(other, n_inputs=n_in, n_outputs=n_out, allowed=None, root=f"slots[{n}].choices[{i}]")
        if issues:
            return issues
        cases = all_cases(config, spec)
        for c, case in enumerate(cases[1:], start=1):
            tapes = case["inputs"]
            if len(tapes) != n_in or any(not isinstance(t, list) or not all(is_scalar(v) for v in t) for t in tapes):
                issues.append(Issue(f"cases[{c - 1}].inputs", f"must be {n_in} list(s) of values"))
            if len(case["expected"]) != n_out:
                issues.append(Issue(f"cases[{c - 1}].expected", f"must be {n_out} list(s) of values"))
        if issues:
            return issues
        for c, case in enumerate(cases):
            if run_case(solution, case)["status"] != "passed":
                where = "the level's tapes" if c == 0 else f"cases[{c - 1}]"
                issues.append(Issue("snippet", f"with the right conditions, the program doesn't give the expected output for {where}"))
        if issues:
            return issues
        # Every wrong choice must fail some case, or students could "solve" it by luck.
        for n, slot in enumerate(slots):
            for i, choice in enumerate(slot["choices"] if slot["kind"] == CHOICES else []):
                if i == slot["answer"]:
                    continue
                other = fill(snippet, slots, [choice if m == n else a for m, a in enumerate(answers)])
                if all(run_case(other, case)["status"] == "passed" for case in cases):
                    issues.append(
                        Issue(f"slots[{n}].choices[{i}]", f"`{condition_text(choice)}` also passes every test case; add a case that tells them apart")
                    )
        return issues

    @staticmethod
    def _slot_problems(slot) -> list[tuple[str, str]]:
        if slot["kind"] == CHOICES:
            choices = slot.get("choices") or []
            if len(choices) < 2:
                return [("choices", "needs at least two choices")]
            if _index(slot["answer"], choices) is None:
                return [("answer", "must be the index of the right choice")]
            return []
        problems = []
        for key in ("variables", "operators", "values"):
            if not slot.get(key):
                problems.append((key, "must not be empty"))
        if "choices" in slot:
            problems.append(("choices", "a builder has no choices"))
        if problems:
            return problems
        for i, name in enumerate(slot["variables"]):
            if not IDENTIFIER_RE.fullmatch(name):
                problems.append((f"variables[{i}]", "must be a variable name"))
        for i, value in enumerate(slot["values"]):
            if isinstance(value, bool) or not is_scalar(value):
                problems.append((f"values[{i}]", "must be a number or a text"))
        answer = slot["answer"]
        if not isinstance(answer, dict) or set(answer) != {"variable", "op", "value"}:
            problems.append(("answer", "must be {variable, op, value} indexes"))
        elif None in (_index(answer["variable"], slot["variables"]), _index(answer["op"], slot["operators"]), _index(answer["value"], slot["values"])):
            problems.append(("answer", "points outside the lists"))
        return problems

    def form_initial(self, config, spec):
        return {
            "prompt": config.get("prompt", ""),
            "snippet_code": program_to_python(config["snippet"]),
            "slots_text": "\n".join(_slot_line(s) for s in config["slots"]),
            "cases_text": "\n".join(" ; ".join(", ".join(literal_text(v) for v in t) for t in c["inputs"]) for c in config.get("cases", [])),
        }

    def config_from_form(self, cleaned_data, spec):
        n_in, n_out = len(spec.inputs), len(spec.expected_outputs)
        try:
            snippet, _ = from_python(cleaned_data["snippet_code"], n_inputs=n_in, n_outputs=n_out)
        except PythonConversionError as exc:
            raise ValidationError({"snippet_code": str(exc)}) from exc
        holes = gaps(snippet)
        if not holes:
            raise ValidationError({"snippet_code": "write ... as the condition to fill in, e.g. `if ...:`"})
        if len(holes) > MAX_SLOTS:
            raise ValidationError({"snippet_code": f"at most {MAX_SLOTS} gaps"})
        lines = [line for line in cleaned_data["slots_text"].splitlines() if line.strip()]
        if len(lines) != len(holes):
            raise ValidationError({"slots_text": f"the program has {len(holes)} gap(s): write one line for each ({len(lines)} given)"})
        slots, errors = [], []
        for n, (hole, line) in enumerate(zip(holes, lines)):
            try:
                slots.append({"block": hole["id"], **_parse_slot(line, n, spec)})
            except ValueError as exc:
                errors.append(f"gap {n + 1}: {exc}")
        if errors:
            raise ValidationError({"slots_text": errors})

        cases, errors = [], []
        case_lines = [line for line in (cleaned_data.get("cases_text") or "").splitlines() if line.strip()]
        if len(case_lines) > MAX_CASES:
            raise ValidationError({"cases_text": f"at most {MAX_CASES} extra test cases"})
        solution = fill(snippet, slots, [condition_for(s, answer_payload(s), n) for n, s in enumerate(slots)])
        for c, line in enumerate(case_lines, start=2):
            try:
                inputs = _parse_case(line, n_in)
            except ValueError as exc:
                errors.append(f"case {c}: {exc}")
                continue
            expected, why = outputs_of(solution, inputs, n_out)
            if expected is None:
                errors.append(f"case {c}: with the right conditions the program stops with {why}")
            else:
                cases.append({"inputs": inputs, "expected": expected})
        if errors:
            raise ValidationError({"cases_text": errors})

        config = {"snippet": snippet, "slots": slots, "cases": cases}
        if (cleaned_data.get("prompt") or "").strip():
            config["prompt"] = cleaned_data["prompt"].strip()
        return config

    def public_config(self, config, spec):
        """The gaps' pieces and the test cases. Never which piece is right."""
        slots = []
        for slot in config["slots"]:
            if slot["kind"] == CHOICES:
                slots.append({"block": slot["block"], "kind": CHOICES, "choices": [condition_text(c) for c in slot["choices"]]})
            else:
                slots.append(
                    {
                        "block": slot["block"],
                        "kind": BUILDER,
                        "variables": list(slot["variables"]),
                        "operators": list(slot["operators"]),
                        "values": [literal_text(v) for v in slot["values"]],
                    }
                )
        return {
            "prompt": config.get("prompt", ""),
            "slots": slots,
            "cases": [{"inputs": c["inputs"], "expected": c["expected"]} for c in all_cases(config, spec)],
        }

    def snippet(self, config, spec):
        return config["snippet"]  # with its gaps: the answers are not in it

    # --- the validator ----------------------------------------------------------

    def check(self, config, spec, data):
        slots = config["slots"]
        given = data.get("conditions")
        given = given if isinstance(given, list) else []
        conditions = [condition_for(slot, given[n] if n < len(given) else None, n) for n, slot in enumerate(slots)]
        missing = [n for n, c in enumerate(conditions) if c is None]
        if missing:
            return Outcome("incomplete", failing_block=slots[missing[0]]["block"], details={"missing": missing})

        cases = all_cases(config, spec)
        program = fill(config["snippet"], slots, conditions)
        results = [run_case(program, case) for case in cases]
        report = [
            {
                "passed": r["status"] == "passed",
                "status": r["status"],
                "actual": [t["actual"] for t in r["tapes"]["outputs"]],
                "error": (r.get("error") or {}).get("type"),
            }
            for r in results
        ]
        failing = [n for n, r in enumerate(report) if not r["passed"]]
        if not failing:
            return Outcome("correct", steps=results[0]["steps"], details={"cases": report, "passed": len(cases), "total": len(cases)})

        # Which gaps are wrong: put each student condition alone into the right program.
        answers = [condition_for(s, answer_payload(s), n) for n, s in enumerate(slots)]
        wrong_gaps = []
        for n in range(len(slots)):
            alone = fill(config["snippet"], slots, [conditions[m] if m == n else answers[m] for m in range(len(slots))])
            if any(run_case(alone, case)["status"] != "passed" for case in cases):
                wrong_gaps.append(n)
        # failing_block stays None: DUM-E kicks the failing block, and the gap blocks are the
        # teacher's program, not the student's. The UI marks the gaps instead.
        return Outcome(
            "wrong_condition",
            message=f"test case {failing[0] + 1} fails",
            steps=results[failing[0]]["steps"],
            details={
                "cases": report,
                "failing_case": failing[0],
                "passed": len(cases) - len(failing),
                "total": len(cases),
                "gaps": wrong_gaps,
                "n_gaps": len(slots),
            },
        )

    def summary(self, outcome, result):
        """DUM-E's words. They name cases and gaps, never a condition."""
        d = outcome.details
        if outcome.name == "correct":
            n = d["total"]
            return {"text": f"All {n} test case{'s' if n != 1 else ''} pass. Great job!", "mood": "happy"}
        if outcome.name == "incomplete":
            gap = d["missing"][0] + 1
            return {"text": f"Fill in every gap first: gap {gap} is still empty.", "mood": "neutral"}
        total, passed, case = d["total"], d["passed"], d["failing_case"] + 1
        gaps_note = ""
        if d["n_gaps"] > 1 and d["gaps"]:  # with one gap there's nothing to point at
            names = " and ".join(str(g + 1) for g in d["gaps"])
            gaps_note = f" Look again at gap{'s' if len(d['gaps']) > 1 else ''} {names}."
        if passed == 0:
            text = f"None of the {total} test cases pass yet. When should the condition be true, and when false?"
            return {"text": text + gaps_note, "mood": "worried"}
        text = f"{passed} of {total} test cases pass. Case {case} doesn't: compare what it writes with what's expected."
        return {"text": text + gaps_note, "mood": "neutral"}
