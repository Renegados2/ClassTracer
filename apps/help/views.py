"""JSON endpoints for help requests. Objects the user may not see are 404, never 403."""

import json

from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.permissions import can_view_activity, is_teacher
from apps.levels.models import Level

from . import services, summary
from .models import HelpRequest

MAX_BODY_BYTES = 10_000


def _get_request(pk, user, check) -> HelpRequest:
    help_request = get_object_or_404(HelpRequest.objects.select_related("student", "activity", "level"), pk=pk)
    if not check(user, help_request):
        raise Http404
    return help_request


def _ok(help_request, status=200):
    return JsonResponse({"request": services.serialize(help_request)}, status=status)


def _conflict(error):
    return JsonResponse({"detail": str(error)}, status=409)


@require_POST
@login_required
def request_help(request, level_id):
    level = get_object_or_404(Level.objects.select_related("activity"), pk=level_id)
    if not can_view_activity(request.user, level.activity):
        raise Http404
    try:
        help_request, created = services.request_help(request.user, level)
    except PermissionError as exc:
        return JsonResponse({"detail": str(exc)}, status=403)
    return JsonResponse({"request": services.serialize(help_request), "created": created}, status=201 if created else 200)


@require_GET
@login_required
def detail(request, pk):
    return _ok(_get_request(pk, request.user, services.can_view_request))


@require_POST
@login_required
def messages(request, pk):
    help_request = _get_request(pk, request.user, services.can_view_request)
    if len(request.body) > MAX_BODY_BYTES:
        return JsonResponse({"detail": "Message is too long."}, status=413)
    try:
        data = json.loads(request.body)
    except ValueError:
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("body"), str):
        return JsonResponse({"detail": 'Send JSON like {"body": "..."}.'}, status=400)
    try:
        services.post_message(request.user, help_request, data["body"])
    except services.HelpError as exc:
        return _conflict(exc)
    return _ok(help_request, status=201)


@require_POST
@login_required
def start(request, pk):
    help_request = _get_request(pk, request.user, services.is_owner)
    try:
        services.start_chat(request.user, help_request)
    except services.HelpError as exc:
        return _conflict(exc)
    return _ok(help_request)


@require_POST
@login_required
def close(request, pk):
    help_request = _get_request(pk, request.user, services.is_owner)
    try:
        services.close(request.user, help_request)
    except services.HelpError as exc:
        return _conflict(exc)
    return _ok(help_request)


@require_POST
@login_required
def cancel(request, pk):
    help_request = _get_request(pk, request.user, lambda user, r: r.student_id == user.pk)
    try:
        services.cancel(request.user, help_request)
    except services.HelpError as exc:
        return _conflict(exc)
    return _ok(help_request)


@require_GET
@login_required
def inbox(request):
    """The teacher's open requests (pending first-come-first-served, then active chats)."""
    if not is_teacher(request.user):
        raise Http404
    open_requests = services.requests_for_teacher(request.user)
    return JsonResponse({"requests": [services.serialize(r) for r in open_requests]})


@require_GET
@login_required
def teacher_summary(request, pk):
    """Summary of the student for the activity's teacher. Loaded after the chat opens (it may call the AI)."""
    help_request = _get_request(pk, request.user, services.is_owner)
    return JsonResponse({"summary": summary.summary_for(help_request)})
