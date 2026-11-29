"""Fix the bug: the student gets a buggy program and may change only the lines (or slots) the
teacher marked. The fix is judged by running it on the teacher's test cases.

How edits are checked: both programs are rendered with `program_to_python`, which is canonical
(blocks <-> Python round-trip, and the code is a fixed point). So it doesn't matter whether the
student edited blocks or Python: the same program gives the same lines.

- A line in ``editable_lines`` may change freely (same number of lines overall).
- A line with ``editable_slots`` keeps its statement; only the marked slot may differ.
  A slot is ``"<line>:<path>"``: the path names args from the line's statement down, and may end
  in a param, e.g. ``3:condition``, ``2:value.right``, ``2:value.op``.
- Every other line must stay exactly the same.

Line numbers in the config count the lines of `program_to_python(buggy)`, starting at 1.
Teachers don't type them: they end a line of their buggy code with ``# editable`` or
``# editable: value.op`` in the level editor.

The expected outputs come from the teacher; the "actual" outputs shown to students come from
running the buggy program, so they are always true. The teacher's optional reference fix must
obey the same edit rules and pass every test (checked when saving).
"""

from __future__ import annotations

import copy
import dataclasses
import re

from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError

from apps.engine import interpreter
from apps.engine.program import Issue, validate_program
from apps.engine.pycode import PythonConversionError, from_python, program_to_python, to_python
from apps.engine.services import run_level
from contracts.diagnosis import ErrorType, error_type_for

from .base import Mode, Outcome
from .registry import register

BUG_TYPES = {
    "operator": "Wrong operator",
    "off_by_one": "Off by one",
    "inverted_condition": "Inverted condition",
    "loop_bound": "Wrong loop bound",
}

# Reasoning prompts per bug type. They point at *where to look*, never at the fix.
BUG_HINTS = {
    "operator": "Look at the operator on the marked line. Does it combine the values the way the task needs?",
    "off_by_one": "Compare your output with the expected one. Is something off by exactly one? Check where counting starts and stops.",
    "inverted_condition": "Read the condition on the marked line aloud. Is it true exactly when it should be, or the opposite?",
    "loop_bound": "Count how many times the loop runs. Is that the number of times the task needs?",
}

MAX_TESTS = 6
MAX_TAPE = 30
MAX_TEXT = 20
MAX_INT = 10**6
MAX_MARKS = 10

_MARKER = re.compile(r"#\s*editable\b(?:\s*:\s*(?P<slots>[^#]*?))?\s*$", re.IGNORECASE)
_SLOT = re.compile(r"^(?P<line>[1-9]\d*):(?P<path>[a-z_]+(?:\.[a-z_]+)*)$")
_SLOT_WORDS = {"condition": "condition", "times": "repeat count", "value": "value", "left": "left side",
               "right": "right side", "op": "operator", "var": "variable name", "tape": "tape number"}


# --- program helpers -----------------------------------------------------------------


def _strip_ids(node):
    if isinstance(node, list):
        return [_strip_ids(n) for n in node]
    if isinstance(node, dict):
        return {k: _strip_ids(v) for k, v in node.items() if k != "id"}
    return node


def _statements(nodes):
    for node in nodes or []:
        yield node
        yield from _statements(node.get("body"))
        yield from _statements(node.get("else"))


def _statement_lines(program: list) -> dict[int, dict]:
    """Canonical line (as in program_to_python, 1-based) -> the statement that starts there."""
    clone = _strip_ids(program)
    originals = {}
    for i, (orig, node) in enumerate(zip(_statements(program), _statements(clone))):
        node["id"] = f"s{i}"
        originals[node["id"]] = orig
    source, lines = to_python(clone, [], 0)
    offset = len(source.splitlines()) - len(program_to_python(clone).splitlines())
    return {lines[key] - offset: orig for key, orig in originals.items()}


def _lines(program: list) -> list[str]:
    return program_to_python(program).splitlines()


def _parse_slot(slot: str) -> tuple[int, tuple[str, ...]]:
    match = _SLOT.match(slot)
    return int(match["line"]), tuple(match["path"].split("."))


def _resolve(statement: dict, path: tuple[str, ...]) -> bool:
    """Does `path` name an arg or param of `statement` (args down, a param may end it)?"""
    node = statement
    for i, seg in enumerate(path):
        last = i == len(path) - 1
        if isinstance(node.get("args"), dict) and isinstance(node["args"].get(seg), dict):
            node = node["args"][seg]
        elif last and isinstance(node.get("params"), dict) and seg in node["params"]:
            return True
        else:
            return False
    return True


