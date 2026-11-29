from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from apps.accounts.permissions import can_edit_activity, can_view_activity, student_required
from apps.analytics.models import LevelProgress
from apps.analytics.services import play_sequence, unlocked_level_ids

from .models import Activity
from .services import join_activity


@login_required
def home(request):
    user = request.user
    if user.is_teacher:
        return redirect("teach:home")
    if user.is_superuser:
        activities = Activity.objects.all()
    else:
        activities = Activity.objects.filter(enrollments__student=user)
    return render(request, "activities/home.html", {"activities": activities.select_related("owner")})


@require_http_methods(["GET", "POST"])
@login_required
@student_required
def join(request):
    if request.method == "GET":  # a typed or refreshed /join/: the form is on the home page
        return redirect("activities:home")
    try:
        enrollment, created = join_activity(request.user, request.POST.get("code", ""))
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
        return redirect("activities:home")
    if created:
        messages.success(request, f"You joined “{enrollment.activity}”.")
    else:
        messages.info(request, f"You're already in “{enrollment.activity}”.")
    return redirect("activities:detail", pk=enrollment.activity.pk)


@login_required
def detail(request, pk):
    activity = get_object_or_404(Activity.objects.select_related("owner"), pk=pk)
    if not can_view_activity(request.user, activity):
        raise Http404
    if can_edit_activity(request.user, activity) and not request.user.is_superuser:
        return redirect("teach:activity", pk=activity.pk)  # teachers manage it on their page

    sequence = play_sequence(activity)
    progress = {p.level_id: p for p in LevelProgress.objects.filter(student=request.user, activity=activity)}
    solved = {level_id for level_id, p in progress.items() if p.solved}
    unlocked = unlocked_level_ids(request.user, activity, sequence, solved)
    rows = [
        {
            "level": level,
            "number": i + 1,
            "progress": progress.get(level.pk),
            "solved": level.pk in solved,
            "unlocked": level.pk in unlocked,
        }
        for i, level in enumerate(sequence)
    ]
    return render(
        request,
        "activities/detail.html",
        {"activity": activity, "rows": rows, "solved_count": len(solved), "total": len(sequence)},
    )
