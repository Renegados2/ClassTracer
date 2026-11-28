from django.contrib.auth.forms import UserCreationForm

from .models import User


class StudentSignupForm(UserCreationForm):
    """Public sign-up always creates Students. Teachers are created by an admin."""

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "first_name", "last_name")

    def save(self, commit=True):
        user = super().save(commit=False)
        user.role = User.Role.STUDENT
        if commit:
            user.save()
        return user
