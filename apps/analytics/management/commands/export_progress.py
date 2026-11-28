import json

from django.core.management.base import BaseCommand

from apps.analytics.exports import progress_records


class Command(BaseCommand):
    help = "Write the per-student/level aggregates as JSON Lines (one record per line) for analysis."

    def add_arguments(self, parser):
        parser.add_argument("--activity", type=int, help="Only this activity id.")
        parser.add_argument("--attempts", action="store_true", help="Include each attempt (program, result, error, time).")

    def handle(self, activity=None, attempts=False, **_):
        for record in progress_records(activity_id=activity, include_attempts=attempts):
            self.stdout.write(json.dumps(record, ensure_ascii=False))
