from django.core.exceptions import ValidationError

from .models import Activity, Enrollment, normalize_join_code


def join_activity(student, code: str) -> tuple[Enrollment, bool]:
    """Enroll `student` in the activity with join `code`. Returns (enrollment, created)."""
    if not getattr(student, "is_student", False):
        raise ValidationError("Only students can join activities.")
    try:
        activity = Activity.objects.get(join_code=normalize_join_code(code))
    except Activity.DoesNotExist:
        raise ValidationError("No activity uses that join code. Check it with your teacher.") from None
    return Enrollment.objects.get_or_create(student=student, activity=activity)
