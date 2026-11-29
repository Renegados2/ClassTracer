from django.conf import settings
from django.db import models

from contracts.diagnosis import Concept


class PracticeRound(models.Model):
    """A reinforcement variant of a Level: fresh inputs, outputs from the teacher's solution.

    Practice runs are not Attempts: they never count toward unlocking or LevelProgress.
    """

    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="practice_rounds")
    level = models.ForeignKey("levels.Level", on_delete=models.CASCADE, related_name="practice_rounds")
    concept = models.CharField(max_length=20, blank=True, choices=[(c.value, c.name.title()) for c in Concept])
    seed = models.BigIntegerField()
    inputs = models.JSONField(help_text="Input tapes, in order (index 0 = CT_INPUT_1).")
    expected_outputs = models.JSONField(help_text="Outputs of the teacher's solution on these inputs.")
    runs = models.PositiveIntegerField(default=0)
    best_stars = models.PositiveSmallIntegerField(null=True, blank=True)
    solved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["student", "level", "created_at"])]

    def __str__(self):
        return f"practice {self.pk} · {self.student} / {self.level}"
