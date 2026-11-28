from django.contrib import admin

from apps.accounts.admin_mixins import OwnerScopedAdminMixin

from .models import Attempt, LevelProgress


@admin.register(Attempt)
class AttemptAdmin(OwnerScopedAdminMixin, admin.ModelAdmin):
    owner_path = "level__activity__owner"
    list_display = ("created_at", "student", "level", "try_number", "result", "error_type", "view", "steps", "time_spent_ms")
    list_filter = ("result", "view", ("level__activity", admin.RelatedOnlyFieldListFilter))
    search_fields = ("student__username", "level__name", "error_type")
    readonly_fields = [f.name for f in Attempt._meta.fields if f.name != "id"]
    date_hierarchy = "created_at"

    def has_add_permission(self, request):
        return False  # attempts are created by the game

    def has_change_permission(self, request, obj=None):
        return False  # read-only history


@admin.register(LevelProgress)
class LevelProgressAdmin(OwnerScopedAdminMixin, admin.ModelAdmin):
    owner_path = "activity__owner"
    list_display = ("student", "level", "activity", "solved", "tries", "tries_to_solve", "time_spent_ms", "last_result", "last_attempt_at")
    list_filter = ("solved", ("activity", admin.RelatedOnlyFieldListFilter))
    search_fields = ("student__username", "level__name")
    readonly_fields = [f.name for f in LevelProgress._meta.fields if f.name != "id"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
