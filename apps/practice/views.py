"""JSON endpoints for practice rounds and stars. Same access rules as the game screen."""

import json

from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.permissions import can_view_activity
from apps.analytics.services import is_unlocked
from apps.levels.models import Level
from apps.levels.schema import LevelSchemaError

from . import services
from .models import PracticeRound

MAX_BODY_BYTES = 200_000


def _level(request, pk) -> Level:
    level = get_object_or_404(Level.objects.select_related("activity"), pk=pk)
    if not can_view_activity(request.user, level.activity):
        raise Http404
    return level


def _json_body(request):
    if len(request.body) > MAX_BODY_BYTES:
        return None
    try:
        data = json.loads(request.body or b"{}")
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _locked():
    return JsonResponse({"detail": "This level is still locked."}, status=403)


def _round_data(practice: PracticeRound) -> dict:
    return {
        "id": practice.pk,
        "level_id": practice.level_id,
        "concept": practice.concept or None,
        "inputs": practice.inputs,
        "expected_outputs": practice.expected_outputs,
        "runs": practice.runs,
        "best_stars": practice.best_stars,
        "run_url": reverse("practice:run", args=[practice.pk]),
    }


@require_GET
@login_required
def offer(request, pk):
    level = _level(request, pk)
    if not is_unlocked(request.user, level):
        return _locked()
    data = services.offer_for(request.user, level)
    data["start_url"] = reverse("practice:start", args=[level.pk]) if data["offer"] else None
    return JsonResponse(data)


@require_POST
@login_required
def start(request, pk):
    level = _level(request, pk)
    if not is_unlocked(request.user, level):
        return _locked()
    data = _json_body(request)
    if data is None:
        return JsonResponse({"detail": "Send a JSON object."}, status=400)
    concept = data.get("concept") if isinstance(data.get("concept"), str) else ""
    try:
        practice = services.start_round(request.user, level, concept=concept)
    except services.PracticeUnavailable as exc:
        return JsonResponse({"detail": f"No practice round for this level: {exc}."}, status=422)
    except LevelSchemaError:
        return JsonResponse({"detail": "This level is not configured correctly."}, status=503)
    return JsonResponse(_round_data(practice), status=201)


@require_POST
@login_required
def run(request, round_pk):
    practice = get_object_or_404(PracticeRound.objects.select_related("level__activity"), pk=round_pk, student=request.user)
    if not can_view_activity(request.user, practice.level.activity):
        raise Http404
    data = _json_body(request)
    if data is None or "program" not in data:
        return JsonResponse({"detail": 'Send JSON like {"program": [...]}.'}, status=400)
    try:
        return JsonResponse(services.run_round(practice, data["program"]))
    except LevelSchemaError:
        return JsonResponse({"detail": "This level is not configured correctly."}, status=503)


@require_GET
@login_required
def review(request, pk):
    level = _level(request, pk)
    try:
        data = services.level_review(request.user, level)
    except LevelSchemaError:
        return JsonResponse({"detail": "This level is not configured correctly."}, status=503)
    if data is None:
        return JsonResponse({"detail": "Solve the level first."}, status=404)
    return JsonResponse(data)
