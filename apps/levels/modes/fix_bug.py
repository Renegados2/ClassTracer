"""Fix the bug: the student gets a buggy program and may change only the parts the teacher marked.

Config (``Level.mode_config``)::

    {
      "bug_type": "operator" | "off_by_one" | "inverted_condition" | "loop_bound",
      "snippet": [...block program with the bug...],
      "editable": [{"block": "b4", "slot": "condition"}, {"block": "b7", "slot": null}],
      "tests": [{"inputs": [[1, 2]], "expected": [[2, 4]]}]
    }

- ``editable``: blocks of the snippet the student may change. ``slot: null`` is the whole
  line: every param and expression slot of that statement, but not the statements nested in
  its body. A slot name (an arg like ``condition``/``value``, or a param like ``op``) allows
  only that part.
- ``tests``: extra test cases. The level's own tapes are always test 1, so the game screen's
  conveyor belts show the case the student is fixing. Students see each test's expected
  output and what the buggy program produces.

Teachers write the snippet in Python and mark lines with a comment: ``# fix`` (whole line) or
``# fix: condition`` (one slot of that line's statement).

Judging (deterministic): an empty program; then any change outside the marked parts
(``edited_elsewhere``, rejected without running); then every test case through the engine.
DUM-E's hints are about how to reason about this bug type. They never name the fix.
"""

from __future__ import annotations

import dataclasses
import re

from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError

from apps.engine import blocks as B
from apps.engine import interpreter
from apps.engine.interpreter import Status
from apps.engine.program import Issue, is_scalar, validate_program
from apps.engine.pycode import PythonConversionError, _block, from_python
from apps.engine.services import run_level
from apps.tutor.summaries import summarize
from contracts.diagnosis import ErrorType, error_type_for

from .base import Mode, engine_result
from .registry import register

BUG_TYPES = {
    "operator": "Wrong operator",
    "off_by_one": "Off by one",
    "inverted_condition": "Inverted condition",
    "loop_bound": "Wrong loop bound",
}

# How to think about each kind of bug. They point at where to look and what to compare, never at the fix.
REASONING = {
    "operator": "Look at the operators in the marked part. For the first failing test, work out by hand what each choice would give.",
    "off_by_one": "Compare how many values you got with how many were expected. Where does the counting start, and where does it stop?",
    "inverted_condition": "Read the marked condition aloud. Is it true exactly when the program should do that step?",
    "loop_bound": "Count how many times the loop runs, then how many times it should run. What decides when it stops?",
}

MAX_TESTS = 5
MARKER = re.compile(r"#\s*fix\b(?:\s*:\s*(?P<slot>\w+))?\s*$", re.IGNORECASE)
_WHOLE = object()  # editable map value: the whole line


def _nodes(program):
    """Every block of a program (statements, nested bodies and expression slots)."""
    stack = list(program or [])
    while stack:
        node = stack.pop()
        if not isinstance(node, dict):
            continue
        yield node
        stack.extend(v for v in (node.get("args") or {}).values() if isinstance(v, dict))
        for body in ("body", "else"):
            stack.extend(node.get(body) or [])


def _snippet_lines(snippet) -> tuple[str, dict[str, int]]:
    out: list[str] = []
    lines: dict[str, int] = {}
    if snippet:
        _block(snippet, 0, out, lines)
    return "\n".join(out) + ("\n" if out else ""), lines


def _editable_map(config) -> dict:
    return {e["block"]: (_WHOLE if e.get("slot") is None else e["slot"]) for e in config.get("editable", [])}


def changed_outside(snippet, submitted, editable: dict) -> str | None:
    """Id of the first snippet block changed outside the editable parts, or None.

    Compared by structure, not ids (turning code into blocks renumbers them). Inside an
    editable slot anything goes; outside, types, params, slots and bodies must be identical.
    """

    def same_list(a, b, owner):
        if not isinstance(b, list) or len(a) != len(b):
            return owner
        for x, y in zip(a, b):
            found = same_node(x, y)
            if found:
                return found
        return None

    def same_node(a, b):
        if not isinstance(b, dict) or b.get("type") != a["type"]:
            return a["id"]
        spec = B.BLOCKS[a["type"]]
        rule = editable.get(a["id"])
        free = set(spec.param_names) | set(spec.args) if rule is _WHOLE else {rule} if rule else set()
        for name in spec.param_names:
            if name not in free and (a.get("params") or {}).get(name) != (b.get("params") or {}).get(name):
                return a["id"]
        for name in spec.args:
            if name in free:
                continue
            x, y = (a.get("args") or {}).get(name), (b.get("args") or {}).get(name)
            if x is None or y is None:
                if x is not y:
                    return a["id"]
                continue
            found = same_node(x, y)
            if found:
                return found
        for body in spec.bodies:
            found = same_list(a.get(body) or [], b.get(body) or [], a["id"])
            if found:
                return found
        return None

    return same_list(snippet, submitted, "")


