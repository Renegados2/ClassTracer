"""Shapes the AI service (`apps/tutor/ai_service.py`) takes and returns. Pure Python.

Nothing here may carry personal data: students appear only by their pseudonym (a UUID).
"""

from __future__ import annotations

from typing import TypedDict


class ConceptSummary(TypedDict):
    attempts: int
    successes: int
    errors: dict[str, int]  # ErrorType value -> count


class LevelSummary(TypedDict):
    attempts: int
    time_spent_ms: int
    hints_used: int


class ProfileSummary(TypedDict):
    """What the AI may know about a student. Built from StudentProfile, never from User."""

    pseudonym: str
    concepts: dict[str, ConceptSummary]  # Concept value -> stats
    level: LevelSummary | None  # the level being played, if any


class HintReply(TypedDict):
    text: str


class TeacherSummary(TypedDict):
    summary: str
    stuck_concept: str | None  # Concept value
    suggestion: str


class LevelProposal(TypedDict):
    statement: str
    solution_py: str  # must still pass apps/levels/schema.py before it becomes a level
    inputs: list[list]


class ReviewStats(TypedDict, total=False):
    levels_solved: int
    levels_total: int
    attempts: int
    time_spent_ms: int


class ReviewReply(TypedDict):
    text: str
