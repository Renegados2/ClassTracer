"""Flat records of student progress, for teachers and later AI analysis."""

from .models import Attempt, LevelProgress


def attempt_record(attempt: Attempt) -> dict:
    return {
        "try": attempt.try_number,
        "at": attempt.created_at.isoformat(),
        "result": attempt.result,
        "error_type": attempt.error_type or None,
        "error_message": (attempt.error or {}).get("message"),
        "steps": attempt.steps,
        "time_spent_s": round(attempt.time_spent_ms / 1000, 1),
        "view": attempt.view,
        "program": attempt.program,
        "layout": attempt.layout,
        "code": attempt.code or None,
    }


def progress_records(*, activity_id=None, student_id=None, include_attempts=False):
    rows = LevelProgress.objects.select_related("student", "level").order_by("activity_id", "student_id", "level__is_test", "level__order")
    if activity_id is not None:
        rows = rows.filter(activity_id=activity_id)
    if student_id is not None:
        rows = rows.filter(student_id=student_id)
    for row in rows:
        record = row.as_record()
        if include_attempts:
            attempts = Attempt.objects.filter(student_id=row.student_id, level_id=row.level_id).order_by("created_at")
            record["attempts"] = [attempt_record(a) for a in attempts]
        yield record
