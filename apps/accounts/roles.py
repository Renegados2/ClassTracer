"""Role -> Django group/permission wiring."""

from django.contrib.auth.models import Group, Permission

TEACHER_GROUP = "Teacher"

# Model-level permissions every teacher gets. Which *objects* they may touch is
# narrowed further by apps.accounts.permissions / admin_mixins.
TEACHER_PERMISSIONS = {
    ("accounts", "user"): ("view",),  # narrowed to their own students in UserAdmin
    ("activities", "activity"): ("add", "change", "delete", "view"),
    ("levels", "level"): ("add", "change", "delete", "view"),
    ("activities", "enrollment"): ("delete", "view"),
    ("analytics", "attempt"): ("view",),
    ("analytics", "levelprogress"): ("view",),
    ("help", "helprequest"): ("view",),
    ("help", "chatmessage"): ("view",),
}


def teacher_group() -> Group:
    group, _ = Group.objects.get_or_create(name=TEACHER_GROUP)
    return group


def sync_teacher_group_permissions(**_kwargs) -> None:
    """post_migrate handler: (re)attach TEACHER_PERMISSIONS to the Teacher group."""
    codenames = []
    for (app_label, model), actions in TEACHER_PERMISSIONS.items():
        codenames += [(app_label, f"{action}_{model}") for action in actions]
    perms = [
        perm
        for perm in Permission.objects.select_related("content_type").filter(
            codename__in=[codename for _, codename in codenames]
        )
        if (perm.content_type.app_label, perm.codename) in codenames
    ]
    teacher_group().permissions.set(perms)


def sync_role_groups(user) -> None:
    group = teacher_group()
    if user.is_teacher:
        user.groups.add(group)
    else:
        user.groups.remove(group)
