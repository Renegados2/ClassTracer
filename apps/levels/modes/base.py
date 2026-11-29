"""What a level mode is, and how its verdict becomes an ordinary engine result.

A mode changes what the student is asked to do on a level (build a program, fill in a
condition, predict an output, ...). Each mode provides:

- ``config_schema``: the JSON schema of ``Level.mode_config`` (see ``config_schema.py``), plus
  ``check_config()`` for rules a schema can't express (e.g. a snippet uses only allowed blocks);
- ``config_form``: the teacher's form for that config (rendered by the level editor);
- ``ui``: the student UI component, an ES module under ``static/js/game/`` (None = the
  standard block editor alone);
- ``check()``: the validator. It judges a submission deterministically and returns an
  ``Outcome`` naming one of the mode's outcomes;
- ``error_types``: outcome name -> ``contracts.diagnosis.ErrorType`` (None = solved).

``engine_result()`` encodes an Outcome as the dict the engine returns, chosen so that
``contracts.diagnosis.error_type_for()`` gives back exactly the mapped ErrorType. That is why
every mode logs Attempts through the existing ``record_attempt`` and gets the existing
Diagnosis, StudentProfile stats and help ladder (hints via ``ai_service``) for free.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar

from django import forms

from apps.engine.interpreter import Status
from apps.engine.program import Issue
from contracts.diagnosis import ENGINE_ERRORS, ErrorType

from .config_schema import validate_config

# ErrorType -> engine error name, for the kinds the engine reports as status "error".
_ENGINE_NAMES = {error_type: name for name, error_type in ENGINE_ERRORS.items()}
_BY_STATUS = {
    ErrorType.WRONG_OUTPUT: Status.FAILED,
    ErrorType.EMPTY_PROGRAM: Status.EMPTY_PROGRAM,
    ErrorType.UNCONNECTED_BLOCKS: Status.INVALID_PROGRAM,
    ErrorType.INVALID_PROGRAM: Status.INVALID_PROGRAM,
    ErrorType.INFINITE_LOOP: Status.STEP_LIMIT,
    ErrorType.TIMEOUT: Status.TIMEOUT,
}


@dataclass(frozen=True)
class Outcome:
    """A mode's verdict on one submission."""

    name: str  # a key of the mode's error_types
    message: str = ""  # shown to the student by DUM-E; never the solution
    failing_block: str | None = None  # block to blame (DUM-E kicks it in blocks view)
    steps: int = 0
    details: dict = field(default_factory=dict)  # extra JSON for the browser (mode UI)


def engine_result(error_type: ErrorType | None, spec, *, message: str = "", failing_block: str | None = None, steps: int = 0) -> dict:
    """An engine-shaped result dict that ``error_type_for()`` classifies as `error_type`.

    The tapes are the level's own, with nothing written: a mode doesn't run the program,
    so the browser shows the starting tapes and the expected outputs are not revealed.
    """
    passed = error_type is None
    if passed:
        status, error = Status.PASSED, None
    elif error_type in _BY_STATUS:
        status = _BY_STATUS[error_type]
        error = None
        if status == Status.INVALID_PROGRAM:
            # error_type_for() recognises an unconnected block by this wording.
            text = "the slot is empty" if error_type == ErrorType.UNCONNECTED_BLOCKS else (message or "this isn't allowed here")
            error = {"type": "InvalidProgram", "message": f"InvalidProgram: {text}", "block": failing_block}
        elif status in (Status.STEP_LIMIT, Status.TIMEOUT):
            error = {"type": _ENGINE_NAMES[error_type], "message": message or error_type.value, "block": failing_block}
    else:
        status = Status.ERROR
        name = _ENGINE_NAMES.get(error_type, "RuntimeError")
        error = {"type": name, "message": message or error_type.value, "block": failing_block}
    return {
        "success": passed,
        "status": status,
        "steps": steps,
        "tapes": {
            "inputs": [{"name": f"CT_INPUT_{i + 1}", "values": list(t), "consumed": 0} for i, t in enumerate(spec.inputs)],
            "outputs": [
                {"name": f"CT_OUTPUT_{i + 1}", "actual": [], "expected": list(t), "matches": passed, "first_mismatch": None if passed else 0}
                for i, t in enumerate(spec.expected_outputs)
            ],
        },
        "variables": {},
        "error": error,
        "failing_block": failing_block if not passed else None,
        "trace": [],
        "trace_truncated": False,
    }


class EmptyConfigForm(forms.Form):
    """Config form of a mode that has no settings."""


class Mode:
    """Base class of a level mode. Subclass it and decorate with ``@register``."""

    name: ClassVar[str]
    label: ClassVar[str]
    description: ClassVar[str] = ""
    config_schema: ClassVar[dict] = {"type": "object", "properties": {}, "additionalProperties": False}
    config_form: ClassVar[type[forms.Form]] = EmptyConfigForm
    ui: ClassVar[str | None] = None  # path under static/js/game/
    error_types: ClassVar[dict[str, ErrorType | None]] = {"solved": None}
    demo: ClassVar[bool] = False  # framework demo: only offered to teachers when DEBUG is on

    # --- config ---------------------------------------------------------------

    def validate(self, config, spec) -> list[Issue]:
        """Every problem with `config` for this level: schema first, then the mode's own rules."""
        issues = validate_config(self.config_schema, config)
        return issues or self.check_config(config, spec)

    def check_config(self, config: dict, spec) -> list[Issue]:
        return []

    def form_initial(self, config: dict, spec) -> dict:
        """Initial values of `config_form` for an existing config."""
        return dict(config)

    def config_from_form(self, cleaned_data: dict, spec) -> dict:
        """Build mode_config from the teacher's form. Raise ValidationError({field: msg}) on problems."""
        return {k: v for k, v in cleaned_data.items() if v not in (None, "")}

    def public_config(self, config: dict, spec) -> dict:
        """What the student's browser may see. Override to hide answers."""
        return {}

    def snippet(self, config: dict, spec) -> list | None:
        """A block program to show the student (blocks or Python via </>), or None."""
        return None

    # --- the validator ----------------------------------------------------------

    def check(self, config: dict, spec, data: dict) -> Outcome:
        """Judge the POSTed submission `data` deterministically (never with AI)."""
        raise NotImplementedError

    def summary(self, outcome: Outcome, result: dict) -> dict | None:
        """DUM-E's words for the outcome ({text, mood}), or None for the standard summary."""
        return None

    def evaluate(self, config: dict, spec, data: dict) -> tuple[dict, list, dict | None]:
        """(engine-shaped result, program to log on the Attempt, DUM-E summary or None)."""
        outcome = self.check(config, spec, data)
        if outcome.name not in self.error_types:
            raise ValueError(f"mode {self.name!r} returned unknown outcome {outcome.name!r}")
        result = engine_result(
            self.error_types[outcome.name],
            spec,
            message=outcome.message,
            failing_block=outcome.failing_block,
            steps=outcome.steps,
        )
        result["mode"] = {"name": self.name, "outcome": outcome.name, **outcome.details}
        return result, self.snippet(config, spec) or [], self.summary(outcome, result)
