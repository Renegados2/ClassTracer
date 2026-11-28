"""Admin helpers that scope objects to the teacher who owns them."""

from __future__ import annotations


def _follow(obj, path: str):
    for part in path.split("__"):
        obj = getattr(obj, part, None)  # unset FKs raise a subclass of AttributeError
        if obj is None:
            return None
    return obj


class OwnerScopedAdminMixin:
    """Restrict a ModelAdmin to objects owned by the requesting teacher.

    owner_path: lookup from the model to its owning user, e.g. "level__activity__owner".
    scoped_foreign_keys: {fk_field_name: owner lookup on the related model}, used to
        limit dropdowns, e.g. {"activity": "owner"}.
    Superusers are not restricted.
    """

    owner_path = "owner"
    scoped_foreign_keys: dict[str, str] = {}

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        if request.user.is_superuser:
            return qs
        return qs.filter(**{self.owner_path: request.user})

    def is_owner(self, request, obj) -> bool:
        if obj is None or request.user.is_superuser:
            return True
        owner = _follow(obj, self.owner_path)
        return owner is not None and owner.pk == request.user.pk

    def has_view_permission(self, request, obj=None):
        return super().has_view_permission(request, obj) and self.is_owner(request, obj)

    def has_change_permission(self, request, obj=None):
        return super().has_change_permission(request, obj) and self.is_owner(request, obj)

    def has_delete_permission(self, request, obj=None):
        return super().has_delete_permission(request, obj) and self.is_owner(request, obj)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        lookup = self.scoped_foreign_keys.get(db_field.name)
        if lookup and not request.user.is_superuser:
            kwargs["queryset"] = db_field.related_model._default_manager.filter(**{lookup: request.user})
        return super().formfield_for_foreignkey(db_field, request, **kwargs)
