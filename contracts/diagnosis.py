"""What went wrong in a run, in terms every workstream shares (pure Python, no Django).

ErrorType is the closed list of error kinds. It contains the six agreed kinds plus one per
error the engine can produce (`apps/engine/interpreter.py`, `sandbox.py`). A test fails if
the engine reports an error name that is not mapped here.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum


class ErrorType(StrEnum):
    # Agreed kinds
    EMPTY_PROGRAM = "empty_program"  # nothing under ▶ start
    INFINITE_LOOP = "infinite_loop"  # step limit reached
    EMPTY_TAPE = "empty_tape"  # read from an input tape with no values left
    WRONG_OUTPUT = "wrong_output"  # ran fine, outputs differ from the expected tapes
    RUNTIME_ERROR = "runtime_error"  # any other runtime error (fallback)
    UNCONNECTED_BLOCKS = "unconnected_blocks"  # empty slot, or blocks only outside ▶ start
    # Extended from the engine
    DIVISION_BY_ZERO = "division_by_zero"  # ZeroDivisionError
    UNDEFINED_VARIABLE = "undefined_variable"  # NameError
    TYPE_MISMATCH = "type_mismatch"  # TypeError
    BAD_VALUE = "bad_value"  # ValueError
    NUMBER_TOO_BIG = "number_too_big"  # OverflowError
    OUTPUT_LIMIT = "output_limit"  # OutputLimitError: wrote too many values
    MEMORY_LIMIT = "memory_limit"  # MemoryError
    TIMEOUT = "timeout"  # wall-clock limit in the sandbox
    INVALID_PROGRAM = "invalid_program"  # e.g. a block not allowed in this level


class Concept(StrEnum):
    SEQUENCE = "sequence"
    LOOP = "loop"
    CONDITIONAL = "conditional"
    OPERATOR = "operator"
    VARIABLE = "variable"


# Concepts each block type exercises. Must cover every type in apps/engine/blocks.py (tested).
BLOCK_CONCEPTS: dict[str, frozenset[Concept]] = {
    "set": frozenset({Concept.VARIABLE, Concept.SEQUENCE}),
    "write": frozenset({Concept.SEQUENCE}),
    "if": frozenset({Concept.CONDITIONAL}),
    "while": frozenset({Concept.LOOP}),
    "repeat": frozenset({Concept.LOOP}),
    "number": frozenset({Concept.SEQUENCE}),
    "text": frozenset({Concept.SEQUENCE}),
    "variable": frozenset({Concept.VARIABLE}),
    "math": frozenset({Concept.OPERATOR}),
    "compare": frozenset({Concept.OPERATOR, Concept.CONDITIONAL}),
    "logic": frozenset({Concept.OPERATOR, Concept.CONDITIONAL}),
    "not": frozenset({Concept.OPERATOR, Concept.CONDITIONAL}),
    "read": frozenset({Concept.SEQUENCE}),
    "has_input": frozenset({Concept.CONDITIONAL}),
}

# Engine error names (result["error"]["type"]) -> ErrorType.
ENGINE_ERRORS: dict[str, ErrorType] = {
    "EmptyProgram": ErrorType.EMPTY_PROGRAM,
    "StepLimitExceeded": ErrorType.INFINITE_LOOP,
    "EmptyInputError": ErrorType.EMPTY_TAPE,
    "ZeroDivisionError": ErrorType.DIVISION_BY_ZERO,
    "NameError": ErrorType.UNDEFINED_VARIABLE,
    "TypeError": ErrorType.TYPE_MISMATCH,
    "ValueError": ErrorType.BAD_VALUE,
    "OverflowError": ErrorType.NUMBER_TOO_BIG,
    "OutputLimitError": ErrorType.OUTPUT_LIMIT,
    "MemoryError": ErrorType.MEMORY_LIMIT,
    "TimeoutError": ErrorType.TIMEOUT,
    "InvalidProgram": ErrorType.INVALID_PROGRAM,
}


def error_type_for(result: dict, layout: dict | None = None) -> ErrorType | None:
    """Classify an engine result (see `apps.engine.interpreter.run`). None means it passed.

    Deterministic, no AI. `layout` is the saved workspace ({start, loose}): an empty program
    with loose stacks lying around counts as UNCONNECTED_BLOCKS.
    """
    status = result.get("status")
    error = result.get("error") or {}
    if status == "passed":
        return None
    if status == "failed":
        return ErrorType.WRONG_OUTPUT
    if status == "empty_program":
        return ErrorType.UNCONNECTED_BLOCKS if layout and layout.get("loose") else ErrorType.EMPTY_PROGRAM
    if status == "invalid_program":
        # validate_program reports an unfilled slot as "... slot of block ... is empty".
        texts = [str(error.get("message", ""))] + [str(d) for d in error.get("details", [])]
        if any("slot" in t and "is empty" in t for t in texts):
            return ErrorType.UNCONNECTED_BLOCKS
        return ErrorType.INVALID_PROGRAM
    if status == "step_limit":
        return ErrorType.INFINITE_LOOP
    if status == "timeout":
        return ErrorType.TIMEOUT
    return ENGINE_ERRORS.get(str(error.get("type", "")), ErrorType.RUNTIME_ERROR)


@dataclass(frozen=True)
class Diagnosis:
    """One run, classified. Built deterministically from the engine result, never by AI."""

    error_type: ErrorType | None  # None: the run passed
    failing_block_id: str | None = None  # result["failing_block"]
    step: int = 0  # steps executed when the run stopped (result["steps"])
    concepts: tuple[Concept, ...] = ()  # concepts involved, e.g. BLOCK_CONCEPTS of the failing block
    details: dict = field(default_factory=dict)  # free-form, JSON-serialisable, no personal data

    def to_dict(self) -> dict:
        data = asdict(self)
        data["error_type"] = self.error_type.value if self.error_type else None
        data["concepts"] = [c.value for c in self.concepts]
        return data

    @classmethod
    def from_dict(cls, data: dict) -> Diagnosis:
        return cls(
            error_type=ErrorType(data["error_type"]) if data.get("error_type") else None,
            failing_block_id=data.get("failing_block_id"),
            step=int(data.get("step") or 0),
            concepts=tuple(Concept(c) for c in data.get("concepts", ())),
            details=dict(data.get("details") or {}),
        )
