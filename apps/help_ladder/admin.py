from django.contrib import admin

from apps.accounts.admin_mixins import OwnerScopedAdminMixin

from .models import LevelHint


@admin.register(LevelHint)
class LevelHintAdmin(OwnerScopedAdminMixin, admin.ModelAdmin):
    owner_path = "level__activity__owner"
    scoped_foreign_keys = {"level": "activity__owner"}
    list_display = ("level", "updated_at")
    search_fields = ("level__name", "text")
