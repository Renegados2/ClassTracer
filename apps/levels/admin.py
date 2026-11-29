from django.contrib import admin

from apps.accounts.admin_mixins import OwnerScopedAdminMixin

from .models import Level


@admin.register(Level)
class LevelAdmin(OwnerScopedAdminMixin, admin.ModelAdmin):
    owner_path = "activity__owner"
    scoped_foreign_keys = {"activity": "owner"}
    list_display = ("name", "activity", "order", "is_test", "mode")
    list_filter = (("activity", admin.RelatedOnlyFieldListFilter), "is_test", "mode")
    search_fields = ("name", "activity__title")
    fieldsets = (
        (None, {"fields": ("activity", "order", "is_test", "name", "description")}),
        (
            "Game data (see docs/level-schema.md)",
            {"fields": ("inputs", "expected_outputs", "available_blocks", "solution")},
        ),
        ("Mode (see apps/levels/modes)", {"fields": ("mode", "mode_config")}),
    )
