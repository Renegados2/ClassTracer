"""Teacher class tools (HTML) and the students' announcement feed (JSON).

Teacher pages need the owning teacher (can_edit_activity); anyone else gets a 404.
The feed needs can_view_activity (owner or enrolled student).
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.permissions import can_edit_activity, can_view_activity
from apps.activities.models import Activity
from apps.help.models import HelpRequest

from . import services
from .grouping import CONCEPT_LABELS, MIN_ATTEMPTS
from .models import Announcement, ClassGroup, GroupMember
from .services import ClassroomError


def _own_activity(request, pk) -> Activity:
    activity = get_object_or_404(Activity, pk=pk)
    if not can_edit_activity(request.user, activity):
        raise Http404
    return activity


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _group(activity, group_id) -> ClassGroup | None:
    """The activity's group with that id; None for "" (no group); 404 for anything else."""
    if group_id in (None, ""):
        return None
    return get_object_or_404(ClassGroup, pk=_int(group_id) or 0, activity=activity)


def _back(activity):
    return redirect("classroom:tools", pk=activity.pk)


def _run(request, action, success: str | None = None) -> None:
    try:
        action()
    except ClassroomError as exc:
        messages.error(request, str(exc))
    else:
        if success:
            messages.success(request, success)


@login_required
def tools(request, pk):
    activity = _own_activity(request, pk)
    students = services.enrolled_students(activity)
    difficulties = services.class_difficulties(activity)
    membership = dict(GroupMember.objects.filter(activity=activity).values_list("student_id", "group_id"))
    groups = list(ClassGroup.objects.filter(activity=activity))
    rows = []
    for student in students:
        diff = difficulties.get(student.pk)
        rows.append({
            "student": student,
            "group_id": membership.get(student.pk),
            "stuck": CONCEPT_LABELS.get(diff.stuck_concept) if diff and diff.stuck_concept else None,
            "top_error": diff.top_error.value if diff and diff.top_error else None,
            "failure_rate": round(diff.failure_rate * 100) if diff and diff.stuck_concept else None,
        })
    sizes = {g.pk: 0 for g in groups}
    for gid in membership.values():
        sizes[gid] = sizes.get(gid, 0) + 1
    context = {
        "activity": activity,
        "groups": [{"group": g, "size": sizes.get(g.pk, 0)} for g in groups],
        "rows": rows,
        "announcements": services.recent(Announcement.objects.filter(activity=activity))[:20],
        "max_announcement": Announcement.MAX_LENGTH,
        "max_group_name": ClassGroup.MAX_NAME,
        "min_attempts": MIN_ATTEMPTS,
    }
    return render(request, "classroom/tools.html", context)


@require_POST
@login_required
def suggest(request, pk):
    activity = _own_activity(request, pk)
    groups = services.suggest_groups(activity)
    messages.success(request, f"Suggested {len(groups)} group(s) from the students' progress. Rename or adjust them below.")
    return _back(activity)


@require_POST
@login_required
def group_create(request, pk):
    activity = _own_activity(request, pk)
    _run(request, lambda: services.create_group(activity, request.POST.get("name")), "Group created.")
    return _back(activity)


@require_POST
@login_required
def group_rename(request, pk, group_pk):
    activity = _own_activity(request, pk)
    group = _group(activity, group_pk)
    _run(request, lambda: services.rename_group(group, request.POST.get("name")), "Group renamed.")
    return _back(activity)


@require_POST
@login_required
def group_delete(request, pk, group_pk):
    activity = _own_activity(request, pk)
    services.delete_group(_group(activity, group_pk))
    messages.success(request, "Group deleted. Its students are now ungrouped.")
    return _back(activity)


@require_POST
@login_required
def member_move(request, pk):
    activity = _own_activity(request, pk)
    student_id = _int(request.POST.get("student"))
    group = _group(activity, request.POST.get("group"))
    _run(request, lambda: services.move_student(activity, student_id, group), "Student moved.")
    return _back(activity)


@require_POST
@login_required
def announce(request, pk):
    activity = _own_activity(request, pk)
    group = _group(activity, request.POST.get("group"))
    _run(request, lambda: services.post_announcement(request.user, activity, request.POST.get("body"), group), "Announcement sent.")
    return _back(activity)


@require_POST
@login_required
def announcement_delete(request, pk, announcement_pk):
    activity = _own_activity(request, pk)
    services.delete_announcement(get_object_or_404(Announcement, pk=announcement_pk, activity=activity))
    messages.success(request, "Announcement removed.")
    return _back(activity)


@login_required
def help_history(request, pk):
    activity = _own_activity(request, pk)
    student_id = _int(request.GET.get("student"))
    context = {
        "activity": activity,
        "requests": services.help_history(activity, student_id=student_id),
        "students": services.enrolled_students(activity),
        "student_id": student_id,
    }
    return render(request, "classroom/help_history.html", context)


@login_required
def help_chat(request, pk, request_pk):
    activity = _own_activity(request, pk)
    help_request = get_object_or_404(HelpRequest.objects.select_related("student", "level"), pk=request_pk, activity=activity)
    chat = help_request.messages.select_related("author")
    return render(request, "classroom/help_chat.html", {"activity": activity, "help_request": help_request, "chat": chat})


@require_GET
@login_required
def feed(request, pk):
    activity = get_object_or_404(Activity, pk=pk)
    if not can_view_activity(request.user, activity):
        raise Http404
    items = services.announcements_for(request.user, activity)
    return JsonResponse({"announcements": [services.serialize_announcement(a) for a in items]})
