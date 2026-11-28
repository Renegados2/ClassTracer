from django.core.management.base import BaseCommand
from django.db import transaction

from apps.accounts.models import User
from apps.analytics.models import Attempt, LevelProgress
from apps.analytics.services import refresh_progress
from apps.levels.models import Level


class Command(BaseCommand):
    help = "Recompute every LevelProgress row from the Attempt log."

    @transaction.atomic
    def handle(self, **_):
        pairs = set(Attempt.objects.values_list("student_id", "level_id").distinct())
        LevelProgress.objects.all().delete()
        students = User.objects.in_bulk({s for s, _ in pairs})
        levels = Level.objects.select_related("activity").in_bulk({lvl for _, lvl in pairs})
        for student_id, level_id in sorted(pairs):
            refresh_progress(students[student_id], levels[level_id])
        self.stdout.write(self.style.SUCCESS(f"Rebuilt {len(pairs)} progress rows."))
