from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    """Project user. Every user is either a Teacher or a Student.

    Teachers are staff (they use the admin to author activities and levels) and
    belong to the "Teacher" group, which carries their model permissions.
    Object-level rules (a teacher only edits their own activities) live in
    apps.accounts.permissions.
    """

    class Role(models.TextChoices):
        TEACHER = "teacher", "Teacher"
        STUDENT = "student", "Student"

    role = models.CharField(max_length=16, choices=Role.choices, default=Role.STUDENT)

    @property
    def is_teacher(self) -> bool:
        return self.role == self.Role.TEACHER

    @property
    def is_student(self) -> bool:
        return self.role == self.Role.STUDENT

    def save(self, *args, **kwargs):
        # Admin access follows the role; superusers always keep it.
        self.is_staff = self.is_superuser or self.is_teacher
        update_fields = kwargs.get("update_fields")
        role_changed = update_fields is None or "role" in update_fields or "is_superuser" in update_fields
        if update_fields is not None and role_changed:
            kwargs["update_fields"] = {*update_fields, "is_staff"}
        super().save(*args, **kwargs)
        if role_changed:  # skip e.g. the last_login update on every login
            from .roles import sync_role_groups

            sync_role_groups(self)
