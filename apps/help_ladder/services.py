"""The hint ladder: DUM-E's message → "ask for a hint" after N same-kind failures → teacher.

Rules:
- Failures are counted per level and ErrorType, in the student's session, from the Attempts
  the engine recorded (never from what the browser claims). A passing run resets the level.
- After HINT_LADDER_HINT_AFTER failures of the same ErrorType, a hint can be asked for once.
  Priority: the teacher's LevelHint → ai_service.get_hint (only with AI_ENABLED) → none.
- With no hint to give, or once a hint was given and the student fails again, the screen
  points to the existing HelpRequest flow (click the teacher). Nothing here creates one.
- Hints never touch Attempts, LevelProgress or grading: they only bump LevelStats.hints_used.
"""

from __future__ import annotations

from django.conf import settings
from django.db.models import F

from apps.analytics.models import Attempt
from apps.levels.schema import LevelSchemaError
from apps.tutor import ai_service
from contracts.diagnosis import BLOCK_CONCEPTS, Diagnosis, ErrorType, error_type_for
from contracts.models import LevelStats, StudentProfile

from . import messages
from .models import LevelHint

SESSION_KEY = "help_ladder"
TEACHER, AI = "teacher", "ai"


def hint_after() -> int:
    return settings.HELP_LADDER_HINT_AFTER


# --- per-level state in the session ------------------------------------------------------


def _fresh(last: int = 0) -> dict:
    # error: ErrorType of the latest failure; hint: a hint was given; after_hint: failed since.
    return {"last": last, "counts": {}, "error": None, "hint": False, "after_hint": False}


def get_entry(session, level_id: int) -> dict:
    entry = (session.get(SESSION_KEY) or {}).get(str(level_id))
    return {**_fresh(), **entry} if isinstance(entry, dict) else _fresh()


def _save(session, level_id: int, entry: dict) -> None:
    store = dict(session.get(SESSION_KEY) or {})
    store[str(level_id)] = entry
    session[SESSION_KEY] = store  # reassigning marks the session as modified


def latest_attempt(student, level) -> Attempt | None:
    return Attempt.objects.filter(student=student, level=level).order_by("-pk").first()


def error_type_of(attempt: Attempt) -> ErrorType | None:
    return error_type_for({"status": attempt.result, "error": attempt.error}, attempt.layout)


def observe(session, attempt: Attempt) -> dict:
    """Count one recorded run. Idempotent: an Attempt already seen is not counted again."""
    entry = get_entry(session, attempt.level_id)
    if attempt.pk <= entry["last"]:
        return entry
    error_type = error_type_of(attempt)
    if error_type is None:
        entry = _fresh(attempt.pk)
    else:
        entry["last"] = attempt.pk
        entry["counts"] = {**entry["counts"], error_type.value: entry["counts"].get(error_type.value, 0) + 1}
        entry["error"] = error_type.value
        if entry["hint"]:
            entry["after_hint"] = True
    _save(session, attempt.level_id, entry)
    return entry


# --- hints, in priority order ------------------------------------------------------------


def teacher_hint(level) -> str:
    hint = LevelHint.objects.filter(level=level).values_list("text", flat=True).first()
    return (hint or "").strip()


def hint_source(level) -> str | None:
    """Where a hint would come from right now, without asking for it."""
    if teacher_hint(level):
        return TEACHER
    if ai_service.is_enabled():
        return AI
    return None


def diagnose(attempt: Attempt) -> Diagnosis:
    error = attempt.error or {}
    block_id = error.get("block")
    btype = messages.block_type(attempt.program, block_id)
    return Diagnosis(
        error_type=error_type_of(attempt),
        failing_block_id=block_id,
        step=attempt.steps,
        concepts=tuple(sorted(BLOCK_CONCEPTS.get(btype, ()))),
    )


def get_hint(level, diagnosis: Diagnosis) -> dict | None:
    """{"text", "source"} from the first rung that has one, or None (go to the teacher)."""
    text = teacher_hint(level)
    if text:
        return {"text": text, "source": TEACHER}
    if ai_service.is_enabled():
        # No profile summary: the ladder sends nothing about the student, not even a pseudonym.
        reply = ai_service.get_hint(level.pk, diagnosis, None)
        if reply.get("text"):
            return {"text": reply["text"], "source": AI}
    return None


def state(level, entry: dict) -> dict:
    """What the game screen shows. JSON-friendly."""
    error = entry["error"]
    count = entry["counts"].get(error, 0) if error else 0
    reached = bool(error) and count >= hint_after()
    source = hint_source(level) if reached and not entry["hint"] else None
    return {
        "error_type": error,
        "count": count,
        "hint_after": hint_after(),
        "hint_available": source is not None,
        "hint_used": entry["hint"],
        "suggest_teacher": bool(error) and (entry["after_hint"] or (reached and not entry["hint"] and source is None)),
    }


def request_hint(session, student, level) -> tuple[dict | None, dict]:
    """Give the hint if the ladder allows it now. Returns (hint or None, new state)."""
    entry = get_entry(session, level.pk)
    attempt = latest_attempt(student, level)
    if not state(level, entry)["hint_available"] or attempt is None:
        return None, state(level, entry)
    hint = get_hint(level, diagnose(attempt))
    if hint is None:
        return None, state(level, entry)
    entry["hint"], entry["after_hint"] = True, False
    _save(session, level.pk, entry)
    _count_hint(student, level)
    return hint, state(level, entry)


def _count_hint(student, level) -> None:
    profile, _ = StudentProfile.objects.get_or_create(student=student)
    stats, _ = LevelStats.objects.get_or_create(profile=profile, level=level)
    LevelStats.objects.filter(pk=stats.pk).update(hints_used=F("hints_used") + 1)


def message_for(attempt: Attempt, level, lang: str | None = None) -> str | None:
    """DUM-E's sentence for a failed Attempt, or None if it passed."""
    error_type = error_type_of(attempt)
    if error_type is None:
        return None
    try:
        spec = level.spec()
    except LevelSchemaError:  # a broken level still gets a message, just without labels
        spec = None
    return messages.render(error_type, messages.language(lang), **messages.context_for(attempt, spec))
