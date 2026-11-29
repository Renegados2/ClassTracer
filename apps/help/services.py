"""Help requests and chat: every rule lives here; views and the WebSocket consumer call in."""

from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from apps.accounts.permissions import can_view_activity, is_student, is_teacher
from apps.analytics.services import is_unlocked

from . import realtime
from .models import ChatMessage, HelpRequest

Status = HelpRequest.Status


class HelpError(Exception):
    """A request that is understood but not allowed right now (HTTP 409)."""


# --- visibility ---------------------------------------------------------------


def _display_name(user) -> str:
    """Full name when set (like the rest of the teacher UI), else the username."""
    return user.get_full_name() or user.get_username()

def is_owner(user, help_request) -> bool:
    """The teacher who owns the activity. Only they see and act on its requests."""
    return is_teacher(user) and help_request.activity.owner_id == user.pk


def can_view_request(user, help_request) -> bool:
    return user.is_authenticated and (help_request.student_id == user.pk or is_owner(user, help_request))


def requests_for_teacher(teacher):
    """Open requests from the teacher's own activities, oldest first."""
    if not is_teacher(teacher):
        return HelpRequest.objects.none()
    return (
        HelpRequest.objects.filter(activity__owner=teacher, status__in=HelpRequest.OPEN_STATUSES)
        .select_related("student", "activity", "level")
        .order_by("created_at")
    )


def open_request_for(student, activity):
    return HelpRequest.objects.filter(
        student=student, activity=activity, status__in=HelpRequest.OPEN_STATUSES
    ).select_related("activity", "level", "student").first()


# --- actions ------------------------------------------------------------------

def request_help(student, level) -> tuple[HelpRequest, bool]:
    """Student clicked the teacher. Returns (request, created); never makes a duplicate."""
    if not is_student(student) or not can_view_activity(student, level.activity):
        raise PermissionError("Only students enrolled in this activity can ask for help here.")
    if not is_unlocked(student, level):
        raise PermissionError("This level is still locked.")
    existing = open_request_for(student, level.activity)
    if existing:
        return existing, False
    try:
        with transaction.atomic():
            help_request = HelpRequest.objects.create(student=student, activity=level.activity, level=level)
    except IntegrityError:  # a double click raced us; the constraint kept one
        return open_request_for(student, level.activity), False
    realtime.notify(help_request, "created")
    return help_request, True


def _transition(help_request, allowed_from, **changes) -> HelpRequest:
    """Change status only if it is still in allowed_from (safe against two tabs racing)."""
    updated = HelpRequest.objects.filter(pk=help_request.pk, status__in=allowed_from).update(**changes)
    help_request.refresh_from_db()
    if not updated:
        raise HelpError(f"This request is already {help_request.get_status_display().lower()}.")
    return help_request


def start_chat(teacher, help_request) -> HelpRequest:
    if help_request.status == Status.ACTIVE:
        return help_request
    _transition(help_request, [Status.PENDING], status=Status.ACTIVE, started_at=timezone.now())
    realtime.notify(help_request, "started")
    return help_request


def close(user, help_request) -> HelpRequest:
    """Teacher closes the chat (pending or active) -> resolved."""
    _transition(
        help_request, HelpRequest.OPEN_STATUSES,
        status=Status.RESOLVED, resolved_at=timezone.now(), resolved_by=user,
    )
    realtime.notify(help_request, "resolved")
    return help_request


def cancel(student, help_request) -> HelpRequest:
    """Student withdraws a request the teacher hasn't picked up yet."""
    _transition(help_request, [Status.PENDING], status=Status.RESOLVED, resolved_at=timezone.now(), resolved_by=student)
    realtime.notify(help_request, "resolved")
    return help_request


def post_message(user, help_request, body: str) -> ChatMessage:
    body = (body or "").strip()
    if not body:
        raise HelpError("Type a message first.")
    if len(body) > ChatMessage.MAX_LENGTH:
        raise HelpError(f"Messages are limited to {ChatMessage.MAX_LENGTH} characters.")
    if help_request.status != Status.ACTIVE:
        raise HelpError("The chat is not open.")
    message = ChatMessage.objects.create(request=help_request, author=user, body=body)
    realtime.notify(help_request, "message")
    return message


# --- JSON shape ---------------------------------------------------------------

def _iso(value):
    return value.isoformat() if value else None


def serialize_message(message, student_id) -> dict:
    return {
        "id": message.pk,
        "from": "student" if message.author_id == student_id else "teacher",
        "author": _display_name(message.author),
        "body": message.body,
        "created_at": _iso(message.created_at),
    }


def serialize(help_request, *, with_messages=True) -> dict:
    pk = help_request.pk
    data = {
        "id": pk,
        "status": help_request.status,
        "student": {"id": help_request.student_id, "name": _display_name(help_request.student)},
        "activity": {"id": help_request.activity_id, "title": help_request.activity.title},
        "level": {"id": help_request.level_id, "name": help_request.level.name},
        "created_at": _iso(help_request.created_at),
        "started_at": _iso(help_request.started_at),
        "resolved_at": _iso(help_request.resolved_at),
        "urls": {
            "detail": reverse("help:detail", args=[pk]),
            "messages": reverse("help:messages", args=[pk]),
            "start": reverse("help:start", args=[pk]),
            "close": reverse("help:close", args=[pk]),
            "cancel": reverse("help:cancel", args=[pk]),
            "summary": reverse("help:summary", args=[pk]),
            "student_progress": reverse("teach:student", args=[help_request.activity_id, help_request.student_id]),
        },
    }
    if with_messages:
        messages = help_request.messages.select_related("author")
        data["messages"] = [serialize_message(m, help_request.student_id) for m in messages]
    return data
