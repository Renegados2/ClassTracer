"""Keep StudentProfile stats in step with Attempts (connected in AnalyticsConfig.ready)."""

from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import Attempt
from .profiles import update_profile


@receiver(post_save, sender=Attempt, dispatch_uid="analytics.attempt_updates_profile")
def attempt_updates_profile(sender, instance, created, raw=False, **kwargs):
    # Only new runs count; re-saving an attempt or loading fixtures must not count twice.
    if created and not raw:
        update_profile(instance)
