"""Level builder rules: AI proposal -> checked draft -> teacher-approved Level.

The pipeline:
  1. `propose`: ask the AI for a solution in Python; it must convert to blocks with
     the existing converter (`apps.engine.pycode.from_python`). One retry with the
     conversion error as feedback, then the proposal is discarded.
  2. `evaluate`: run the solution in the engine on 2-3 generated input sets. The
     outputs shown to the teacher (and stored in the level) come only from here.
  3. Enabled blocks are derived from the converted solution; the teacher may add distractors.
  4. `preview_mode`: build the chosen mode's exercise from the solution (`modes.py`,
     deterministic, checked by the mode's own validate()).
  5. `create_level`: only on the teacher's explicit approval. Re-checks everything.
"""

from __future__ import annotations

import ast
import random
from dataclasses import dataclass, field
from types import SimpleNamespace

from django.db import transaction
from django.db.models import Max

from apps.engine import blocks as B
from apps.engine.interpreter import Status
from apps.engine.pycode import TAPE_RE, PythonConversionError, from_python
from apps.engine.services import run_level
from apps.levels.models import Level
from apps.levels.schema import LevelSchemaError, validate_level

from . import ai
from . import modes as builder_modes
from .ranges import InputRange, generate_inputs

EXAMPLE_COUNT = 3
MAX_ATTEMPTS = 2  # the first try plus one retry


# --- solution -> blocks --------------------------------------------------------


def count_output_tapes(source: str) -> int:
    """Highest CT_OUTPUT_N the code mentions (at least 1, at most MAX_TAPES)."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return 1  # from_python reports the real problem
    numbers = [
        int(match.group(2))
        for node in ast.walk(tree)
        if isinstance(node, ast.Name) and (match := TAPE_RE.fullmatch(node.id)) and match.group(1) == "OUTPUT"
    ]
    return min(max(numbers, default=1), B.MAX_TAPES)


def convert_solution(source: str, n_inputs: int) -> tuple[list, int]:
    """(program, n_outputs). Raises PythonConversionError if it has no block equivalent."""
    n_outputs = count_output_tapes(source)
    program, _ = from_python(source, n_inputs=n_inputs, n_outputs=n_outputs)
    if not program:
        raise PythonConversionError("the solution has no statements")
    if "write" not in block_types(program):
        raise PythonConversionError("the solution never writes to an output tape (CT_OUTPUT_1.append(...))")
    return program, n_outputs


def _walk(nodes, found: set[str]) -> None:
    for node in nodes or []:
        if not isinstance(node, dict):
            continue
        found.add(node["type"])
        for child in node.get("args", {}).values():
            _walk([child], found)
        for body in B.BLOCKS[node["type"]].bodies:
            _walk(node.get(body), found)


def block_types(program: list) -> list[str]:
    """Block types used by a program, in catalog order."""
    found: set[str] = set()
    _walk(program, found)
    return [btype for btype in B.BLOCKS if btype in found]


def derive_blocks(source: str, n_inputs: int) -> list[str]:
    """Blocks the solution needs: these are enabled in the level."""
    program, _ = convert_solution(source, n_inputs)
    return block_types(program)


# --- AI proposal ---------------------------------------------------------------


@dataclass
class ProposalResult:
    proposal: ai.Proposal | None
    ranges: list[InputRange]
    attempts: int
    rejected: list[str] = field(default_factory=list)  # why each discarded solution failed

    @property
    def ok(self) -> bool:
        return self.proposal is not None


def _feedback(reason: str) -> str:
    return (
        f"The previous solution_py was rejected: {reason}. "
        "Use only: variables (x = ...), CT_INPUT_n.pop(0), len(CT_INPUT_n) > 0, "
        "CT_OUTPUT_n.append(...), if/else, while, for _ in range(n), + - * // %, "
        "comparisons, and/or/not, numbers and strings. No functions, lists, print, break or imports. "
        "len() works only as len(CT_INPUT_n) > 0. A text can only be read, compared, joined with + and written: "
        "no text[i], slices, len(text) or text methods. If the task can't be done within these rules, "
        "solve the closest task that can."
    )


def propose(description: str, ranges: list[InputRange], *, proposer=None, mode: str = "default") -> ProposalResult:
    """Ask the AI for a level. Raises ai.AIUnavailable / ai.AIFailed when the call can't be made.

    `mode` only adds a hint to the prompt (e.g. "use a while loop"): the AI still returns a
    plain correct solution, and the mode's exercise is built from it by `preview_mode`.
    """
    hint = builder_modes.prompt_hint(mode)
    if hint:
        description = f"{description.strip()}\n\n{hint}"
    feedback = None
    rejected: list[str] = []
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            proposal = ai.request_proposal(description, ranges, feedback=feedback, proposer=proposer)
            use_ranges = list(ranges) or list(proposal.input_ranges or [])
            convert_solution(proposal.solution_py, len(use_ranges))
        except (ai.InvalidProposal, PythonConversionError) as exc:
            rejected.append(str(exc))
            feedback = _feedback(str(exc))
            continue
        return ProposalResult(proposal, use_ranges, attempt, rejected)
    return ProposalResult(None, list(ranges), MAX_ATTEMPTS, rejected)


# --- running in the engine -----------------------------------------------------


@dataclass
class Example:
    inputs: list[list]
    outputs: list[list]
    error: dict | None = None


def run_for_outputs(program: list, inputs: list[list], n_outputs: int) -> tuple[list[list], dict | None]:
    """Run the solution and return what it writes. Never trusts any stated output."""
    spec = SimpleNamespace(inputs=inputs, expected_outputs=[[] for _ in range(n_outputs)], allowed=None)
    result = run_level(spec, program)
    outputs = [tape.get("actual", []) for tape in result.get("tapes", {}).get("outputs", [])]
    if result["status"] in (Status.PASSED, Status.FAILED):
        return outputs, None
    error = result.get("error") or {"type": "Timeout", "message": "the solution took too long"}
    return outputs, {"type": error.get("type", "Error"), "message": error.get("message", "")}


def make_examples(program: list, ranges: list[InputRange], n_outputs: int, seed: int, count: int = EXAMPLE_COUNT) -> list[Example]:
    rng = random.Random(seed)
    examples: list[Example] = []
    seen = set()
    for _ in range(count * 4):  # a few extra draws in case some repeat
        if len(examples) == count:
            break
        inputs = generate_inputs(ranges, rng)
        key = repr(inputs)
        if key in seen:
            continue
        seen.add(key)
        outputs, error = run_for_outputs(program, inputs, n_outputs)
        examples.append(Example(inputs, outputs, error))
    return examples


@dataclass
class Draft:
    """Everything the review page shows, recomputed on every request."""

    program: list | None = None
    n_outputs: int = 0
    derived_blocks: list[str] = field(default_factory=list)
    examples: list[Example] = field(default_factory=list)
    conversion_error: str | None = None

    @property
    def run_errors(self) -> list[Example]:
        return [example for example in self.examples if example.error]

    @property
    def ok(self) -> bool:
        return self.program is not None and bool(self.examples) and not self.run_errors


def evaluate(solution_py: str, ranges: list[InputRange], seed: int) -> Draft:
    try:
        program, n_outputs = convert_solution(solution_py, len(ranges))
    except PythonConversionError as exc:
        return Draft(conversion_error=str(exc))
    return Draft(
        program=program,
        n_outputs=n_outputs,
        derived_blocks=block_types(program),
        examples=make_examples(program, ranges, n_outputs, seed),
    )


# --- approval ------------------------------------------------------------------


def level_data(name: str, description: str, draft: Draft, distractors: list[str]) -> dict:
    """Level JSON: the first example's tapes, derived blocks + distractors, the solution."""
    first = draft.examples[0]
    chosen = set(draft.derived_blocks) | {d for d in distractors if d in B.BLOCKS}
    return {
        "name": name,
        "description": description,
        "inputs": {f"CT_INPUT_{i + 1}": tape for i, tape in enumerate(first.inputs)},
        "expected_outputs": {f"CT_OUTPUT_{i + 1}": tape for i, tape in enumerate(first.outputs)},
        "blocks": [{"type": t, "label": B.BLOCKS[t].label} for t in B.BLOCKS if t in chosen],
        "solution": draft.program,
    }


