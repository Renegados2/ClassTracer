import secrets

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

JOIN_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I
JOIN_CODE_LENGTH = 6


def generate_join_code() -> str:
    return "".join(secrets.choice(JOIN_CODE_ALPHABET) for _ in range(JOIN_CODE_LENGTH))


def normalize_join_code(code: str) -> str:
    return "".join(code.split()).upper()


class Activity(models.Model):
    """A teacher's assignment: an ordered list of Levels plus an optional Test level."""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="owned_activities",
        limit_choices_to={"role": "teacher"},
    )
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    join_code = models.CharField(max_length=16, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name_plural = "activities"

    def __str__(self):
        return self.title

    def clean(self):
        if self.owner_id and not self.owner.is_teacher:
            raise ValidationError({"owner": "Only teachers can own activities."})

    def save(self, *args, **kwargs):
        if not self.join_code:
            self.join_code = self._unused_join_code()
        super().save(*args, **kwargs)

    @classmethod
    def _unused_join_code(cls) -> str:
        for _ in range(20):
            code = generate_join_code()
            if not cls.objects.filter(join_code=code).exists():
                return code
        raise RuntimeError("could not generate a unique join code")

    @property
    def ordered_levels(self):
        """The regular levels, in play order (excludes the Test)."""
        return self.levels.filter(is_test=False).order_by("order", "pk")

    @property
    def test(self):
        """The optional Test level, or None."""
        return self.levels.filter(is_test=True).first()


class Enrollment(models.Model):
    """A Student's membership in an Activity, created by entering its join code."""

    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="enrollments",
        limit_choices_to={"role": "student"},
    )
    activity = models.ForeignKey(Activity, on_delete=models.CASCADE, related_name="enrollments")
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-joined_at"]
        constraints = [
            models.UniqueConstraint(fields=["student", "activity"], name="unique_enrollment"),
        ]

    def __str__(self):
        return f"{self.student} in {self.activity}"

    def clean(self):
        if self.student_id and not self.student.is_student:
            raise ValidationError({"student": "Only students can enroll in activities."})
