"""Turn a checked AI draft into a level of any mode, deterministically.

The AI contract (`contracts.ai.LevelProposal`) only carries a statement, a correct solution
and example inputs. Every mode's exercise is built here from that solution, never by the AI:

- ``predict_output``: the solution is the snippet; students predict what it writes for the
  inputs of another example (so the answer isn't the level's own expected tapes).
- ``fix_bug``: one small bug is injected into the solution (flip a comparison, shift a number
  by one, swap an operator, change a loop count) and its line is marked editable. A mutation
  is only kept if the engine shows it fails a test case.
- ``fill_condition``: the ``if``/``while`` comparisons become gaps; each gets the right
  condition plus near misses (flipped operator, the value ±1) as choices.
- ``convert_construct``: a solution with a ``while`` loop must be rewritten with ``repeat``
  (for), or the other way round; the other examples become hidden test cases.

The result is always checked by the mode's own ``validate()`` (the same check the level
editor runs), so an AI-built mode level is held to exactly the same rules as a hand-made one.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field

from django.core.exceptions import ValidationError

from apps.engine import blocks as B
from apps.engine.pycode import program_to_python
from apps.levels.modes import DEFAULT, get_mode, is_registered
from apps.levels.modes.registry import MODE_NAMES

# Modes the builder can make, in the order they're offered.
BUILDABLE = ("default", "predict_output", "fix_bug", "fill_condition", "convert_construct")

# Added to the AI prompt so the solution has what the mode needs (it's still only a solution).
PROMPT_HINTS = {
    "fix_bug": "Use at least one comparison (if or while) or one arithmetic operation.",
    "fill_condition": (
        "Use at least one `if` whose condition compares a variable with a number, e.g. `if v > 0:`, "
        "and whose result changes what is written (not the same action in both branches)."
    ),
    "convert_construct": "Use a `while` loop (e.g. `while len(CT_INPUT_1) > 0:`), not `for`.",
}

NEGATE = {"==": "!=", "!=": "==", "<": ">=", "<=": ">", ">": "<=", ">=": "<"}
SWAP_MATH = {"+": "-", "-": "+", "*": "+", "//": "%", "%": "//"}
MAX_DISTRACTORS = 3


class ModeBuildError(Exception):
    """The draft's solution can't be made into this mode (the message is for the teacher)."""


def choices() -> list[tuple[str, str]]:
    return [(name, MODE_NAMES[name]) for name in BUILDABLE if is_registered(name)]


def prompt_hint(mode: str) -> str | None:
    return PROMPT_HINTS.get(mode)


@dataclass
class ModePreview:
    """What the review page shows about the mode, and what create_level stores."""

    mode: str = DEFAULT
    config: dict = field(default_factory=dict)
    extra_blocks: list[str] = field(default_factory=list)  # blocks the mode needs on top of the solution's
    summary: str = ""
    snippet_py: str = ""  # what students start from (Python), if the mode has a snippet
    notes: list[str] = field(default_factory=list)  # extra lines for the teacher (e.g. each gap's choices)
    error: str | None = None

    @property
    def label(self) -> str:
        return MODE_NAMES.get(self.mode, self.mode)

    @property
    def ok(self) -> bool:
        return self.error is None


# --- walking block programs -------------------------------------------------------------


def _statements(program):
    for node in program or []:
        if isinstance(node, dict):
            yield node
            for body in B.BLOCKS[node["type"]].bodies:
                yield from _statements(node.get(body))


def _expressions(node):
    for child in (node.get("args") or {}).values():
        if isinstance(child, dict):
            yield child
            yield from _expressions(child)


def _find(program, node_id):
    for statement in _statements(program):
        if statement["id"] == node_id:
            return statement
        for expr in _expressions(statement):
            if expr["id"] == node_id:
                return expr
    return None


def _tests(draft) -> list[dict]:
    return [{"inputs": ex.inputs, "expected": ex.outputs} for ex in draft.examples[1:]]


def _issues_text(issues) -> str:
    return "; ".join(f"{i.path}: {i.message}" if i.path else i.message for i in issues)


# --- per mode -----------------------------------------------------------------------------


def _predict_output(draft, spec, mode) -> ModePreview:
    first = draft.examples[0].outputs
    for n, example in enumerate(draft.examples[1:], start=2):
        if example.outputs == first or not any(example.outputs):
            continue
        config = {
            "snippet": draft.program,
            "inputs": example.inputs,
            "answer_type": "final",
            "prompt": "What does this program write on the output tapes?",
        }
        if not mode.validate(config, spec):
            return ModePreview(
                config=config,
                summary=f"Students read the solution and predict what it writes for the inputs of example {n}.",
                snippet_py=program_to_python(draft.program),
            )
    raise ModeBuildError(
        "Predicting the output needs an example whose outputs differ from example 1. "
        "Press “New examples” or widen the input ranges."
    )


def _bug_candidates(program):
    """(bug_type, statement id, node id, change) in a fixed order: the first that fails a test wins."""
    found = {"inverted_condition": [], "off_by_one": [], "operator": [], "loop_bound": []}
    for statement in _statements(program):
        if statement["type"] == "repeat":
            times = (statement.get("args") or {}).get("times")
            if times and times["type"] == "number" and type(times["params"]["value"]) is int:
                for delta in (1, -1):
                    found["loop_bound"].append((statement["id"], times["id"], ("value", times["params"]["value"] + delta)))
        for expr in _expressions(statement):
            if expr["type"] == "compare":
                found["inverted_condition"].append((statement["id"], expr["id"], ("op", NEGATE[expr["params"]["op"]])))
                right = (expr.get("args") or {}).get("right")
                if right and right["type"] == "number" and type(right["params"]["value"]) is int:
                    for delta in (1, -1):
                        found["off_by_one"].append((statement["id"], right["id"], ("value", right["params"]["value"] + delta)))
            elif expr["type"] == "math":
                found["operator"].append((statement["id"], expr["id"], ("op", SWAP_MATH[expr["params"]["op"]])))
    for bug_type, items in found.items():
        for statement_id, node_id, change in items:
            yield bug_type, statement_id, node_id, change


def _fix_bug(draft, spec, mode) -> ModePreview:
    tests = _tests(draft)
    for bug_type, statement_id, node_id, (param, value) in _bug_candidates(draft.program):
        snippet = copy.deepcopy(draft.program)
        _find(snippet, node_id)["params"][param] = value
        config = {"bug_type": bug_type, "snippet": snippet, "editable": [{"block": statement_id}]}
        if tests:
            config["tests"] = tests
        if not mode.validate(config, spec):  # includes "the bug must fail a test" and "the solution passes them"
            return ModePreview(
                config=config,
                summary=f"One bug was put into the solution ({mode_bug_label(bug_type)}). Students may change only that line.",
                snippet_py=program_to_python(snippet),
            )
    raise ModeBuildError(
        "No small bug in this solution makes a test fail. Fixing the bug needs a comparison, a calculation "
        "or a “repeat times” whose change shows in the outputs."
    )


def mode_bug_label(bug_type: str) -> str:
    from apps.levels.modes.fix_bug import BUG_TYPES

    return BUG_TYPES.get(bug_type, bug_type).lower()


def _literal_line(tapes) -> str:
    from apps.levels.modes.fill_condition import literal_text

    return " ; ".join(", ".join(literal_text(v) for v in tape) or "[]" for tape in tapes)


def _near_misses(condition) -> list[dict]:
    """Conditions that look like the right one: the negation, the value ±1/±2, the other operators."""
    misses = []
    op = condition["params"]["op"]
    flipped = copy.deepcopy(condition)
    flipped["params"]["op"] = NEGATE[op]
    misses.append(flipped)
    right = (condition.get("args") or {}).get("right")
    if right and right["type"] == "number" and type(right["params"]["value"]) is int:
        for delta in (1, -1, 2, -2):
            shifted = copy.deepcopy(condition)
            shifted["args"]["right"]["params"]["value"] = right["params"]["value"] + delta
            misses.append(shifted)
    for other in B.COMPARE_OPS:
        if other not in (op, NEGATE[op]):
            swapped = copy.deepcopy(condition)
            swapped["params"]["op"] = other
            misses.append(swapped)
    return misses


def _tells_apart(draft, statement_id: str, condition: dict) -> bool:
    """True if the solution with `condition` in that statement gets some example wrong (run in the engine)."""
    from .services import run_for_outputs

    program = copy.deepcopy(draft.program)
    _find(program, statement_id)["args"]["condition"] = condition
    for example in draft.examples:
        outputs, error = run_for_outputs(program, example.inputs, draft.n_outputs)
        if error or outputs != example.outputs:
            return True
    return False


def _fill_condition(draft, spec, mode) -> ModePreview:
    from apps.levels.modes.fill_condition import MAX_SLOTS, condition_text

    snippet = copy.deepcopy(draft.program)
    gapped = [
        s for s in _statements(snippet)
        if s["type"] in ("if", "while") and ((s.get("args") or {}).get("condition") or {}).get("type") == "compare"
    ][:MAX_SLOTS]
    if not gapped:
        raise ModeBuildError("Filling the condition needs an `if` or `while` that compares values (e.g. `if v > 0:`).")
    lines, notes = [], []
    for statement in gapped:
        condition = statement["args"].pop("condition")
        right = condition_text(condition)
        misses = []
        for miss in _near_misses(condition):
            if len(misses) == MAX_DISTRACTORS:
                break
            text = condition_text(miss)
            # a near miss that gives the same outputs on every example would also be "right"
            if text != right and text not in misses and _tells_apart(draft, statement["id"], miss):
                misses.append(text)
        if not misses:
            raise ModeBuildError(f"No wrong choice for `{right}` changes the outputs. Press “New examples” or widen the input ranges.")
        lines.append(" | ".join([right + "*", *misses]))
        notes.append(f"Gap {len(lines)}: right = {right} · wrong = {', '.join(misses)}")
    form_data = {
        "prompt": "Fill in each missing condition so the program does what the level asks.",
        "snippet_code": program_to_python(snippet),
        "slots_text": "\n".join(lines),
        "cases_text": "\n".join(_literal_line(ex.inputs) for ex in draft.examples[1:] if ex.inputs),
    }
    try:
        config = mode.config_from_form(form_data, spec)
    except ValidationError as exc:
        raise ModeBuildError("Couldn't make the conditions into gaps: " + "; ".join(exc.messages)) from exc
    issues = mode.validate(config, spec)
    if issues:
        raise ModeBuildError("Couldn't make the conditions into gaps: " + _issues_text(issues))
    n = len(gapped)
    gaps_text = "1 condition became a gap" if n == 1 else f"{n} conditions became gaps"
    return ModePreview(
        config=config,
        summary=f"{gaps_text}. Students choose between the right condition and near misses.",
        snippet_py=form_data["snippet_code"],
        notes=notes,
    )


def _convert_pair(program) -> tuple[str, str]:
    from apps.levels.modes.convert_construct import constructs_in

    used = constructs_in(program)
    if "while" in used and "for" not in used:
        return "while", "for"
    if "for" in used and "while" not in used:
        return "for", "while"
    raise ModeBuildError("Converting the construct needs a solution with a `while` loop or a `repeat` (for) loop, not both.")


def _convert_construct(draft, spec, mode) -> ModePreview:
    source, target = _convert_pair(draft.program)
    config = {"snippet": draft.program, "source": source, "target": target}
    cases = [
        {
            "inputs": {f"CT_INPUT_{i + 1}": tape for i, tape in enumerate(ex.inputs)},
            "expected_outputs": {f"CT_OUTPUT_{i + 1}": tape for i, tape in enumerate(ex.outputs)},
        }
        for ex in draft.examples[1:]
    ]
    if cases:
        config["test_cases"] = cases
    issues = mode.validate(config, spec)
    if issues:
        raise ModeBuildError("Couldn't make a conversion exercise: " + _issues_text(issues))
    return ModePreview(
        config=config,
        summary=f"Students rewrite the working solution with a {target} loop instead of the {source} loop.",
        snippet_py=program_to_python(draft.program),
    )


BUILDERS = {
    "predict_output": _predict_output,
    "fix_bug": _fix_bug,
    "fill_condition": _fill_condition,
    "convert_construct": _convert_construct,
}


def extra_blocks(mode: str, program) -> list[str]:
    """Blocks a mode needs that the solution doesn't use (enabled in the level)."""
    if mode == "convert_construct" and program:
        from apps.levels.modes.convert_construct import CONSTRUCTS

        try:
            _, target = _convert_pair(program)
        except ModeBuildError:
            return []
        return [CONSTRUCTS[target].block]
    return []


def build(mode: str, draft, spec) -> ModePreview:
    """The mode's config for this checked draft. `spec` is the level the draft becomes.

    Never raises: problems come back as ``preview.error`` (shown on the review page, and
    approval is refused until they're gone).
    """
    if mode not in BUILDABLE or not is_registered(mode):
        return ModePreview(mode=mode, error="This mode can't be drafted here.")
    if mode == DEFAULT:
        return ModePreview(summary="Students build the program from blocks.")
    try:
        preview = BUILDERS[mode](draft, spec, get_mode(mode))
    except ModeBuildError as exc:
        return ModePreview(mode=mode, error=str(exc))
    preview.mode = mode
    preview.extra_blocks = extra_blocks(mode, draft.program)
    return preview


__all__ = ["BUILDABLE", "ModeBuildError", "ModePreview", "build", "choices", "extra_blocks", "prompt_hint"]
