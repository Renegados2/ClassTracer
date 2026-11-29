"""Convert construct: rewrite a working program with a different construct (e.g. while -> for).

The student starts from the teacher's working snippet and must keep its behaviour while
swapping one construct for another. A submission is correct when:

1. it passes every test case (the level's own tapes first, then the teacher's), and
2. an AST check of its Python form finds the target construct and no source construct.

So handing in the original unchanged always fails (wrong_construct), and so does an
equivalent program that dodges the target construct (e.g. an unrolled loop).

Outcomes: ``not_equivalent`` (a test case fails) and ``wrong_construct`` (all tests pass, the
construct check doesn't). ``contracts.diagnosis.ErrorType`` has no member for either yet, so
they map to WRONG_OUTPUT and INVALID_PROGRAM; the outcome name itself reaches the browser
in ``result["mode"]["outcome"]``. DUM-E's words point at equivalence, never at code.
"""

from __future__ import annotations

import ast
import dataclasses
import json

from django import forms
from django.core.exceptions import ValidationError

from apps.engine.interpreter import Status
from apps.engine.program import Issue, validate_program
from apps.engine.pycode import PythonConversionError, from_python, program_to_python
from apps.engine.services import run_level
from contracts.diagnosis import ErrorType

from ..schema import LevelSchemaError, validate_level
from .base import Mode, Outcome
from .registry import register

MAX_TEST_CASES = 8


@dataclasses.dataclass(frozen=True)
class Construct:
    name: str  # config value
    label: str  # how DUM-E names it
    block: str  # the block type that becomes this Python construct (apps/engine/pycode.py)
    node: type[ast.stmt]


CONSTRUCTS = {
    c.name: c
    for c in (
        Construct("while", "a while loop (“repeat while”)", "while", ast.While),
        Construct("for", "a for loop (“repeat times”)", "repeat", ast.For),
        Construct("if", "an if (“if”)", "if", ast.If),
    )
}
CONSTRUCT_CHOICES = [(c.name, c.name) for c in CONSTRUCTS.values()]


def constructs_in(program: list) -> set[str]:
    """Constructs the program's Python form uses, found with ast (never exec'd)."""
    tree = ast.parse(program_to_python(program or []))
    return {c.name for c in CONSTRUCTS.values() for node in ast.walk(tree) if isinstance(node, c.node)}


def _first_block(nodes, block_type: str) -> str | None:
    """Id of the first block of `block_type` (DUM-E points at it)."""
    for node in nodes or []:
        if not isinstance(node, dict):
            continue
        if node.get("type") == block_type:
            return node.get("id")
        found = _first_block(list(node.get("body") or []) + list(node.get("else") or []), block_type)
        if found:
            return found
    return None


def _cases(config: dict, spec) -> list[tuple[list, list]]:
    """(inputs, expected_outputs) per test case: the level's own tapes, then the teacher's."""
    cases = [(spec.inputs, spec.expected_outputs)]
    for case in config.get("test_cases", []):
        inputs = case.get("inputs", {})
        outputs = case["expected_outputs"]
        cases.append(([inputs[f"CT_INPUT_{i + 1}"] for i in range(len(inputs))], [outputs[f"CT_OUTPUT_{i + 1}"] for i in range(len(outputs))]))
    return cases


class ConvertConstructConfigForm(forms.Form):
    snippet_code = forms.CharField(
        label="Working program (Python)",
        help_text="The program students start from. It must pass every test case and use the source construct.",
        widget=forms.Textarea(attrs={"rows": 6, "class": "mono code-input", "spellcheck": "false"}),
    )
    source = forms.ChoiceField(choices=CONSTRUCT_CHOICES, initial="while", help_text="The construct students must remove.")
    target = forms.ChoiceField(choices=CONSTRUCT_CHOICES, initial="for", help_text="The construct students must use instead.")
    test_cases = forms.CharField(
        required=False,
        label="Extra test cases (JSON)",
        help_text=(
            'The level\'s own tapes are always test 1. Add more like '
            '[{"inputs": {"CT_INPUT_1": [4, 5]}, "expected_outputs": {"CT_OUTPUT_1": [8, 10]}}]. '
            "Students don't see them."
        ),
        widget=forms.Textarea(attrs={"rows": 4, "class": "mono", "spellcheck": "false"}),
    )


