"""JSON endpoints for the game screen (students only) and the teacher's hint page."""

from django import forms
from django.contrib import messages as flash
from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.permissions import can_edit_activity, can_view_activity, is_student, teacher_required
from apps.analytics.services import is_unlocked
from apps.levels.models import Level
from contracts.diagnosis import ENGINE_ERRORS

from . import messages, services
from .models import LevelHint


def _student_level(request, pk) -> Level:
    """A level the student may play. Anything else is a 404, never a 403."""
    level = get_object_or_404(Level.objects.select_related("activity"), pk=pk)
    user = request.user
    if not is_student(user) or not can_view_activity(user, level.activity) or not is_unlocked(user, level):
        raise Http404
    return level


def _urls(level) -> dict:
    return {
        "observe": reverse("help_ladder:observe", args=[level.pk]),
        "hint": reverse("help_ladder:hint", args=[level.pk]),
    }


@require_GET
@login_required
def config(request, pk):
    """Everything ladder.js needs up front, so DUM-E's message shows with no extra request."""
    level = _student_level(request, pk)
    lang = messages.language()
    entry = services.get_entry(request.session, level.pk)
    return JsonResponse(
        {
            "lang": lang,
            "messages": messages.catalog(lang),
            # So ladder.js classifies a run like contracts.diagnosis.error_type_for does.
            "engine_errors": {name: kind.value for name, kind in ENGINE_ERRORS.items()},
            "urls": _urls(level),
            "state": services.state(level, entry),
        }
    )


@require_POST
@login_required
def observe(request, pk):
    """Call after each run: counts the student's latest recorded Attempt on this level."""
    level = _student_level(request, pk)
    attempt = services.latest_attempt(request.user, level)
    if attempt is None:
        entry = services.get_entry(request.session, level.pk)
        return JsonResponse({"state": services.state(level, entry), "message": None})
    entry = services.observe(request.session, attempt)
    return JsonResponse({"state": services.state(level, entry), "message": services.message_for(attempt, level)})


@require_POST
@login_required
def hint(request, pk):
    level = _student_level(request, pk)
    given, state = services.request_hint(request.session, request.user, level)
    if given is None:
        return JsonResponse({"detail": "No hint available right now.", "state": state}, status=409)
    return JsonResponse({"hint": given, "state": state})


# --- teacher: write the level's hint ----------------------------------------------------


class HintForm(forms.ModelForm):
    class Meta:
        model = LevelHint
        fields = ["text"]
        widgets = {"text": forms.Textarea(attrs={"rows": 4, "maxlength": 600})}
        labels = {"text": "Hint"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["text"].required = False  # empty = remove the hint


@login_required
@teacher_required
def edit_hint(request, pk):
    level = get_object_or_404(Level.objects.select_related("activity"), pk=pk)
    if not can_edit_activity(request.user, level.activity):
        raise Http404
    instance = LevelHint.objects.filter(level=level).first() or LevelHint(level=level)
    form = HintForm(request.POST or None, instance=instance)
    if request.method == "POST" and form.is_valid():
        if form.cleaned_data["text"].strip():
            form.save()
            flash.success(request, "Hint saved.")
        elif instance.pk:
            instance.delete()
            flash.success(request, "Hint removed.")
        return redirect("help_ladder:edit_hint", pk=level.pk)
    return render(request, "help_ladder/hint_form.html", {"level": level, "form": form, "hint_after": services.hint_after()})
