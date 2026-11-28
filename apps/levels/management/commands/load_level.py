from django.core.management.base import BaseCommand, CommandError
from django.db.models import Max

from apps.activities.models import Activity
from apps.levels.models import Level
from apps.levels.schema import LevelSchemaError, load_level_file


class Command(BaseCommand):
    help = "Validate a level JSON file (docs/level-schema.md) and add it to an activity."

    def add_arguments(self, parser):
        parser.add_argument("activity_id", type=int)
        parser.add_argument("path")
        parser.add_argument("--order", type=int, help="Position in the activity (default: last).")
        parser.add_argument("--test", action="store_true", help="Make this the activity's Test.")
        parser.add_argument("--check", action="store_true", help="Only validate; don't save.")

    def handle(self, activity_id, path, order=None, test=False, check=False, **_):
        try:
            spec = load_level_file(path)
        except LevelSchemaError as exc:
            raise CommandError(str(exc)) from exc
        if check:
            self.stdout.write(self.style.SUCCESS(f"{path}: valid level {spec.name!r}"))
            return

        try:
            activity = Activity.objects.get(pk=activity_id)
        except Activity.DoesNotExist:
            raise CommandError(f"No activity with id {activity_id}.") from None
        if order is None:
            order = (activity.levels.filter(is_test=False).aggregate(m=Max("order"))["m"] or 0) + 1
        level = Level(activity=activity, order=order, is_test=test)
        level.apply_spec(spec)
        level.full_clean()
        level.save()
        self.stdout.write(self.style.SUCCESS(f"Added level #{level.pk} {level.name!r} to {activity.title!r}."))
