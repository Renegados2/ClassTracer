"""Push "something changed" pings to connected browsers.

The HTTP endpoints are the source of truth. A ping only tells a browser to refetch, so a
missed ping costs at most one polling interval. With HELP_REALTIME="polling" (or no channel
layer) publish() is a no-op and browsers poll on a timer.
"""

import logging

from django.conf import settings
from django.db import transaction

log = logging.getLogger(__name__)


def enabled() -> bool:
    return settings.HELP_REALTIME == "channels"


def teacher_group(teacher_id: int) -> str:
    return f"help.teacher.{teacher_id}"


def request_group(request_id: int) -> str:
    return f"help.request.{request_id}"


def notify(help_request, kind: str) -> None:
    """Ping the owning teacher and everyone watching this request, after the DB commit."""
    if not enabled():
        return
    event = {"kind": kind, "request_id": help_request.pk, "status": help_request.status}
    groups = [teacher_group(help_request.activity.owner_id), request_group(help_request.pk)]
    transaction.on_commit(lambda: _send(groups, event))


def _send(groups, event) -> None:
    try:
        from asgiref.sync import async_to_sync
        from channels.layers import get_channel_layer

        layer = get_channel_layer()
        if layer is None:
            return
        for group in groups:
            async_to_sync(layer.group_send)(group, {"type": "help.event", "event": event})
    except Exception:  # a failed ping must never break the request; polling covers it
        log.exception("help: realtime publish failed")
