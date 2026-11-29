"""Teacher pages for creating and editing levels."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Max
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.permissions import teacher_required
from apps.activities.models import Activity

from .forms import LevelForm
from .models import Level


def _own_activity(request, pk) -> Activity:
    return get_object_or_404(Activity, pk=pk, owner=request.user)


def _own_level(request, pk) -> Level:
    return get_object_or_404(Level.objects.select_related("activity"), pk=pk, activity__owner=request.user)


def _save(form: LevelForm, level: Level) -> Level:
    level.apply_spec(form.spec)
    level.mode, level.mode_config = form.mode_name, form.mode_config
    level.full_clean()
    level.save()
    return level


@login_required
@teacher_required
def level_create(request, activity_pk):
    activity = _own_activity(request, activity_pk)
    form = LevelForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            last = activity.levels.filter(is_test=False).aggregate(m=Max("order"))["m"] or 0
            level = _save(form, Level(activity=activity, order=last + 1))
        messages.success(request, f"Level “{level.name}” saved. Its solution passes.")
        return redirect("teach:activity", pk=activity.pk)
    return render(request, "teach/level_form.html", {"form": form, "activity": activity, "level": None})


@login_required
@teacher_required
def level_edit(request, pk):
    level = _own_level(request, pk)
    form = LevelForm(request.POST or None, level=level)
    if request.method == "POST" and form.is_valid():
        _save(form, level)
        messages.success(request, f"Level “{level.name}” saved. Its solution passes.")
        return redirect("teach:activity", pk=level.activity_id)
    return render(request, "teach/level_form.html", {"form": form, "activity": level.activity, "level": level})


@require_POST
@login_required
@teacher_required
def level_delete(request, pk):
    level = _own_level(request, pk)
    activity_pk = level.activity_id
    level.delete()
    messages.success(request, f"Level “{level.name}” deleted.")
    return redirect("teach:activity", pk=activity_pk)
