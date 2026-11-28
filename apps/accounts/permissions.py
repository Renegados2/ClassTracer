"""Role checks and object-level permissions, shared by views and the admin."""

from django.contrib.auth.decorators import user_passes_test
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin


def is_teacher(user) -> bool:
    return user.is_authenticated and getattr(user, "is_teacher", False)


def is_student(user) -> bool:
    return user.is_authenticated and getattr(user, "is_student", False)


def can_edit_activity(user, activity) -> bool:
    """Only the owning teacher (or a superuser) may edit an activity and its levels."""
    if not user.is_authenticated:
        return False
    return user.is_superuser or (is_teacher(user) and activity.owner_id == user.pk)


def can_view_activity(user, activity) -> bool:
    """Owners, superusers and enrolled students may see an activity."""
    if can_edit_activity(user, activity):
        return True
    return is_student(user) and activity.enrollments.filter(student=user).exists()


teacher_required = user_passes_test(is_teacher)
student_required = user_passes_test(is_student)


class TeacherRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    def test_func(self):
        return is_teacher(self.request.user)


class StudentRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    def test_func(self):
        return is_student(self.request.user)
