"""Bridge to the AI level proposer, `apps.tutor.ai_service.propose_level`.

All AI calls go through `apps/tutor/ai_service.py` (it owns the provider, the
safety filter and the AI_ENABLED switch). The contract is `contracts.ai.LevelProposal`::

    propose_level(description: str) -> {"statement": str, "solution_py": str, "inputs": list[list]}

The contract takes a single string, so the teacher's input ranges and, on the
retry, the reason the last solution was rejected are written into that string.

Only `statement`, `solution_py` and `inputs` are read. The AI's `inputs` only
suggest ranges when the teacher gave none. Outputs never come from the AI: they
always come from running the solution in the engine. Nothing personal is sent,
only the teacher's task description and the ranges.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from apps.engine import blocks as B
from apps.engine.pycode import MAX_SOURCE_CHARS

from .ranges import INT, MAX_LENGTH, TEXT, InputRange

logger = logging.getLogger(__name__)

MAX_NAME_LENGTH = 60
MAX_DESCRIPTION_LENGTH = 2000


class AIUnavailable(Exception):
    """No AI proposer on this server (not installed, or AI_ENABLED=False)."""


class AIFailed(Exception):
    """The AI call itself failed (provider error, timeout...)."""


class InvalidProposal(Exception):
    """The reply came back but can't be used (e.g. no solution). Worth one retry."""


@dataclass(frozen=True)
class Proposal:
    name: str
    description: str
    solution_py: str
    input_ranges: list[InputRange] | None = None  # inferred from the AI's example inputs


def _ai_service():
    try:
        from apps.tutor import ai_service
    except ImportError as exc:
        raise AIUnavailable("AI level drafts aren't available on this server.") from exc
    is_enabled = getattr(ai_service, "is_enabled", None)
    if not hasattr(ai_service, "propose_level") or (is_enabled is not None and not is_enabled()):
        raise AIUnavailable("AI level drafts are switched off on this server.")
    return ai_service


def default_proposer(prompt: str):
    return _ai_service().propose_level(prompt)


def describe_ranges(ranges: list[InputRange]) -> str:
    lines = []
    for n, r in enumerate(ranges, start=1):
        if r.type == INT:
            lines.append(f"CT_INPUT_{n}: {r.length} whole numbers from {r.min} to {r.max}")
        else:
            lines.append(f"CT_INPUT_{n}: {r.length} texts of {r.min} to {r.max} lowercase letters")
    return "\n".join(lines) or "No input tapes."


def build_prompt(description: str, ranges: list[InputRange], feedback: str | None = None) -> str:
    text = f"{description.strip()}\n\nInput tapes:\n{describe_ranges(ranges)}" if ranges else description.strip()
    if feedback:
        text += f"\n\n{feedback}"
    return text


def request_proposal(description: str, input_ranges: list[InputRange], feedback: str | None = None, proposer=None) -> Proposal:
    prompt = build_prompt(description, input_ranges, feedback)
    try:
        reply = (proposer or default_proposer)(prompt)
    except AIUnavailable:
        raise
    except Exception as exc:  # whatever the provider raised, the teacher gets one plain message
        logger.exception("propose_level failed")
        raise AIFailed("The AI couldn't draft a level right now. Try again, or write the solution yourself.") from exc
    return parse_reply(reply, fallback_description=description)


def _name_from(statement: str) -> str:
    first = statement.strip().splitlines()[0] if statement.strip() else ""
    first = first.rstrip(".")
    if not first:
        return "New level"
    return first if len(first) <= MAX_NAME_LENGTH else first[: MAX_NAME_LENGTH - 1].rstrip() + "…"


def infer_ranges(inputs) -> list[InputRange] | None:
    """Ranges that cover the AI's example input tapes, or None if they don't fit one."""
    if not isinstance(inputs, list) or not inputs or len(inputs) > B.MAX_TAPES:
        return None
    ranges = []
    for tape in inputs:
        if not isinstance(tape, list) or not tape or len(tape) > MAX_LENGTH:
            return None
        if all(type(v) is int for v in tape):
            found = InputRange(INT, min(tape), max(tape), len(tape))
        elif all(isinstance(v, str) for v in tape):
            sizes = [len(v) for v in tape]
            found = InputRange(TEXT, max(1, min(sizes)), max(sizes), len(tape))
        else:
            return None
        if found.problems():
            return None
        ranges.append(found)
    return ranges


def parse_reply(reply, *, fallback_description: str = "") -> Proposal:
    if not isinstance(reply, dict):
        raise InvalidProposal("the reply is not a LevelProposal")
    solution = reply.get("solution_py")
    if not isinstance(solution, str) or not solution.strip():
        raise InvalidProposal("the reply has no solution_py (Python code)")
    if len(solution) > MAX_SOURCE_CHARS:
        raise InvalidProposal(f"solution_py is longer than {MAX_SOURCE_CHARS} characters")

    statement = reply.get("statement")
    statement = statement.strip() if isinstance(statement, str) and statement.strip() else fallback_description.strip()
    statement = statement[:MAX_DESCRIPTION_LENGTH]
    return Proposal(
        name=_name_from(statement),
        description=statement,
        solution_py=solution,
        input_ranges=infer_ranges(reply.get("inputs")),
    )


__all__ = [
    "AIFailed",
    "AIUnavailable",
    "InvalidProposal",
    "Proposal",
    "build_prompt",
    "default_proposer",
    "infer_ranges",
    "parse_reply",
    "request_proposal",
]
