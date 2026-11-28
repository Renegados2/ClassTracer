"""Teacher pages: own activities, level ordering, join codes, enrolled students."""

import json

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, Max, Q, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.permissions import teacher_required
from apps.analytics.exports import progress_records
from apps.analytics.models import Attempt, LevelProgress
from apps.analytics.services import play_sequence
from apps.engine.pycode import program_to_python

from .models import Activity


class ActivityForm(forms.ModelForm):
    class Meta:
        model = Activity
        fields = ("title", "description")
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}


def _own_activity(request, pk) -> Activity:
    return get_object_or_404(Activity, pk=pk, owner=request.user)


@login_required
@teacher_required
def home(request):
    activities = request.user.owned_activities.annotate(
        level_count=Count("levels", distinct=True),
        student_count=Count("enrollments", distinct=True),
    )
    form = ActivityForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        activity = form.save(commit=False)
        activity.owner = request.user
        activity.save()
        messages.success(request, f"Activity created. Students join with code {activity.join_code}.")
        return redirect("teach:activity", pk=activity.pk)
    return render(request, "teach/home.html", {"activities": activities, "form": form})


def _student_rows(activity, sequence):
    total = len(sequence)
    stats = {
        row["student_id"]: row
        for row in LevelProgress.objects.filter(activity=activity)
        .values("student_id")
        .annotate(
            solved=Count("pk", filter=Q(solved=True)),
            tries=Sum("tries"),
            time_ms=Sum("time_spent_ms"),
            last=Max("last_attempt_at"),
        )
    }
    rows = []
    for enrollment in activity.enrollments.select_related("student").order_by("student__username"):
        s = stats.get(enrollment.student_id, {})
        rows.append({
            "student": enrollment.student,
            "joined_at": enrollment.joined_at,
            "solved": s.get("solved", 0),
            "total": total,
            "tries": s.get("tries") or 0,
            "time_ms": s.get("time_ms") or 0,
            "last": s.get("last"),
        })
    return rows


@login_required
@teacher_required
def activity(request, pk):
    activity = _own_activity(request, pk)
    form = ActivityForm(request.POST or None, instance=activity)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Activity saved.")
        return redirect("teach:activity", pk=activity.pk)
    sequence = play_sequence(activity)
    return render(
        request,
        "teach/activity.html",
        {
            "activity": activity,
            "form": form,
            "levels": [lvl for lvl in sequence if not lvl.is_test],
            "test": activity.test,
            "students": _student_rows(activity, sequence),
        },
    )


@require_POST
@login_required
@teacher_required
def reorder(request, pk):
    """Body: {"order": [level ids in play order], "test": level id or null}."""
    activity = _own_activity(request, pk)
    try:
        data = json.loads(request.body)
        order = [int(i) for i in data["order"]]
        test = int(data["test"]) if data.get("test") is not None else None
    except (ValueError, KeyError, TypeError):
        return JsonResponse({"detail": 'Send {"order": [ids...], "test": id|null}.'}, status=400)
    ids = set(activity.levels.values_list("pk", flat=True))
    listed = order + ([test] if test is not None else [])
    if set(listed) != ids or len(listed) != len(ids):
        return JsonResponse({"detail": "Every level of the activity must appear exactly once."}, status=400)

    with transaction.atomic():
        levels = activity.levels.select_for_update()
        # Park everything on unique temporary orders first so the unique constraints never clash.
        for level in levels:
            level.order, level.is_test = 100_000 + level.pk, False
            level.save(update_fields=["order", "is_test"])
        for position, level_id in enumerate(order, start=1):
            activity.levels.filter(pk=level_id).update(order=position)
        if test is not None:
            activity.levels.filter(pk=test).update(is_test=True, order=0)
    return JsonResponse({"ok": True})


@require_POST
@login_required
@teacher_required
def new_join_code(request, pk):
    activity = _own_activity(request, pk)
    activity.join_code = Activity._unused_join_code()
    activity.save(update_fields=["join_code", "updated_at"])
    messages.success(request, f"New join code: {activity.join_code}. The old code no longer works.")
    return redirect("teach:activity", pk=activity.pk)


@require_POST
@login_required
@teacher_required
def activity_delete(request, pk):
    activity = _own_activity(request, pk)
    activity.delete()
    messages.success(request, f"Activity “{activity.title}” deleted.")
    return redirect("teach:home")


@login_required
@teacher_required
def student(request, pk, student_pk):
    activity = _own_activity(request, pk)
    enrollment = get_object_or_404(activity.enrollments.select_related("student"), student_id=student_pk)
    student = enrollment.student
    sequence = play_sequence(activity)
    progress = {p.level_id: p for p in LevelProgress.objects.filter(activity=activity, student=student)}
    attempts = list(
        Attempt.objects.filter(student=student, level__activity=activity).select_related("level")[:100]
    )
    for attempt in attempts:
        attempt.python = attempt.code or program_to_python_safe(attempt.program)
    return render(
        request,
        "teach/student.html",
        {
            "activity": activity,
            "student": student,
            "enrollment": enrollment,
            "rows": [{"level": lvl, "progress": progress.get(lvl.pk)} for lvl in sequence],
            "attempts": attempts,
        },
    )


def program_to_python_safe(program) -> str:
    try:
        return program_to_python(program) if isinstance(program, list) else ""
    except (KeyError, TypeError, ValueError, AttributeError):
        return "(program could not be displayed)"


@login_required
@teacher_required
def export(request, pk):
    """Per student/level aggregates (+ attempts with ?attempts=1) as JSON, for analysis."""
    activity = _own_activity(request, pk)
    records = list(progress_records(activity_id=activity.pk, include_attempts=request.GET.get("attempts") == "1"))
    response = JsonResponse({"activity": {"id": activity.pk, "title": activity.title}, "records": records}, json_dumps_params={"indent": 2})
    response["Content-Disposition"] = f'attachment; filename="activity-{activity.pk}-progress.json"'
    return response