def _cases(config, spec) -> list[tuple[list, list]]:
    """(inputs, expected) per test case; the level's own tapes first."""
    return [(spec.inputs, spec.expected_outputs)] + [(t["inputs"], t["expected"]) for t in config.get("tests", [])]


def _limits() -> dict:
    sandbox = settings.ENGINE_SANDBOX
    return {"max_steps": sandbox["MAX_STEPS"], "max_output_items": sandbox["MAX_OUTPUT_ITEMS"]}


def _run_snippet(program, inputs, expected, spec) -> dict:
    """Run teacher-written code in-process (it was validated; the step limit still applies)."""
    return interpreter.run(program, inputs, expected, allowed=spec.allowed, limits=_limits())


def _parse_tests(text: str, n_inputs: int, n_outputs: int) -> list[dict]:
    """'1, 2 => 2, 4' per line; several tapes separated by ';' on each side."""
    from apps.levels.forms import _parse_values  # the editor's tape syntax (lazy: forms imports modes)

    tests, errors = [], []
    lines = [line for line in text.splitlines() if line.strip() and not line.strip().startswith("#")]
    for number, line in enumerate(lines, start=1):
        if "=>" not in line:
            errors.append(f"Test {number}: write inputs => expected outputs")
            continue
        left, right = line.split("=>", 1)
        try:
            inputs = [_parse_values(part.strip()) for part in left.split(";")] if n_inputs else []
            expected = [_parse_values(part.strip()) for part in right.split(";")]
        except ValueError as exc:
            errors.append(f"Test {number}: {exc}")
            continue
        if len(inputs) != n_inputs or len(expected) != n_outputs:
            errors.append(f"Test {number}: needs {n_inputs} input tape(s) and {n_outputs} output tape(s), separated by ;")
            continue
        tests.append({"inputs": inputs, "expected": expected})
    if errors:
        raise ValidationError(errors)
    return tests


def _format_tests(tests) -> str:
    from apps.engine.pycode import _literal

    side = lambda tapes: " ; ".join(", ".join(_literal(v) for v in tape) or "[]" for tape in tapes)  # noqa: E731
    return "\n".join(f"{side(t['inputs'])} => {side(t['expected'])}" for t in tests)


class FixBugConfigForm(forms.Form):
    bug_type = forms.ChoiceField(choices=list(BUG_TYPES.items()), help_text="Shapes DUM-E's hints. It is shown to students.")
    snippet_code = forms.CharField(
        label="Buggy program (Python)",
        help_text="End a line with  # fix  to let students change it, or  # fix: condition  (a slot name) to allow only that part.",
        widget=forms.Textarea(attrs={"rows": 8, "class": "mono code-input", "spellcheck": "false"}),
    )
    tests = forms.CharField(
        required=False,
        label="More test cases",
        help_text="Optional, one per line: inputs => expected outputs, e.g.  1, 2, 3 => 2, 4, 6. Separate tapes with ;. The level's tapes are always test 1.",
        widget=forms.Textarea(attrs={"rows": 3, "class": "mono", "spellcheck": "false"}),
    )


