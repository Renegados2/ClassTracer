"""Dummy mode: a framework demo, not a real exercise.

The student may see a snippet (as blocks, or as Python with </>) and types one answer, which
is compared with the teacher's. It exercises every piece a real mode needs: a config schema
with a cross-check, a teacher form, a student UI component, a validator and an ErrorType
mapping. Teachers only get it with DEBUG on.
"""

from __future__ import annotations

from django import forms
from django.core.exceptions import ValidationError

from apps.engine.program import validate_program
from apps.engine.pycode import PythonConversionError, from_python, program_to_python
from contracts.diagnosis import ErrorType

from .base import Mode, Outcome
from .registry import register

MAX_ANSWER = 200


class DummyConfigForm(forms.Form):
    prompt = forms.CharField(max_length=500, widget=forms.Textarea(attrs={"rows": 2}), help_text="The question students see.")
    answer = forms.CharField(max_length=MAX_ANSWER, help_text="Compared ignoring spaces at the ends.")
    case_sensitive = forms.BooleanField(required=False, help_text="Off: “Yes” and “yes” both count.")
    snippet_code = forms.CharField(
        required=False,
        label="Snippet (Python)",
        help_text="Optional program to show, using only the allowed blocks. Students can view it as blocks or Python.",
        widget=forms.Textarea(attrs={"rows": 5, "class": "mono code-input", "spellcheck": "false"}),
    )


@register
class DummyMode(Mode):
    name = "dummy"
    label = "Dummy (framework demo)"
    description = "Students type one answer, compared with yours. For testing the mode framework."
    demo = True
    ui = "modes/dummy.js"
    config_form = DummyConfigForm
    config_schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["prompt", "answer"],
        "properties": {
            "prompt": {"type": "string", "minLength": 1, "maxLength": 500},
            "answer": {"type": "string", "minLength": 1, "maxLength": MAX_ANSWER},
            "case_sensitive": {"type": "boolean"},
            "snippet": {"type": "program"},
        },
    }
    error_types = {"correct": None, "wrong": ErrorType.WRONG_OUTPUT, "blank": ErrorType.EMPTY_PROGRAM}

    # --- config ---------------------------------------------------------------

    def check_config(self, config, spec):
        if "snippet" not in config:
            return []
        return validate_program(
            config["snippet"], n_inputs=len(spec.inputs), n_outputs=len(spec.expected_outputs), allowed=spec.allowed, root="snippet"
        )

    def form_initial(self, config, spec):
        initial = {k: config[k] for k in ("prompt", "answer", "case_sensitive") if k in config}
        if config.get("snippet"):
            initial["snippet_code"] = program_to_python(config["snippet"])
        return initial

    def config_from_form(self, cleaned_data, spec):
        config = {
            "prompt": cleaned_data["prompt"].strip(),
            "answer": cleaned_data["answer"].strip(),
            "case_sensitive": bool(cleaned_data.get("case_sensitive")),
        }
        code = cleaned_data.get("snippet_code") or ""
        if code.strip():
            try:
                config["snippet"], _ = from_python(
                    code,
                    n_inputs=len(spec.inputs),
                    n_outputs=len(spec.expected_outputs),
                    allowed=spec.allowed,
                    labels={block.type: block.label for block in spec.blocks},
                )
            except PythonConversionError as exc:
                raise ValidationError({"snippet_code": str(exc)}) from exc
        return config

    def public_config(self, config, spec):
        return {"prompt": config["prompt"]}  # never the answer

    def snippet(self, config, spec):
        return config.get("snippet")

    # --- the validator ----------------------------------------------------------

    def check(self, config, spec, data):
        answer = data.get("answer")
        answer = answer.strip()[:MAX_ANSWER] if isinstance(answer, str) else ""
        if not answer:
            return Outcome("blank", "Type an answer first.")
        expected = config["answer"].strip()
        same = answer == expected if config.get("case_sensitive") else answer.casefold() == expected.casefold()
        return Outcome("correct" if same else "wrong", details={"answer": answer})

    def summary(self, outcome, result):
        return {
            "correct": {"text": "That's right. Great job!", "mood": "happy"},
            "wrong": {"text": "That's not it yet. Look at the program again.", "mood": "neutral"},
            "blank": {"text": "Type your answer in the box first.", "mood": "neutral"},
        }[outcome.name]