@register
class ConvertConstructMode(Mode):
    name = "convert_construct"
    label = "Convert the construct"
    description = "Students rewrite a working program with another construct (e.g. while → for) without changing what it does."
    ui = "modes/convert_construct.js"
    config_form = ConvertConstructConfigForm
    config_schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["snippet", "source", "target"],
        "properties": {
            "snippet": {"type": "program"},
            "source": {"type": "string", "enum": list(CONSTRUCTS)},
            "target": {"type": "string", "enum": list(CONSTRUCTS)},
            # Each case: {"inputs": {CT_INPUT_n: [...]}, "expected_outputs": {CT_OUTPUT_n: [...]}},
            # checked by check_config with the level schema's own tape rules.
            "test_cases": {"type": "array", "maxItems": MAX_TEST_CASES, "items": {"type": "object"}},
        },
    }
    error_types = {
        "converted": None,
        "not_equivalent": ErrorType.WRONG_OUTPUT,
        "wrong_construct": ErrorType.INVALID_PROGRAM,
        "empty": ErrorType.EMPTY_PROGRAM,
        "invalid": ErrorType.INVALID_PROGRAM,
    }

    # --- config ---------------------------------------------------------------

    def check_config(self, config, spec):
        source, target = CONSTRUCTS[config["source"]], CONSTRUCTS[config["target"]]
        if source is target:
            return [Issue("target", "must differ from the source construct")]
        if target.block not in spec.allowed:
            return [Issue("target", f"needs the “{target.block}” block, which this level doesn't allow")]
        snippet = config["snippet"]
        issues = validate_program(snippet, n_inputs=len(spec.inputs), n_outputs=len(spec.expected_outputs), allowed=spec.allowed, root="snippet")
        if issues:
            return issues
        used = constructs_in(snippet)
        if source.name not in used:
            issues.append(Issue("snippet", f"must use the source construct ({source.name})"))
        if target.name in used:
            issues.append(Issue("snippet", f"already uses the target construct ({target.name}), so there's nothing to convert"))
        # Every test case must have the level's tape layout and be passed by the snippet.
        # This reuses the level schema (tape rules + an in-process solution run: teachers author it).
        level = spec.to_dict()
        for i, case in enumerate(config.get("test_cases", [])):
            path = f"test_cases[{i}]"
            if set(case) - {"inputs", "expected_outputs"} or "expected_outputs" not in case:
                issues.append(Issue(path, 'must look like {"inputs": {...}, "expected_outputs": {...}}'))
                continue
            try:
                checked = validate_level({**level, "inputs": case.get("inputs", {}), "expected_outputs": case["expected_outputs"], "solution": snippet})
            except LevelSchemaError as exc:
                issues.extend(Issue(f"{path}.{issue.path}" if issue.path else path, issue.message) for issue in exc.issues)
                continue
            if (len(checked.inputs), len(checked.expected_outputs)) != (len(spec.inputs), len(spec.expected_outputs)):
                issues.append(Issue(path, f"needs {len(spec.inputs)} input and {len(spec.expected_outputs)} output tapes, like the level"))
        return issues

    def form_initial(self, config, spec):
        initial = {"source": config.get("source"), "target": config.get("target"), "snippet_code": program_to_python(config.get("snippet") or [])}
        if config.get("test_cases"):
            initial["test_cases"] = json.dumps(config["test_cases"])
        return initial

    def config_from_form(self, cleaned_data, spec):
        try:
            snippet, _ = from_python(
                cleaned_data["snippet_code"],
                n_inputs=len(spec.inputs),
                n_outputs=len(spec.expected_outputs),
                allowed=spec.allowed,
                labels={block.type: block.label for block in spec.blocks},
            )
        except PythonConversionError as exc:
            raise ValidationError({"snippet_code": str(exc)}) from exc
        config = {"snippet": snippet, "source": cleaned_data["source"], "target": cleaned_data["target"]}
        text = (cleaned_data.get("test_cases") or "").strip()
        if text:
            try:
                cases = json.loads(text)
            except ValueError as exc:
                raise ValidationError({"test_cases": f"isn't valid JSON: {exc}"}) from exc
            if not isinstance(cases, list):
                raise ValidationError({"test_cases": "must be a JSON list of test cases"})
            config["test_cases"] = cases
        return config

    def public_config(self, config, spec):
        source, target = CONSTRUCTS[config["source"]], CONSTRUCTS[config["target"]]
        return {
            "source": source.name,
            "target": target.name,
            "prompt": f"This program works. Rewrite it with {target.label} instead of {source.label}. It must still do exactly the same.",
            "test_count": 1 + len(config.get("test_cases", [])),  # how many, never the tapes
        }

    def snippet(self, config, spec):
        return config["snippet"]

    # --- the validator ----------------------------------------------------------

    def check(self, config, spec, data):
        program = data.get("program")
        source, target = CONSTRUCTS[config["source"]], CONSTRUCTS[config["target"]]
        steps = 0
        cases = _cases(config, spec)
        for number, (inputs, outputs) in enumerate(cases, start=1):
            result = run_level(dataclasses.replace(spec, inputs=inputs, expected_outputs=outputs), program)
            steps = max(steps, result.get("steps", 0))
            status = result["status"]
            if status == Status.PASSED:
                continue
            if status == Status.EMPTY_PROGRAM:
                return Outcome("empty", "There's no program under ▶ start.")
            if status == Status.INVALID_PROGRAM:
                error = result.get("error") or {}
                return Outcome("invalid", error.get("message", ""), failing_block=error.get("block"))
            error = result.get("error") or {}
            return Outcome(
                "not_equivalent",
                f"test {number}: {error['type']}" if error.get("type") else f"test {number}: different output",
                failing_block=result.get("failing_block"),
                steps=result.get("steps", 0),
                details={"failed_test": number, "error": error.get("type"), "test_count": len(cases)},
            )
        used = constructs_in(program)
        if source.name in used or target.name not in used:
            still_source = source.name in used
            return Outcome(
                "wrong_construct",
                f"still uses {source.name}" if still_source else f"doesn't use {target.name}",
                failing_block=_first_block(program, source.block) if still_source else None,
                steps=steps,
                details={"still_uses_source": still_source, "uses_target": target.name in used,
                         "source_label": source.label, "target_label": target.label},
            )
        return Outcome("converted", steps=steps, details={"test_count": len(cases)})

    def summary(self, outcome, result):
        # Never code: DUM-E talks about behaviour and constructs, not how to write them.
        details = result.get("mode", {})
        if outcome.name == "converted":
            return {"text": "Converted! Same behaviour on every test, new construct. Nice work!", "mood": "happy"}
        if outcome.name == "not_equivalent":
            test = details.get("failed_test", 1)
            error = details.get("error")
            what = f"stops with {error}" if error else "writes something different"
            return {
                "text": f"On test {test} your program {what}, but the original didn't. "
                "Compare them: does yours read the same values, write the same values, and repeat the same number of times?",
                "mood": "sad",
            }
        if outcome.name == "wrong_construct":
            source, target = details.get("source_label"), details.get("target_label")
            if details.get("still_uses_source"):
                text = f"Same behaviour, good! But it still uses {source}. Do that work with {target} instead."
            else:
                text = f"Same behaviour, good! But it doesn't use {target} yet. The level asks you to do the work with one."
            return {"text": text, "mood": "neutral"}
        if outcome.name == "empty":
            return {"text": "Snap the program back under ▶ start, then change it step by step.", "mood": "neutral"}
        return None  # invalid: the standard summary explains the engine's message
