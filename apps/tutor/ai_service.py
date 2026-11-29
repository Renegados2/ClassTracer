"""The only door to the AI provider. STUB: no provider is wired in yet.

Rules (see CLAUDE.md):
- AI never grades. Correctness comes from the engine; a Diagnosis is built deterministically.
- Every AI reply goes through `safety_filter` before anyone sees it.
- With AI_ENABLED=False (the default), every function returns its deterministic fallback.
- No personal data leaves the server: send the StudentProfile pseudonym, never names,
  usernames, emails or the user id.

Each public function returns the shape in `contracts.ai`. Today they all return the fallback.
When a provider is added, it goes in `_ask_model` (using AI_MODEL_FAST/SMART, AI_TIMEOUT,
AI_RATE_LIMIT) and any failure must fall back to the same safe values.
"""

from __future__ import annotations

import re

from django.conf import settings

from contracts.ai import HintReply, LevelProposal, ProfileSummary, ReviewReply, ReviewStats, TeacherSummary
from contracts.diagnosis import Diagnosis, ErrorType

MAX_REPLY_CHARS = 600

# Hints that point at the problem without giving the solution or any code.
FALLBACK_HINTS: dict[ErrorType | None, str] = {
    None: "It works! Can you make it shorter?",
    ErrorType.EMPTY_PROGRAM: "Drag a block from the palette and snap it under ▶ start.",
    ErrorType.UNCONNECTED_BLOCKS: "Some blocks aren't connected. Only blocks snapped under ▶ start run, and every slot needs a value.",
    ErrorType.INFINITE_LOOP: "Your loop never stops. What changes each time around, so the condition becomes false?",
    ErrorType.EMPTY_TAPE: "You read more values than the input has. Check whether the input still has values before reading.",
    ErrorType.WRONG_OUTPUT: "Compare your output with the expected tape. Where is the first difference?",
    ErrorType.RUNTIME_ERROR: "Look at the highlighted block. What values does it get when the run stops?",
    ErrorType.DIVISION_BY_ZERO: "Something is divided by zero. Which value can be 0 there?",
    ErrorType.UNDEFINED_VARIABLE: "A variable is used before it gets a value. Where should it be set first?",
    ErrorType.TYPE_MISMATCH: "Those values don't mix. Are you combining a number with text?",
    ErrorType.BAD_VALUE: "That value doesn't fit there. Check what the block expects.",
    ErrorType.NUMBER_TOO_BIG: "A number grew too big. Does something keep multiplying?",
    ErrorType.OUTPUT_LIMIT: "Your program writes too many values. Is a loop writing forever?",
    ErrorType.MEMORY_LIMIT: "Your program used too much memory. Does a value keep growing?",
    ErrorType.TIMEOUT: "Your program took too long. Is a loop running forever?",
    ErrorType.INVALID_PROGRAM: "One of the blocks can't be used here. Read DUM-E's message and check the highlighted block.",
}
GENERIC_HINT = "Run your program step by step and watch the tapes."

# Anything that looks like code or a link is not allowed in replies to students.
_CODE = re.compile(
    r"```|`[^`]+`|\b(def|for|while|if|elif|else|import|return|print|lambda)\b.*[:(]|"
    r"\bCT_(INPUT|OUTPUT)_\d+\s*[\[.=]|[A-Za-z_]\w*\s*(=|\+=|-=)\s*\S|https?://",
)
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def is_enabled() -> bool:
    return bool(getattr(settings, "AI_ENABLED", False))


def safety_filter(text: object, *, fallback: str, allow_code: bool = False) -> str:
    """Return `text` if it is safe to show, else `fallback`.

    Rejects non-strings, empty or over-long replies, and (unless allow_code) anything that
    looks like code or a link. Control characters are removed.
    """
    if not isinstance(text, str):
        return fallback
    cleaned = _CONTROL.sub("", text).strip()
    if not cleaned or len(cleaned) > MAX_REPLY_CHARS:
        return fallback
    if not allow_code and _CODE.search(cleaned):
        return fallback
    return cleaned


def _ask_model(task: str, payload: dict) -> dict | None:
    """Call the provider. STUB: always None (no provider), which means "use the fallback"."""
    return None


# --- public API ------------------------------------------------------------------------


def get_hint(level_id: int, diagnosis: Diagnosis, profile_summary: ProfileSummary | None) -> HintReply:
    """A short hint for the student. Never a solution, never code."""
    fallback = FALLBACK_HINTS.get(diagnosis.error_type, GENERIC_HINT)
    reply = _ask_model("hint", {"level_id": level_id, "diagnosis": diagnosis.to_dict(), "profile": profile_summary}) if is_enabled() else None
    return {"text": safety_filter((reply or {}).get("text"), fallback=fallback)}


def summarize_for_teacher(student_id: int, level_id: int) -> TeacherSummary:
    """Where a student is stuck on a level, for their teacher.

    `student_id` stays on the server: an implementation looks up the StudentProfile and sends
    only its pseudonym and stats.
    """
    fallback: TeacherSummary = {"summary": "No AI summary available. See the student's attempts.", "stuck_concept": None, "suggestion": ""}
    reply = _ask_model("teacher_summary", {"level_id": level_id}) if is_enabled() else None
    if not reply:
        return fallback
    return {
        "summary": safety_filter(reply.get("summary"), fallback=fallback["summary"]),
        "stuck_concept": reply.get("stuck_concept") if isinstance(reply.get("stuck_concept"), str) else None,
        "suggestion": safety_filter(reply.get("suggestion"), fallback=""),
    }


def propose_level(description: str) -> LevelProposal:
    """A draft level for a teacher. The fallback is an empty draft with their own statement.

    Any proposal must still pass apps/levels/schema.py (including running the solution).
    """
    statement = description.strip()[:MAX_REPLY_CHARS] if isinstance(description, str) else ""
    fallback: LevelProposal = {"statement": statement, "solution_py": "", "inputs": []}
    reply = _ask_model("propose_level", {"description": statement}) if is_enabled() else None
    if not reply:
        return fallback
    inputs = reply.get("inputs")
    return {
        "statement": safety_filter(reply.get("statement"), fallback=statement),
        "solution_py": safety_filter(reply.get("solution_py"), fallback="", allow_code=True),
        "inputs": inputs if isinstance(inputs, list) and all(isinstance(t, list) for t in inputs) else [],
    }


def phrase_review(stats: ReviewStats) -> ReviewReply:
    """A short, encouraging review of a session. Fallback: built from the numbers."""
    fallback = _review_text(stats)
    reply = _ask_model("review", {"stats": dict(stats)}) if is_enabled() else None
    return {"text": safety_filter((reply or {}).get("text"), fallback=fallback)}


def _review_text(stats: ReviewStats) -> str:
    def number(key: str) -> int:
        value = stats.get(key) if isinstance(stats, dict) else None
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0

    solved, total, attempts = number("levels_solved"), number("levels_total"), number("attempts")
    minutes = round(number("time_spent_ms") / 60000)
    if not total and not attempts:
        return "No levels played yet. Ready when you are!"
    parts = [f"You solved {solved} of {total} levels" if total else f"You solved {solved} levels"]
    if attempts:
        parts.append(f"in {attempts} {'try' if attempts == 1 else 'tries'}")
    if minutes:
        parts.append(f"over about {minutes} {'minute' if minutes == 1 else 'minutes'}")
    return " ".join(parts) + ". Keep going!"
