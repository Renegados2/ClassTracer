"""Value ranges for practice inputs, read off the teacher's own input tapes.

Levels don't store explicit ranges, so the teacher's tapes *are* the ranges: a tape of
whole numbers gives min..max, a text tape gives a length range and the characters the
teacher used, and anything else (booleans, decimals, mixed tapes) is drawn from the exact
values the teacher wrote. Each tape keeps its length, because programs may rely on it
(e.g. `repeat 5`). Pure Python.
"""

from __future__ import annotations

import random
from dataclasses import dataclass

INT = "int"
TEXT = "text"
CHOICE = "choice"


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


@dataclass(frozen=True)
class TapeRange:
    kind: str
    length: int
    min: int = 0  # INT: smallest value; TEXT: shortest text
    max: int = 0  # INT: largest value; TEXT: longest text
    choices: tuple = ()  # TEXT: characters; CHOICE: values

    def generate(self, rng: random.Random) -> list:
        if self.kind == INT:
            return [rng.randint(self.min, self.max) for _ in range(self.length)]
        if self.kind == TEXT:
            return ["".join(rng.choice(self.choices) for _ in range(rng.randint(self.min, self.max))) for _ in range(self.length)]
        return [rng.choice(self.choices) for _ in range(self.length)]

    def contains(self, value) -> bool:
        if self.kind == INT:
            return _is_int(value) and self.min <= value <= self.max
        if self.kind == TEXT:
            return isinstance(value, str) and self.min <= len(value) <= self.max and set(value) <= set(self.choices)
        return any(type(value) is type(c) and value == c for c in self.choices)

    def to_dict(self) -> dict:
        return {"kind": self.kind, "length": self.length, "min": self.min, "max": self.max, "choices": list(self.choices)}


def infer_range(tape: list) -> TapeRange:
    if tape and all(_is_int(v) for v in tape):
        return TapeRange(INT, len(tape), min(tape), max(tape))
    if tape and all(isinstance(v, str) for v in tape):
        chars = tuple(sorted(set("".join(tape))))
        if chars:
            return TapeRange(TEXT, len(tape), min(map(len, tape)), max(map(len, tape)), chars)
    # Keep the first occurrence of each value, telling 1, 1.0 and True apart.
    distinct: list = []
    for v in tape:
        if not any(type(v) is type(d) and v == d for d in distinct):
            distinct.append(v)
    return TapeRange(CHOICE, len(tape), choices=tuple(distinct))


def infer_ranges(inputs: list[list]) -> list[TapeRange]:
    """One range per input tape (index 0 = CT_INPUT_1)."""
    return [infer_range(tape) for tape in inputs]
