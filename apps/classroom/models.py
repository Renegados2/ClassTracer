"""Teacher class tools: student groups and announcements (per Activity)."""

from django.conf import settings
from django.db import models


class ClassGroup(models.Model):
    """A teacher's group of students in one activity. Suggested from profiles, then editable."""

    MAX_NAME = 60

    activity = models.ForeignKey("activities.Activity", on_delete=models.CASCADE, related_name="class_groups")
    name = models.CharField(max_length=MAX_NAME)
    key = models.CharField(max_length=40, blank=True, help_text='Suggestion bucket it came from, e.g. "stuck:loop". Empty if made by hand.')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["activity", "pk"]
        constraints = [models.UniqueConstraint(fields=["activity", "name"], name="unique_class_group_name")]

    def __str__(self):
        return self.name


class GroupMember(models.Model):
    """A student in a group. A student is in at most one group per activity."""

    group = models.ForeignKey(ClassGroup, on_delete=models.CASCADE, related_name="members")
    activity = models.ForeignKey("activities.Activity", on_delete=models.CASCADE, related_name="+")
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="class_groups")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["activity", "student"], name="one_class_group_per_student")]

    def __str__(self):
        return f"{self.student} in {self.group}"


class Announcement(models.Model):
    """A teacher's message to the whole class or one group, shown in the students' banner."""

    MAX_LENGTH = 280

    activity = models.ForeignKey("activities.Activity", on_delete=models.CASCADE, related_name="announcements")
    to_group = models.BooleanField(default=False, help_text="False: the whole class.")
    group = models.ForeignKey(
        ClassGroup, on_delete=models.SET_NULL, null=True, blank=True, related_name="announcements",
        help_text="The target group. If the group is deleted, the announcement reaches nobody.",
    )
    group_name = models.CharField(max_length=ClassGroup.MAX_NAME, blank=True, help_text="Group name when sent.")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    body = models.TextField(max_length=MAX_LENGTH)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"{self.activity}: {self.body[:40]}"

    @property
    def audience(self) -> str:
        return self.group_name if self.to_group else "Whole class"