def _same_header(a: dict | None, b: dict | None, wild: set[tuple], path: tuple = ()) -> bool:
    """Same block (params and args, not bodies), except at the wildcard paths."""
    if path in wild:
        return True
    if a is None or b is None:
        return a is b
    if a.get("type") != b.get("type"):
        return False
    pa, pb = a.get("params") or {}, b.get("params") or {}
    if any(pa.get(k) != pb.get(k) for k in set(pa) | set(pb) if path + (k,) not in wild):
        return False
    aa, ab = a.get("args") or {}, b.get("args") or {}
    return all(_same_header(aa.get(k), ab.get(k), wild, path + (k,)) for k in set(aa) | set(ab))


def edit_problem(config: dict, program: list) -> tuple[str, int] | None:
    """("count" | "changed", canonical line) for the first edit outside the marked parts, or None."""
    before, after = _lines(config["buggy"]), _lines(program)
    editable = set(config.get("editable_lines", []))
    slots: dict[int, set[tuple]] = {}
    for slot in config.get("editable_slots", []):
        line, path = _parse_slot(slot)
        slots.setdefault(line, set()).add(path)
    if len(before) != len(after):
        first = next((i for i, (x, y) in enumerate(zip(before, after), 1) if x != y and i not in editable), None)
        return "count", first or min(len(before), len(after)) + 1
    old, new = (_statement_lines(config["buggy"]), _statement_lines(program)) if slots else ({}, {})
    for n, (x, y) in enumerate(zip(before, after), 1):
        if n in editable or x == y:
            continue
        indent_same = len(x) - len(x.lstrip()) == len(y) - len(y.lstrip())
        if n in slots and indent_same and _same_header(old.get(n), new.get(n), slots[n]):
            continue
        return "changed", n
    return None


def _engine_limits() -> dict:
    config = settings.ENGINE_SANDBOX
    return {"max_steps": config["MAX_STEPS"], "max_output_items": config["MAX_OUTPUT_ITEMS"]}


def _outputs(result: dict) -> list[list]:
    return [tape["actual"] for tape in result["tapes"]["outputs"]]


def _error_name(result: dict) -> str | None:
    error = result.get("error") or {}
    return error.get("type") if result["status"] not in ("passed", "failed") else None


# --- teacher form ----------------------------------------------------------------------


def _parse_value(token: str):
    token = token.strip()
    if re.fullmatch(r"-?\d+", token):
        return int(token)
    if len(token) >= 2 and token[0] == token[-1] and token[0] in "\"'":
        return token[1:-1]
    return token


def _parse_tapes(text: str) -> list[list]:
    return [[_parse_value(v) for v in tape.split(",") if v.strip()] for tape in text.split(";")]


def _format_tapes(tapes: list[list]) -> str:
    return " ; ".join(", ".join(str(v) for v in tape) for tape in tapes)


class FixBugConfigForm(forms.Form):
    prompt = forms.CharField(
        required=False, max_length=300, widget=forms.Textarea(attrs={"rows": 2}),
        help_text="Optional. What the program should do; DUM-E says it when the level starts.",
    )
    bug_type = forms.ChoiceField(choices=list(BUG_TYPES.items()), help_text="Chooses DUM-E's hints. Students don't see it.")
    buggy_code = forms.CharField(
        label="Buggy program (Python)",
        widget=forms.Textarea(attrs={"rows": 8, "class": "mono code-input", "spellcheck": "false"}),
        help_text="End each line students may change with “# editable”. To allow only one part of a line, "
        "name it: “# editable: condition”, “# editable: value.op”, “# editable: value.right”.",
    )
    tests = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 4, "class": "mono", "spellcheck": "false"}),
        help_text="One test per line: inputs | expected outputs. Values with commas, tapes with “;”. "
        "Example: “1, 2, 3 | 2, 4, 6”. Empty: the level's own tapes.",
    )
    fix_code = forms.CharField(
        required=False,
        label="Your fix (Python, optional)",
        widget=forms.Textarea(attrs={"rows": 6, "class": "mono code-input", "spellcheck": "false"}),
        help_text="Checked on save: it may change only the marked lines and must pass every test. Never shown to students.",
    )


# --- the mode --------------------------------------------------------------------------


