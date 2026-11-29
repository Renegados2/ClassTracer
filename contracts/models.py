"""StudentProfile: per-student learning stats (fields only; whoever fills them owns the logic).

The pseudonym is the only student identifier that may leave the server (e.g. to an AI
provider). Rows older than settings.STUDENT_PROFILE_RETENTION_DAYS (by `updated_at`) are
meant to be deleted; the cleanup job is not part of the contract.
"""

import uuid

from django.conf import settings
from django.db import models

from .diagnosis import Concept


class StudentProfile(models.Model):
    student = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="learning_profile")
    pseudonym = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"profile {self.pseudonym}"


class ConceptStats(models.Model):
    """Per student and Concept."""

    profile = models.ForeignKey(StudentProfile, on_delete=models.CASCADE, related_name="concepts")
    concept = models.CharField(max_length=20, choices=[(c.value, c.name.title()) for c in Concept])
    attempts = models.PositiveIntegerField(default=0)
    successes = models.PositiveIntegerField(default=0)
    error_counts = models.JSONField(default=dict, blank=True, help_text="ErrorType value -> count")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["profile", "concept"], name="one_concept_stats_per_profile")]

    def __str__(self):
        return f"{self.profile} · {self.concept}"


class LevelStats(models.Model):
    """Per student and Level."""

    profile = models.ForeignKey(StudentProfile, on_delete=models.CASCADE, related_name="levels")
    level = models.ForeignKey("levels.Level", on_delete=models.CASCADE, related_name="+")
    attempts = models.PositiveIntegerField(default=0)
    time_spent_ms = models.PositiveBigIntegerField(default=0)
    hints_used = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["profile", "level"], name="one_level_stats_per_profile")]

    def __str__(self):
        return f"{self.profile} · level {self.level_id}"
