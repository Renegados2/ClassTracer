from django.contrib import admin

from apps.accounts.admin_mixins import OwnerScopedAdminMixin
from apps.levels.models import Level

from .models import Activity, Enrollment


class LevelInline(admin.TabularInline):
    """Read-only overview; levels are edited on their own page (their JSON needs the full form)."""

    model = Level
    fields = ("order", "name", "is_test")
    readonly_fields = fields
    extra = 0
    show_change_link = True
    ordering = ("is_test", "order")

    def has_add_permission(self, request, obj=None):
        return False


class EnrollmentInline(admin.TabularInline):
    model = Enrollment
    fields = ("student", "joined_at")
    readonly_fields = ("student", "joined_at")
    extra = 0

    def has_add_permission(self, request, obj=None):
        return False  # students join with the code


@admin.register(Activity)
class ActivityAdmin(OwnerScopedAdminMixin, admin.ModelAdmin):
    owner_path = "owner"
    list_display = ("title", "owner", "join_code", "created_at")
    list_filter = ("owner",)
    search_fields = ("title", "join_code")
    readonly_fields = ("join_code", "created_at", "updated_at")
    inlines = (LevelInline, EnrollmentInline)

    def get_fields(self, request, obj=None):
        fields = ["title", "description", "join_code", "created_at", "updated_at"]
        if request.user.is_superuser:
            fields.insert(0, "owner")
        return fields

    def get_list_filter(self, request):
        return self.list_filter if request.user.is_superuser else ()

    def save_model(self, request, obj, form, change):
        if not change and not request.user.is_superuser:
            obj.owner = request.user
        super().save_model(request, obj, form, change)


@admin.register(Enrollment)
class EnrollmentAdmin(OwnerScopedAdminMixin, admin.ModelAdmin):
    owner_path = "activity__owner"
    scoped_foreign_keys = {"activity": "owner"}
    list_display = ("student", "activity", "joined_at")
    list_filter = (("activity", admin.RelatedOnlyFieldListFilter),)
    search_fields = ("student__username", "activity__title")
