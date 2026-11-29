"""Reinforcement levels: new random inputs, outputs computed by the teacher's solution. No AI.

The solution is teacher-authored, so it runs in-process (like the schema's solution check),
with the engine's normal step and output limits.
"""

from __future__ import annotations

import random
from dataclasses import dataclass

from apps.engine import interpreter
from apps.engine.interpreter import Limits, Status

from .ranges import TapeRange, infer_ranges

MAX_DRAWS = 25  # draws before giving up (the solution may fail on some inputs, e.g. a 0 divisor)


class PracticeUnavailable(Exception):
    """This level can't produce a practice round (no solution, or no new inputs possible)."""


@dataclass(frozen=True)
class PracticeSet:
    inputs: list[list]
    expected_outputs: list[list]
    seed: int


def solution_run(solution: list, inputs: list[list], n_outputs: int, limits: Limits | dict | None = None) -> dict | None:
    """Run the solution; the result if it ran without error, else None.

    Expected tapes are left empty, so a clean run reports "failed" (or "passed" when it
    writes nothing); either way `tapes.outputs[*].actual` is what it wrote.
    """
    result = interpreter.run(solution, inputs, [[] for _ in range(n_outputs)], limits=limits)
    if result["error"] is not None or result["status"] not in (Status.PASSED, Status.FAILED):
        return None
    return result


def solution_outputs(solution: list, inputs: list[list], n_outputs: int, limits=None) -> list[list] | None:
    result = solution_run(solution, inputs, n_outputs, limits)
    return None if result is None else [tape["actual"] for tape in result["tapes"]["outputs"]]


def make_practice(spec, seed: int, *, ranges: list[TapeRange] | None = None, limits=None) -> PracticeSet:
    """A new input set for `spec` (a LevelSpec), different from the level's own when possible.

    `ranges` defaults to the ones inferred from the level's inputs. Anything with a
    `generate(rng) -> list` method works, so explicit teacher ranges can be passed in later.
    Raises PracticeUnavailable.
    """
    if not spec.solution:
        raise PracticeUnavailable("this level has no reference solution")
    ranges = infer_ranges(spec.inputs) if ranges is None else ranges
    if not ranges:
        raise PracticeUnavailable("this level has no input tapes to vary")
    rng = random.Random(seed)
    n_outputs = len(spec.expected_outputs)
    for _ in range(MAX_DRAWS):
        inputs = [r.generate(rng) for r in ranges]
        if inputs == spec.inputs and [list(map(type, t)) for t in inputs] == [list(map(type, t)) for t in spec.inputs]:
            continue  # same as the level itself: not a new exercise
        outputs = solution_outputs(spec.solution, inputs, n_outputs, limits)
        if outputs is not None:
            return PracticeSet(inputs, outputs, seed)
    raise PracticeUnavailable("could not find new inputs the solution handles")