@register
class FixBugMode(Mode):
    name = "fix_bug"
    label = "Fix the bug"
    description = "Students get a buggy program and may change only the lines you mark. Their fix must pass your tests."
    ui = "modes/fix_bug.js"
    config_form = FixBugConfigForm
    config_schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["bug_type", "buggy", "tests"],
        "properties": {
            "prompt": {"type": "string", "maxLength": 300},
            "bug_type": {"type": "string", "enum": list(BUG_TYPES)},
            "buggy": {"type": "program"},
            "editable_lines": {"type": "array", "maxItems": MAX_MARKS, "items": {"type": "integer", "minimum": 1}},
            "editable_slots": {"type": "array", "maxItems": MAX_MARKS, "items": {"type": "string", "maxLength": 80}},
            "tests": {
                "type": "array",
                "maxItems": MAX_TESTS,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["inputs", "expected"],
                    "properties": {
                        "inputs": {"type": "array", "items": {"type": "array", "maxItems": MAX_TAPE}},
                        "expected": {"type": "array", "items": {"type": "array", "maxItems": MAX_TAPE}},
                    },
                },
            },
            "fix": {"type": "program"},
        },
    }
    error_types = {
        "fixed": None,
        "wrong": ErrorType.WRONG_OUTPUT,
        "unchanged": ErrorType.WRONG_OUTPUT,
        "outside": ErrorType.INVALID_PROGRAM,
        "invalid": ErrorType.INVALID_PROGRAM,
        "empty": ErrorType.EMPTY_PROGRAM,
        # A test run that crashes keeps the engine's own kind (ZeroDivisionError, infinite loop, ...).
        **{error_type.value: error_type for error_type in ErrorType},
    }

    # --- config ---------------------------------------------------------------

    def check_config(self, config, spec):
        n_in, n_out = len(spec.inputs), len(spec.expected_outputs)
        issues = validate_program(config["buggy"], n_inputs=n_in, n_outputs=n_out, allowed=spec.allowed, root="buggy")
        if issues:
            return issues
        if not config["buggy"]:
            return [Issue("buggy", "the buggy program is empty")]
        lines, statements = _lines(config["buggy"]), _statement_lines(config["buggy"])

        for i, line in enumerate(config.get("editable_lines", [])):
            if line > len(lines):
                issues.append(Issue(f"editable_lines[{i}]", f"line {line} doesn't exist (the program has {len(lines)})"))
        for i, slot in enumerate(config.get("editable_slots", [])):
            if not _SLOT.match(slot):
                issues.append(Issue(f"editable_slots[{i}]", f"“{slot}” should look like 3:condition or 2:value.op"))
                continue
            line, path = _parse_slot(slot)
            if line not in statements:
                issues.append(Issue(f"editable_slots[{i}]", f"line {line} has no statement"))
            elif not _resolve(statements[line], path):
                issues.append(Issue(f"editable_slots[{i}]", f"line {line} has no “{'.'.join(path)}” to change"))
        if not config.get("editable_lines") and not config.get("editable_slots"):
            issues.append(Issue("editable_lines", "mark at least one line (or part of a line) students may change"))

        if not config["tests"]:
            issues.append(Issue("tests", "add at least one test case"))
        for i, test in enumerate(config["tests"]):
            for key, count in (("inputs", n_in), ("expected", n_out)):
                tapes = test[key]
                if len(tapes) != count:
                    issues.append(Issue(f"tests[{i}].{key}", f"needs {count} tape(s), like the level"))
                for value in (v for tape in tapes for v in tape):
                    ok_int = isinstance(value, int) and not isinstance(value, bool) and abs(value) <= MAX_INT
                    ok_text = isinstance(value, str) and len(value) <= MAX_TEXT
                    if not (ok_int or ok_text):
                        issues.append(Issue(f"tests[{i}].{key}", f"{value!r} isn't a whole number or a short text"))
                        break
        if issues:
            return issues

        # Teachers author these, so they run in-process (like a level's solution check).
        results = [self._run_trusted(config["buggy"], test, spec) for test in config["tests"]]
        if all(r["status"] == "passed" for r in results):
            issues.append(Issue("buggy", "the buggy program passes every test, so there is no bug to find"))

        if "fix" in config:
            fix_issues = validate_program(config["fix"], n_inputs=n_in, n_outputs=n_out, allowed=spec.allowed, root="fix")
            if fix_issues:
                return issues + fix_issues
            problem = edit_problem(config, config["fix"])
            if problem:
                issues.append(Issue("fix", f"the fix changes line {problem[1]}, which isn't marked as editable"))
            for i, test in enumerate(config["tests"], 1):
                if self._run_trusted(config["fix"], test, spec)["status"] != "passed":
                    issues.append(Issue("fix", f"the fix doesn't pass test {i}"))
                    break
        return issues

    def _run_trusted(self, program, test, spec) -> dict:
        return interpreter.run(program, test["inputs"], test["expected"], allowed=spec.allowed, limits=_engine_limits())

    def form_initial(self, config, spec):
        marks: dict[int, list[str]] = {line: [] for line in config.get("editable_lines", [])}
        for slot in config.get("editable_slots", []):
            line, path = _parse_slot(slot)
            marks.setdefault(line, []).append(".".join(path))
        code = []
        for n, text in enumerate(_lines(config["buggy"]), 1):
            if n in marks:
                text += "  # editable" + (": " + ", ".join(marks[n]) if marks[n] and n not in config.get("editable_lines", []) else "")
            code.append(text)
        initial = {
            "prompt": config.get("prompt", ""),
            "bug_type": config["bug_type"],
            "buggy_code": "\n".join(code) + "\n",
            "tests": "\n".join(f"{_format_tapes(t['inputs'])} | {_format_tapes(t['expected'])}" for t in config["tests"]),
        }
        if config.get("fix"):
            initial["fix_code"] = program_to_python(config["fix"])
        return initial

    def _convert(self, code: str, spec, field: str) -> tuple[list, dict]:
        try:
            return from_python(
                code, n_inputs=len(spec.inputs), n_outputs=len(spec.expected_outputs), allowed=spec.allowed,
                labels={block.type: block.label for block in spec.blocks},
            )
        except PythonConversionError as exc:
            raise ValidationError({field: str(exc)}) from exc

    def config_from_form(self, cleaned_data, spec):
        code = cleaned_data["buggy_code"]
        buggy, source_lines = self._convert(code, spec, "buggy_code")
        canonical = {id(node): line for line, node in _statement_lines(buggy).items()} if buggy else {}
        by_source: dict[int, list[dict]] = {}
        for node in _statements(buggy):
            by_source.setdefault(source_lines.get(node.get("id")), []).append(node)

        editable_lines, editable_slots, errors = [], [], []
        for n, text in enumerate(code.splitlines(), 1):
            mark = _MARKER.search(text)
            if not mark:
                continue
            nodes = by_source.get(n, [])
            if len(nodes) != 1:
                errors.append(f"line {n}: put “# editable” on a line with exactly one statement")
                continue
            line = canonical[id(nodes[0])]
            slots = [s.strip() for s in (mark["slots"] or "").split(",") if s.strip()]
            if slots:
                editable_slots += [f"{line}:{slot}" for slot in slots]
            else:
                editable_lines.append(line)
        if errors:
            raise ValidationError({"buggy_code": errors})

        tests = []
        for n, row in enumerate((cleaned_data.get("tests") or "").splitlines(), 1):
            if not row.strip():
                continue
            if row.count("|") != 1:
                raise ValidationError({"tests": f"line {n}: write inputs | expected outputs"})
            inputs, expected = row.split("|")
            tests.append({"inputs": _parse_tapes(inputs), "expected": _parse_tapes(expected)})
        if not tests:
            tests = [{"inputs": [list(t) for t in spec.inputs], "expected": [list(t) for t in spec.expected_outputs]}]

        config = {"bug_type": cleaned_data["bug_type"], "buggy": buggy, "tests": tests}
        if (cleaned_data.get("prompt") or "").strip():
            config["prompt"] = cleaned_data["prompt"].strip()
        if editable_lines:
            config["editable_lines"] = sorted(set(editable_lines))
        if editable_slots:
            config["editable_slots"] = list(dict.fromkeys(editable_slots))
        if (cleaned_data.get("fix_code") or "").strip():
            config["fix"], _ = self._convert(cleaned_data["fix_code"], spec, "fix_code")
        return config

    # --- what students see --------------------------------------------------------

    def _offset(self, config, spec) -> int:
        """Line numbers in the student's code view include the tape header; match them."""
        full, _ = to_python(config["buggy"], spec.inputs, len(spec.expected_outputs))
        return len(full.splitlines()) - len(_lines(config["buggy"]))

    def public_config(self, config, spec):
        offset = self._offset(config, spec)
        editable = set(config.get("editable_lines", []))
        slots: dict[int, list[str]] = {}
        for slot in config.get("editable_slots", []):
            line, path = _parse_slot(slot)
            slots.setdefault(line, []).append(" of the ".join(_SLOT_WORDS.get(p, p) for p in reversed(path)))
        lines = [
            {"n": n + offset, "text": text, "editable": n in editable, "slots": slots.get(n, [])}
            for n, text in enumerate(_lines(config["buggy"]), 1)
        ]
        tests = []
        for test in config["tests"]:
            result = self._run_trusted(config["buggy"], test, spec)
            tests.append({"inputs": test["inputs"], "expected": test["expected"], "actual": _outputs(result), "error": _error_name(result)})
        return {"prompt": config.get("prompt", ""), "lines": lines, "tests": tests}  # never the fix or the bug type

    def snippet(self, config, spec):
        return config["buggy"]

    # --- the validator ----------------------------------------------------------

    def check(self, config, spec, data):
        program = data.get("program")
        if not isinstance(program, list) or not program:
            return Outcome("empty", "the program is empty")
        n_in, n_out = len(spec.inputs), len(spec.expected_outputs)
        issues = validate_program(program, n_inputs=n_in, n_outputs=n_out, allowed=spec.allowed)
        if issues:
            return Outcome("invalid", str(issues[0]))

        problem = edit_problem(config, program)
        if problem:
            kind, line = problem
            shown = line + self._offset(config, spec)
            message = "don't add or remove lines" if kind == "count" else f"line {shown} isn't one you may change"
            statement = _statement_lines(program).get(line) if kind == "changed" else None
            return Outcome("outside", message, failing_block=(statement or {}).get("id"), details={"line": shown})
        if _strip_ids(program) == _strip_ids(config["buggy"]):
            return Outcome("unchanged", details={"hint": BUG_HINTS[config["bug_type"]]})

        tests, steps, crash = [], 0, None
        for test in config["tests"]:
            result = run_level(dataclasses.replace(spec, inputs=test["inputs"], expected_outputs=test["expected"]), copy.deepcopy(program))
            steps += result["steps"]
            tests.append({"passed": result["status"] == "passed", "actual": _outputs(result), "error": _error_name(result)})
            kind = error_type_for(result)
            if crash is None and kind not in (None, ErrorType.WRONG_OUTPUT):
                crash = (kind, (result.get("error") or {}).get("message", ""))
        passed = sum(t["passed"] for t in tests)
        details = {"tests": tests, "passed": passed, "total": len(tests), "hint": BUG_HINTS[config["bug_type"]]}
        if crash:
            # No failing_block: DUM-E's kick would remove a line the student may not touch.
            return Outcome(crash[0].value, crash[1], steps=steps, details=details)
        if passed < len(tests):
            return Outcome("wrong", steps=steps, details=details)
        return Outcome("fixed", steps=steps, details={"tests": tests, "passed": passed, "total": len(tests)})

    def evaluate(self, config, spec, data):
        # Log the student's attempted fix on the Attempt, not the buggy snippet.
        result, _snippet, summary = super().evaluate(config, spec, data)
        program = data.get("program") if isinstance(data.get("program"), list) else []
        return result, program, summary

    def summary(self, outcome, result):
        info = result.get("mode", {})
        hint = info.get("hint", "")
        score = f"{info.get('passed')} of {info.get('total')} tests pass. " if "total" in info else ""
        if outcome.name == "fixed":
            return {"text": f"Bug squashed! All {info['total']} tests pass. Great debugging!", "mood": "happy"}
        if outcome.name == "wrong":
            return {"text": f"Not fixed yet: {score}{hint}", "mood": "neutral"}
        if outcome.name == "unchanged":
            return {"text": f"The program is still the buggy one. {hint}", "mood": "neutral"}
        if outcome.name == "outside":
            return {"text": f"Only the marked lines may change: {outcome.message}. Undo that change and look at the marked lines.", "mood": "worried"}
        if outcome.name == "empty":
            return {"text": "The program is gone! Reload the level to get the buggy program back.", "mood": "worried"}
        if outcome.name == "invalid":
            return {"text": f"That program can't run: {outcome.message}.", "mood": "worried"}
        if outcome.name in (ErrorType.INFINITE_LOOP.value, ErrorType.TIMEOUT.value):
            return {"text": f"A test never finished. Does a loop run forever? {score}{hint}", "mood": "worried"}
        error = (result.get("error") or {}).get("type", "An error")
        return {"text": f"{error} in a test! {score}{hint}", "mood": "worried"}