def preview_mode(mode: str, name: str, description: str, draft: Draft, distractors: list[str]) -> builder_modes.ModePreview:
    """The chosen mode's exercise for this draft (or why it can't be made). Needs draft.ok."""
    if not draft.ok:
        return builder_modes.ModePreview(mode=mode, error="Fix the solution first: the mode is built from it.")
    blocks = list(distractors) + builder_modes.extra_blocks(mode, draft.program)
    try:
        spec = validate_level(level_data(name or "Draft", description, draft, blocks), check_solution=False)
    except LevelSchemaError as exc:
        return builder_modes.ModePreview(mode=mode, error="; ".join(str(issue) for issue in exc.issues))
    return builder_modes.build(mode, draft, spec)


def create_level(activity, name: str, description: str, draft: Draft, distractors: list[str], mode: str = "default") -> Level:
    """Create the level. Only call on the teacher's explicit approval. Raises LevelSchemaError / ValueError."""
    if not draft.ok:
        raise ValueError("the draft has problems; fix them before approving")
    blocks = list(distractors) + builder_modes.extra_blocks(mode, draft.program)
    spec = validate_level(level_data(name, description, draft, blocks), check_solution=True)
    preview = builder_modes.build(mode, draft, spec)
    if not preview.ok:
        raise ValueError(preview.error)
    with transaction.atomic():
        last = activity.levels.filter(is_test=False).aggregate(m=Max("order"))["m"] or 0
        level = Level(activity=activity, order=last + 1)
        level.apply_spec(spec)
        level.mode, level.mode_config = preview.mode, preview.config
        level.full_clean()
        level.save()
    return level


__all__ = [
    "Draft",
    "Example",
    "LevelSchemaError",
    "ProposalResult",
    "block_types",
    "convert_solution",
    "count_output_tapes",
    "create_level",
    "derive_blocks",
    "evaluate",
    "level_data",
    "make_examples",
    "preview_mode",
    "propose",
    "run_for_outputs",
]
