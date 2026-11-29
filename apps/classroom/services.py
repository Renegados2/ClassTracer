"""Class tool rules: grouping, group edits, announcements, help-chat history.

Views call these. Callers check that the user owns the activity (or, for the student feed,
can view it); functions here check that the objects belong together.
"""

from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.utils import timezone

from apps.activities.models import Enrollment
from apps.help.models import HelpRequest
from contracts.models import ConceptStats

from . import realtime
from .grouping import ConceptRow, Difficulty, bucket_name, difficulty, group_students
from .models import Announcement, ClassGroup, GroupMember


class ClassroomError(ValueError):
    """A request that breaks a rule; the message is safe to show the teacher."""


def enrolled_students(activity) -> list:
    return [e.student for e in Enrollment.objects.filter(activity=activity).select_related("student").order_by("student__username")]


# --- grouping -----------------------------------------------------------------------------


def class_difficulties(activity) -> dict[int, Difficulty]:
    """{student id: Difficulty} for every enrolled student, from their StudentProfile."""
    ids = list(Enrollment.objects.filter(activity=activity).values_list("student_id", flat=True))
    rows: dict[int, list[ConceptRow]] = {i: [] for i in ids}
    stats = ConceptStats.objects.filter(profile__student_id__in=ids).values(
        "profile__student_id", "concept", "attempts", "successes", "error_counts"
    )
    for s in stats:
        rows[s["profile__student_id"]].append(ConceptRow(s["concept"], s["attempts"], s["successes"], s["error_counts"] or {}))
    return {i: difficulty(r) for i, r in rows.items()}


@transaction.atomic
def suggest_groups(activity) -> list[ClassGroup]:
    """Replace the activity's groups with suggested ones. Past announcements are kept."""
    ClassGroup.objects.filter(activity=activity).delete()
    groups = []
    for bucket, student_ids in group_students(class_difficulties(activity)):
        group = ClassGroup.objects.create(activity=activity, name=bucket_name(bucket), key=bucket)
        GroupMember.objects.bulk_create(GroupMember(group=group, activity=activity, student_id=i) for i in student_ids)
        groups.append(group)
    return groups


def _clean_name(name) -> str:
    name = " ".join(str(name or "").split())
    if not name:
        raise ClassroomError("A group needs a name.")
    if len(name) > ClassGroup.MAX_NAME:
        raise ClassroomError(f"Group names are at most {ClassGroup.MAX_NAME} characters.")
    return name


def create_group(activity, name) -> ClassGroup:
    try:
        with transaction.atomic():
            return ClassGroup.objects.create(activity=activity, name=_clean_name(name))
    except IntegrityError:
        raise ClassroomError("There is already a group with that name.") from None


def rename_group(group, name) -> ClassGroup:
    group.name = _clean_name(name)
    try:
        with transaction.atomic():
            group.save(update_fields=["name"])
    except IntegrityError:
        raise ClassroomError("There is already a group with that name.") from None
    return group


def delete_group(group) -> None:
    group.delete()  # members become ungrouped; announcements sent to it reach nobody


@transaction.atomic
def move_student(activity, student_id: int, group: ClassGroup | None) -> None:
    """Put an enrolled student in `group` (None: no group)."""
    if not Enrollment.objects.filter(activity=activity, student_id=student_id).exists():
        raise ClassroomError("That student is not in this activity.")
    if group is not None and group.activity_id != activity.pk:
        raise ClassroomError("That group belongs to another activity.")
    GroupMember.objects.filter(activity=activity, student_id=student_id).delete()
    if group is not None:
        GroupMember.objects.create(group=group, activity=activity, student_id=student_id)


# --- announcements ------------------------------------------------------------------------


def post_announcement(author, activity, body, group: ClassGroup | None = None) -> Announcement:
    body = str(body or "").strip()
    if not body:
        raise ClassroomError("Write a message first.")
    if len(body) > Announcement.MAX_LENGTH:
        raise ClassroomError(f"Announcements are at most {Announcement.MAX_LENGTH} characters.")
    if group is not None and group.activity_id != activity.pk:
        raise ClassroomError("That group belongs to another activity.")
    with transaction.atomic():
        announcement = Announcement.objects.create(
            activity=activity, author=author, body=body,
            to_group=group is not None, group=group, group_name=group.name if group else "",
        )
        realtime.notify(activity.pk)
    return announcement


def delete_announcement(announcement) -> None:
    with transaction.atomic():
        activity_id = announcement.activity_id
        announcement.delete()
        realtime.notify(activity_id)  # banners drop it on refetch


def recent(queryset):
    return queryset.filter(created_at__gte=timezone.now() - timedelta(hours=settings.CLASSROOM_ANNOUNCEMENT_HOURS))


def announcements_for(user, activity, limit: int = 5) -> list[Announcement]:
    """Recent announcements this user should see: the whole class's, plus their own group's.

    The owning teacher sees all of them.
    """
    qs = recent(Announcement.objects.filter(activity=activity))
    if activity.owner_id != user.pk and not user.is_superuser:
        group_ids = GroupMember.objects.filter(activity=activity, student=user).values("group_id")
        qs = qs.filter(Q(to_group=False) | Q(to_group=True, group_id__in=group_ids))
    return list(qs.select_related("author")[:limit])


def serialize_announcement(a: Announcement) -> dict:
    return {
        "id": a.pk,
        "body": a.body,
        "author": a.author.get_full_name() or a.author.get_username(),
        "audience": "group" if a.to_group else "class",
        "group": a.group_name or None,
        "created_at": a.created_at.isoformat(),
    }


# --- help chat history (teacher <-> student only; DUM-E chats are never stored) -----------


def help_history(activity, *, student_id: int | None = None, limit: int = 200):
    qs = HelpRequest.objects.filter(activity=activity).select_related("student", "level").annotate(message_count=Count("messages"))
    if student_id is not None:
        qs = qs.filter(student_id=student_id)
    return qs.order_by("-created_at", "-pk")[:limit]
