"""Announcement pings over the help channel (/ws/help/). A ping only says "refetch".

Students subscribe with {"announcements": <activity id>} (see apps/help/consumers.py). The
event carries no message text: the banner refetches over HTTP, where audiences are checked,
so a group announcement pings the whole class but only the group sees it.
"""

from django.db import transaction

from apps.accounts.permissions import can_view_activity
from apps.help import realtime as help_realtime


def activity_group(activity_id: int) -> str:
    return f"classroom.activity.{activity_id}"


def may_follow_activity(user, activity_id: int) -> bool:
    from apps.activities.models import Activity

    activity = Activity.objects.filter(pk=activity_id).first()
    return bool(activity and can_view_activity(user, activity))


def notify(activity_id: int, kind: str = "announcement") -> None:
    """Ping everyone following the activity, after the DB commit. No-op without Channels."""
    if not help_realtime.enabled():
        return
    event = {"kind": kind, "activity_id": activity_id}
    transaction.on_commit(lambda: help_realtime._send([activity_group(activity_id)], event))
