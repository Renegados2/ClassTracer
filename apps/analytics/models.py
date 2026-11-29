from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from apps.engine.interpreter import Status

VIEW_CHOICES = [("blocks", "Blocks"), ("code", "Python code")]


class Attempt(models.Model):
    """One run of a student's program on a level (the raw event log)."""

    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="attempts",
        limit_choices_to={"role": "student"},
    )
    level = models.ForeignKey("levels.Level", on_delete=models.CASCADE, related_name="attempts")
    program = models.JSONField(help_text="The submitted block program (the stack under the start anchor).")
    layout = models.JSONField(
        null=True,
        blank=True,
        help_text="Where the blocks were on the canvas: {start: {x, y}, loose: [{x, y, blocks}]}. Loose blocks don't run.",
    )
    code = models.TextField(blank=True, help_text="The Python the student typed, when they ran from code view.")
    view = models.CharField(max_length=10, choices=VIEW_CHOICES, default="blocks")
    result = models.CharField(max_length=20, choices=Status.CHOICES)
    error_type = models.CharField(max_length=40, blank=True, db_index=True, help_text="e.g. ZeroDivisionError")
    steps = models.PositiveIntegerField(default=0)
    output = models.JSONField(default=list, blank=True, help_text="Actual output tapes, in order.")
    error = models.JSONField(null=True, blank=True, help_text="{type, message, block} when the run failed.")
    failing_block = models.CharField(
        max_length=64, blank=True, help_text="Id of the block the engine blamed (error or wrong output)."
    )
    try_number = models.PositiveIntegerField(default=1, help_text="1 for the student's first run of this level.")
    time_spent_ms = models.PositiveIntegerField(default=0, help_text="Active time on the level since the previous run.")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["student", "level", "created_at"])]

    def __str__(self):
        return f"{self.student} / {self.level} / try {self.try_number} / {self.result}"

    @property
    def passed(self) -> bool:
        return self.result == Status.PASSED

    def clean(self):
        if self.student_id and not self.student.is_student:
            raise ValidationError({"student": "Only students make attempts."})
        if self.student_id and self.level_id:
            if not self.level.activity.enrollments.filter(student_id=self.student_id).exists():
                raise ValidationError("The student is not enrolled in this level's activity.")


class LevelProgress(models.Model):
    """Aggregate of a student's attempts on one level.

    Rebuilt from Attempt rows after every run (apps.analytics.services), so it can
    always be recomputed with `manage.py rebuild_progress`. `as_record()` is the
    flat, JSON-friendly shape intended for later AI analysis.
    """

    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="level_progress")
    level = models.ForeignKey("levels.Level", on_delete=models.CASCADE, related_name="progress")
    activity = models.ForeignKey("activities.Activity", on_delete=models.CASCADE, related_name="progress")

    tries = models.PositiveIntegerField(default=0)
    solved = models.BooleanField(default=False)
    tries_to_solve = models.PositiveIntegerField(null=True, blank=True)
    time_spent_ms = models.PositiveBigIntegerField(default=0)
    time_to_solve_ms = models.PositiveBigIntegerField(null=True, blank=True)
    best_steps = models.PositiveIntegerField(null=True, blank=True, help_text="Fewest steps among passing runs.")
    result_counts = models.JSONField(default=dict, help_text='{"passed": 1, "failed": 3, ...}')
    error_counts = models.JSONField(default=dict, help_text='{"EmptyInputError": 2, ...}')
    view_counts = models.JSONField(default=dict, help_text='{"blocks": 4, "code": 1}')
    last_result = models.CharField(max_length=20, blank=True)
    last_error_type = models.CharField(max_length=40, blank=True)
    first_attempt_at = models.DateTimeField(null=True, blank=True)
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    solved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name_plural = "level progress"
        ordering = ["activity", "student", "level"]
        constraints = [models.UniqueConstraint(fields=["student", "level"], name="unique_progress_per_student_level")]
        indexes = [models.Index(fields=["activity", "student"])]

    def __str__(self):
        return f"{self.student} / {self.level}: {'solved' if self.solved else f'{self.tries} tries'}"

    def as_record(self) -> dict:
        return {
            "student_id": self.student_id,
            "student": self.student.get_username(),
            "activity_id": self.activity_id,
            "level_id": self.level_id,
            "level": self.level.name,
            "level_order": self.level.order,
            "is_test": self.level.is_test,
            "tries": self.tries,
            "solved": self.solved,
            "tries_to_solve": self.tries_to_solve,
            "time_spent_s": round(self.time_spent_ms / 1000, 1),
            "time_to_solve_s": None if self.time_to_solve_ms is None else round(self.time_to_solve_ms / 1000, 1),
            "best_steps": self.best_steps,
            "result_counts": self.result_counts,
            "error_counts": self.error_counts,
            "view_counts": self.view_counts,
            "last_result": self.last_result,
            "last_error_type": self.last_error_type,
            "first_attempt_at": self.first_attempt_at.isoformat() if self.first_attempt_at else None,
            "last_attempt_at": self.last_attempt_at.isoformat() if self.last_attempt_at else None,
            "solved_at": self.solved_at.isoformat() if self.solved_at else None,
        }
