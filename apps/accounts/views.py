from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render

from apps.analytics.models import Attempt, LevelProgress

from .permissions import student_required

from .forms import StudentSignupForm


def signup(request):
    if request.user.is_authenticated:
        return redirect("activities:home")
    form = StudentSignupForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        login(request, form.save())
        return redirect("activities:home")
    return render(request, "accounts/signup.html", {"form": form})


@login_required
@student_required
def profile(request):
    """The student's own record: progress per level and recent attempts."""
    progress = (
        LevelProgress.objects.filter(student=request.user)
        .select_related("activity", "level")
        .order_by("activity__title", "level__is_test", "level__order")
    )
    activities = {}
    for row in progress:
        activities.setdefault(row.activity, []).append(row)
    attempts = Attempt.objects.filter(student=request.user).select_related("level__activity")[:50]
    totals = {
        "solved": sum(1 for row in progress if row.solved),
        "tries": sum(row.tries for row in progress),
        "time_ms": sum(row.time_spent_ms for row in progress),
    }
    return render(request, "accounts/profile.html", {"activities": activities, "attempts": attempts, "totals": totals})
