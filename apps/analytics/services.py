"""Recording attempts, aggregating them, and deciding which levels are unlocked."""

from __future__ import annotations

from collections import Counter

from django.db import transaction

from apps.engine.interpreter import Status

from .models import Attempt, LevelProgress

MAX_TIME_PER_TRY_MS = 6 * 60 * 60 * 1000  # ignore absurd client clocks


def play_sequence(activity) -> list:
    """Levels in play order: the ordered levels, then the Test (if any)."""
    sequence = list(activity.ordered_levels)
    test = activity.test
    if test:
        sequence.append(test)
    return sequence


def solved_level_ids(student, activity) -> set[int]:
    return set(
        LevelProgress.objects.filter(student=student, activity=activity, solved=True).values_list("level_id", flat=True)
    )


def unlocked_level_ids(student, activity, sequence=None, solved=None) -> set[int]:
    """The first level is open; each next level opens when the previous one is solved.

    A level the student already solved stays open even if the teacher reorders levels.
    """
    sequence = play_sequence(activity) if sequence is None else sequence
    solved = solved_level_ids(student, activity) if solved is None else solved
    unlocked = set()
    for i, level in enumerate(sequence):
        if i == 0 or sequence[i - 1].pk in solved or level.pk in solved:
            unlocked.add(level.pk)
    return unlocked


def is_unlocked(user, level) -> bool:
    if not getattr(user, "is_student", False):
        return True  # teachers preview everything
    return level.pk in unlocked_level_ids(user, level.activity)


def next_level(level):
    sequence = play_sequence(level.activity)
    ids = [lvl.pk for lvl in sequence]
    if level.pk not in ids:
        return None
    i = ids.index(level.pk)
    return sequence[i + 1] if i + 1 < len(sequence) else None


def refresh_progress(student, level) -> LevelProgress:
    """Recompute the LevelProgress row for (student, level) from its attempts."""
    attempts = list(Attempt.objects.filter(student=student, level=level).order_by("created_at", "pk"))
    progress, _ = LevelProgress.objects.get_or_create(student=student, level=level, defaults={"activity": level.activity})
    progress.activity = level.activity
    progress.tries = len(attempts)
    progress.time_spent_ms = sum(a.time_spent_ms for a in attempts)
    progress.result_counts = dict(Counter(a.result for a in attempts))
    progress.error_counts = dict(Counter(a.error_type for a in attempts if a.error_type))
    progress.view_counts = dict(Counter(a.view for a in attempts))
    progress.first_attempt_at = attempts[0].created_at if attempts else None
    progress.last_attempt_at = attempts[-1].created_at if attempts else None
    progress.last_result = attempts[-1].result if attempts else ""
    progress.last_error_type = attempts[-1].error_type if attempts else ""

    passed = [a for a in attempts if a.result == Status.PASSED]
    progress.solved = bool(passed)
    progress.best_steps = min((a.steps for a in passed), default=None)
    if passed:
        first = passed[0]
        upto = attempts[: attempts.index(first) + 1]
        progress.tries_to_solve = len(upto)
        progress.time_to_solve_ms = sum(a.time_spent_ms for a in upto)
        progress.solved_at = first.created_at
    else:
        progress.tries_to_solve = progress.time_to_solve_ms = progress.solved_at = None
    progress.save()
    return progress


@transaction.atomic
def record_attempt(*, student, level, program, result: dict, view="blocks", code="", time_spent_ms=0, layout=None):
    """Store one run and update the student's aggregate. Returns (attempt, progress, just_unlocked)."""
    activity = level.activity
    before = unlocked_level_ids(student, activity)
    previous_tries = Attempt.objects.select_for_update().filter(student=student, level=level).count()
    attempt = Attempt.objects.create(
        student=student,
        level=level,
        program=program,
        layout=layout,
        code=code if view == "code" else "",
        view=view if view in ("blocks", "code") else "blocks",
        result=result["status"],
        error_type=(result.get("error") or {}).get("type", "")[:40],
        steps=result["steps"],
        output=[tape["actual"] for tape in result["tapes"]["outputs"]],
        error=result["error"],
        failing_block=str(result.get("failing_block") or "")[:64],
        try_number=previous_tries + 1,
        time_spent_ms=max(0, min(int(time_spent_ms or 0), MAX_TIME_PER_TRY_MS)),
    )
    progress = refresh_progress(student, level)
    after = unlocked_level_ids(student, activity)
    return attempt, progress, after - before
