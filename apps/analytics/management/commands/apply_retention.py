from django.core.management.base import BaseCommand, CommandError

from apps.analytics.profiles import apply_retention


class Command(BaseCommand):
    help = (
        "Delete student learning profiles (StudentProfile + concept/level stats) not updated for "
        "STUDENT_PROFILE_RETENTION_DAYS days. Run it daily, e.g. from cron."
    )

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, help="Override STUDENT_PROFILE_RETENTION_DAYS.")
        parser.add_argument("--dry-run", action="store_true", help="Only report how many would be deleted.")

    def handle(self, *args, days=None, dry_run=False, **options):
        try:
            count = apply_retention(days, dry_run=dry_run)
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        verb = "Would delete" if dry_run else "Deleted"
        self.stdout.write(f"{verb} {count} student profile(s).")
