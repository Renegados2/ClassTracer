from django.contrib import admin

from apps.accounts.admin_mixins import OwnerScopedAdminMixin

from .models import ChatMessage, HelpRequest


class ChatMessageInline(admin.TabularInline):
    model = ChatMessage
    fields = ("created_at", "author", "body")
    readonly_fields = fields
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(HelpRequest)
class HelpRequestAdmin(OwnerScopedAdminMixin, admin.ModelAdmin):
    owner_path = "activity__owner"
    list_display = ("created_at", "student", "activity", "level", "status", "started_at", "resolved_at")
    list_filter = ("status", ("activity", admin.RelatedOnlyFieldListFilter))
    search_fields = ("student__username", "level__name")
    readonly_fields = [f.name for f in HelpRequest._meta.fields if f.name != "id"]
    inlines = [ChatMessageInline]
    date_hierarchy = "created_at"

    def has_add_permission(self, request):
        return False  # created by students from the game screen

    def has_change_permission(self, request, obj=None):
        return False  # history; use the chat to act on it