@register
class FixBugMode(Mode):
    name = "fix_bug"
    label = "Fix the bug"
    description = "Students get a program with one bug and may change only the lines you mark. It must pass every test case."
    ui = "modes/fix_bug.js"
    config_form = FixBugConfigForm
    config_schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["bug_type", "snippet", "editable"],
        "properties": {
            "bug_type": {"type": "string", "enum": list(BUG_TYPES)},
            "snippet": {"type": "program"},
            "editable": {
                "type": "array",
                "maxItems": 20,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["block"],
                    "properties": {"block": {"type": "string", "minLength": 1}, "slot": {"type": "string", "minLength": 1}},
                },
            },
            "tests": {
                "type": "array",
                "maxItems": MAX_TESTS,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["inputs", "expected"],
                    "properties": {
                        "inputs": {"type": "array", "items": {"type": "array"}},
                        "expected": {"type": "array", "items": {"type": "array"}},
                    },
                },
            },
        },
    }
    # Engine kinds map to themselves ("wrong_output" is a wrong fix); plus the mode's own.
    error_types = {
        "fixed": None,
        "edited_elsewhere": ErrorType.INVALID_PROGRAM,
        **{error_type.value: error_type for error_type in ErrorType},
    }

    # --- config ---------------------------------------------------------------

    def check_config(self, config, spec):
        snippet = config["snippet"]
        issues = validate_program(
            snippet, n_inputs=len(spec.inputs), n_outputs=len(spec.expected_outputs), allowed=spec.allowed, root="snippet"
        )
        if not snippet:
            issues.append(Issue("snippet", "the buggy program is empty"))
        if issues:
            return issues

        by_id = {node["id"]: node for node in _nodes(snippet)}
        if not config["editable"]:
            issues.append(Issue("editable", "mark at least one line or slot students may change"))
        for i, entry in enumerate(config["editable"]):
            node = by_id.get(entry["block"])
            path = f"editable[{i}]"
            if node is None:
                issues.append(Issue(path, f"block {entry['block']!r} is not in the buggy program"))
                continue
            block = B.BLOCKS[node["type"]]
            slot = entry.get("slot")
            if slot is None and block.category != B.STATEMENT:
                issues.append(Issue(path, "only a statement can be marked as a whole line"))
            elif slot is not None and slot not in block.param_names + block.args:
                names = ", ".join(block.param_names + block.args) or "none"
                issues.append(Issue(path, f"“{node['type']}” has no slot {slot!r} (it has: {names})"))

        n_in, n_out = len(spec.inputs), len(spec.expected_outputs)
        for i, test in enumerate(config.get("tests", [])):
            path = f"tests[{i}]"
            if len(test["inputs"]) != n_in or len(test["expected"]) != n_out:
                issues.append(Issue(path, f"needs {n_in} input tape(s) and {n_out} output tape(s)"))
            elif not all(is_scalar(v) for tape in test["inputs"] + test["expected"] for v in tape):
                issues.append(Issue(path, "tape values must be numbers, text or booleans"))
        if issues:
            return issues

        cases = _cases(config, spec)
        if all(_run_snippet(snippet, ins, exp, spec)["status"] == Status.PASSED for ins, exp in cases):
            issues.append(Issue("snippet", "the program already passes every test case: there is no bug to find"))
        if spec.solution is not None:
            for i, (ins, exp) in enumerate(cases[1:], start=2):
                if _run_snippet(spec.solution, ins, exp, spec)["status"] != Status.PASSED:
                    issues.append(Issue(f"tests[{i - 2}]", f"the level's solution fails test {i}: check its expected outputs"))
        return issues

    def form_initial(self, config, spec):
        code, lines = _snippet_lines(config.get("snippet"))
        rows = code.splitlines()
        for entry in config.get("editable", []):
            line = lines.get(entry["block"])
            if line and "# fix" not in rows[line - 1]:
                rows[line - 1] += "  # fix" + (f": {entry['slot']}" if entry.get("slot") else "")
        return {
            "bug_type": config.get("bug_type"),
            "snippet_code": "\n".join(rows) + ("\n" if rows else ""),
            "tests": _format_tests(config.get("tests", [])),
        }

    def config_from_form(self, cleaned_data, spec):
        code = cleaned_data["snippet_code"]
        try:
            snippet, lines = from_python(
                code,
                n_inputs=len(spec.inputs),
                n_outputs=len(spec.expected_outputs),
                allowed=spec.allowed,
                labels={block.type: block.label for block in spec.blocks},
            )
        except PythonConversionError as exc:
            raise ValidationError({"snippet_code": str(exc)}) from exc

        by_id = {node["id"]: node for node in _nodes(snippet)}
        editable, errors = [], []
        for number, text in enumerate(code.splitlines(), start=1):
            match = MARKER.search(text)
            if not match:
                continue
            statements = [i for i, line in lines.items() if line == number and B.BLOCKS[by_id[i]["type"]].category == B.STATEMENT]
            if not statements:
                errors.append(f"Line {number}: “# fix” must be on a line with a statement.")
                continue
            editable.append({"block": statements[0], "slot": match["slot"]} if match["slot"] else {"block": statements[0]})
        if not editable:
            errors.append("Mark at least one line with  # fix  (or  # fix: slot).")
        if errors:
            raise ValidationError({"snippet_code": errors})
        try:
            tests = _parse_tests(cleaned_data.get("tests") or "", len(spec.inputs), len(spec.expected_outputs))
        except ValidationError as exc:
            raise ValidationError({"tests": exc.messages}) from exc

        config = {"bug_type": cleaned_data["bug_type"], "snippet": snippet, "editable": editable}
        if tests:
            config["tests"] = tests
        return config

    def public_config(self, config, spec):
        """The bug type, what may change (with its line in the code view) and each test's
        expected vs actual output of the buggy program. Never the fix."""
        _, lines = _snippet_lines(config["snippet"])
        header = 2 + len(spec.inputs) + len(spec.expected_outputs) + 1  # to_python's tape header
        tests = []
        for ins, exp in _cases(config, spec):
            result = _run_snippet(config["snippet"], ins, exp, spec)
            tests.append({
                "inputs": ins,
                "expected": exp,
                "actual": [tape["actual"] for tape in result["tapes"]["outputs"]],
                "error": (result.get("error") or {}).get("type"),
            })
        return {
            "bug_type": config["bug_type"],
            "bug_label": BUG_TYPES[config["bug_type"]],
            "editable": [
                {"block": e["block"], "slot": e.get("slot"), "line": lines.get(e["block"], 0) + header}
                for e in config["editable"]
            ],
            "tests": tests,
        }

    def snippet(self, config, spec):
        return config["snippet"]

    # --- the validator ----------------------------------------------------------

    def evaluate(self, config, spec, data):
        """Reject edits outside the marked parts, then run every test case on the engine.

        Test 1 (the level's tapes) returns the engine's real result, so the run replays on the
        conveyor belts. A failure on a later test returns an engine-shaped result of the same
        ErrorType with that test's expected vs actual in ``result["mode"]``.
        """
        program = data.get("program")
        if not isinstance(program, list) or not program:
            return self._verdict("empty_program", spec, [], message="There are no blocks under ▶ start.")
        bad = changed_outside(config["snippet"], program, _editable_map(config))
        if bad is not None:
            _, lines = _snippet_lines(config["snippet"])
            where = f" (look near line {lines[bad]} of the original)" if bad in lines else ""
            return self._verdict(
                "edited_elsewhere",
                spec,
                program,
                message=f"Only the highlighted parts may change{where}. Undo the other changes, or press ⟲ Reset.",
            )

        ran = []
        first = None
        for number, (ins, exp) in enumerate(_cases(config, spec), start=1):
            result = run_level(dataclasses.replace(spec, inputs=ins, expected_outputs=exp), program)
            ran.append({"test": number, "passed": result["status"] == Status.PASSED, "actual": [t["actual"] for t in result["tapes"]["outputs"]]})
            if result["status"] != Status.PASSED:
                first = (number, result)
                break
            if number == 1:
                level_result = result
        if first is None:
            level_result["mode"] = {"name": self.name, "outcome": "fixed", "tests": ran}
            return level_result, program, {"text": "Bug fixed: every test passes. Great job!", "mood": "happy"}

        number, result = first
        outcome = error_type_for(result).value
        if number > 1:
            error = result.get("error") or {}
            result = engine_result(
                ErrorType(outcome), spec, message=error.get("message", ""), failing_block=result.get("failing_block"), steps=result["steps"]
            )
        result["mode"] = {"name": self.name, "outcome": outcome, "test": number, "tests": ran}
        return result, program, self._summary(config, outcome, number, result)

    def _verdict(self, outcome, spec, program, *, message):
        result = engine_result(self.error_types[outcome], spec, message=message)
        result["mode"] = {"name": self.name, "outcome": outcome, "tests": []}
        return result, program, {"text": message, "mood": "worried" if outcome == "edited_elsewhere" else "neutral"}

    def _summary(self, config, outcome, number, result) -> dict:
        reasoning = REASONING[config["bug_type"]]
        if outcome == ErrorType.WRONG_OUTPUT.value:
            return {"text": f"Not fixed yet: test {number} still gives a different output. {reasoning}", "mood": "neutral"}
        return {"text": f"Test {number}: {summarize(result)['text']} {reasoning}", "mood": "worried"}
