from django.apps import AppConfig
from django.db.models.signals import post_migrate


class AccountsConfig(AppConfig):
    name = "apps.accounts"

    def ready(self):
        from .roles import sync_teacher_group_permissions

        # No sender: runs after every app's migrations, so it sees permissions
        # created for apps listed after this one.
        post_migrate.connect(sync_teacher_group_permissions, dispatch_uid="accounts.sync_teacher_group")
