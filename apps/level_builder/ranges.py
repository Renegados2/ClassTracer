"""Input ranges: how the builder generates values for each CT_INPUT_X tape.

A range says what kind of values a tape holds, so example inputs can be drawn
from it. For whole numbers, `min`/`max` bound the values. For text, they bound
the number of characters (lowercase letters). `length` is how many values the
tape holds.
"""

from __future__ import annotations

import random
import string
from dataclasses import asdict, dataclass

from apps.engine import blocks as B

INT = "int"
TEXT = "text"
TYPES = {INT: "whole numbers", TEXT: "text"}

MAX_ABS_VALUE = 10**6
MAX_LENGTH = 50  # values per generated tape: enough for examples, small enough to read


@dataclass(frozen=True)
class InputRange:
    type: str = INT
    min: int = 0
    max: int = 9
    length: int = 5

    def problems(self) -> list[str]:
        """Human-readable problems, empty when the range is usable."""
        if self.type not in TYPES:
            return [f"type must be one of: {', '.join(TYPES)}"]
        errors = []
        if self.min > self.max:
            errors.append("min must not be greater than max")
        if not 0 <= self.length <= MAX_LENGTH:
            errors.append(f"length must be between 0 and {MAX_LENGTH}")
        if self.type == INT and (abs(self.min) > MAX_ABS_VALUE or abs(self.max) > MAX_ABS_VALUE):
            errors.append(f"numbers must be between -{MAX_ABS_VALUE:,} and {MAX_ABS_VALUE:,}")
        if self.type == TEXT and not (1 <= self.min and self.max <= B.MAX_TEXT_LENGTH):
            errors.append(f"text length (min/max) must be between 1 and {B.MAX_TEXT_LENGTH}")
        return errors

    def generate(self, rng: random.Random) -> list:
        if self.type == INT:
            return [rng.randint(self.min, self.max) for _ in range(self.length)]
        return [
            "".join(rng.choice(string.ascii_lowercase) for _ in range(rng.randint(self.min, self.max)))
            for _ in range(self.length)
        ]

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data) -> "InputRange":
        """Strict parse (e.g. of an AI suggestion). Raises ValueError."""
        if not isinstance(data, dict):
            raise ValueError("a range must be an object")
        try:
            values = {key: data[key] for key in ("type", "min", "max", "length")}
        except KeyError as exc:
            raise ValueError(f"missing {exc.args[0]}") from None
        for key in ("min", "max", "length"):
            if type(values[key]) is not int:  # bool is not a number here
                raise ValueError(f"{key} must be a whole number")
        found = cls(**values)
        problems = found.problems()
        if problems:
            raise ValueError("; ".join(problems))
        return found


def generate_inputs(ranges: list[InputRange], rng: random.Random) -> list[list]:
    """One input set: index 0 is CT_INPUT_1."""
    return [r.generate(rng) for r in ranges]
