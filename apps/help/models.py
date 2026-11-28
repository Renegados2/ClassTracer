"""A student asking their teacher for help, and the 1:1 chat that follows.

Lifecycle: pending (student clicked the teacher) -> active (teacher pressed "Start chat")
-> resolved (teacher closed the chat, or the student cancelled while pending).
A student has at most one open (pending or active) request per activity; the database
enforces it with a conditional unique constraint.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q


class HelpRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACTIVE = "active", "Chat open"
        RESOLVED = "resolved", "Resolved"

    OPEN_STATUSES = (Status.PENDING, Status.ACTIVE)

    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="help_requests")
    activity = models.ForeignKey("activities.Activity", on_delete=models.CASCADE, related_name="help_requests")
    level = models.ForeignKey(
        "levels.Level", on_delete=models.CASCADE, related_name="help_requests",
        help_text="The level the student was playing when they asked.",
    )
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    started_at = models.DateTimeField(null=True, blank=True, help_text="When the teacher opened the chat.")
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        help_text="Who closed it: the teacher, or the student when they cancelled.",
    )

    class Meta:
        ordering = ["created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["student", "activity"],
                condition=Q(status__in=["pending", "active"]),
                name="one_open_help_request_per_student_activity",
            ),
        ]
        indexes = [models.Index(fields=["activity", "status"])]

    def __str__(self):
        return f"{self.student} · {self.level} ({self.get_status_display()})"

    @property
    def is_open(self) -> bool:
        return self.status in self.OPEN_STATUSES


class ChatMessage(models.Model):
    """One line of a help chat. Stored: see docs/help.md for why and for how long."""

    MAX_LENGTH = 1000

    request = models.ForeignKey(HelpRequest, on_delete=models.CASCADE, related_name="messages")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    body = models.TextField(max_length=MAX_LENGTH)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"{self.author}: {self.body[:40]}"
