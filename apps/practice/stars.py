"""Stars for a run, computed by code (never by AI). Pure Python.

1. complete: the run passed.
2. blocks: passed with no more blocks than the reference solution.
3. steps: passed in no more steps than the reference solution on the same inputs.

Without a reference solution only the first star can be earned.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from .generator import solution_run

MAX_STARS = 3


def count_blocks(nodes) -> int:
    """Every block in a program: statements, the values in their slots, nested bodies."""
    if isinstance(nodes, dict):
        nodes = [nodes]
    total = 0
    for node in nodes or []:
        if not isinstance(node, dict):
            continue
        total += 1
        total += sum(count_blocks(v) for v in (node.get("args") or {}).values() if isinstance(v, dict))
        total += count_blocks(node.get("body")) + count_blocks(node.get("else"))
    return total


@dataclass(frozen=True)
class Reference:
    blocks: int
    steps: int


def reference_for(solution: list | None, inputs: list[list], n_outputs: int, limits=None) -> Reference | None:
    """The solution's block count and its step count on `inputs` (None without a usable solution)."""
    if not solution:
        return None
    result = solution_run(solution, inputs, n_outputs, limits)
    return None if result is None else Reference(count_blocks(solution), result["steps"])


@dataclass(frozen=True)
class Stars:
    complete: bool
    blocks_star: bool
    steps_star: bool
    blocks: int
    steps: int
    solution_blocks: int | None = None
    solution_steps: int | None = None

    @property
    def count(self) -> int:
        return sum((self.complete, self.blocks_star, self.steps_star))

    def to_dict(self) -> dict:
        return {**asdict(self), "count": self.count, "max": MAX_STARS}


def compute_stars(program: list, result: dict, reference: Reference | None) -> Stars:
    complete = result.get("status") == "passed"
    blocks, steps = count_blocks(program), int(result.get("steps") or 0)
    if reference is None:
        return Stars(complete, False, False, blocks, steps)
    return Stars(
        complete,
        complete and blocks <= reference.blocks,
        complete and steps <= reference.steps,
        blocks,
        steps,
        reference.blocks,
        reference.steps,
    )
