"""The default mode: build a block program that fills the output tapes (unchanged behaviour)."""

from __future__ import annotations

from apps.engine.services import run_level
from contracts.diagnosis import ErrorType

from .base import Mode
from .registry import register


@register
class DefaultMode(Mode):
    name = "default"
    label = "Build the program (blocks)"
    description = "Students build a program from the allowed blocks. The engine runs it against the tapes."
    # The engine itself reports these; listed so the registry documents every mode's kinds.
    error_types = {"passed": None, **{error_type.value: error_type for error_type in ErrorType}}

    def evaluate(self, config, spec, data):
        program = data.get("program")
        return run_level(spec, program), program, None
