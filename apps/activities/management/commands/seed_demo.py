from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.accounts.models import User
from apps.activities.models import Activity, Enrollment
from apps.levels.models import Level
from apps.levels.schema import load_level_file

EXAMPLES = Path(settings.BASE_DIR) / "docs" / "examples" / "levels"


class Command(BaseCommand):
    help = "DEBUG only: create a demo teacher, student and activity from docs/examples/levels."

    def handle(self, **_):
        if not settings.DEBUG:
            raise CommandError("seed_demo only runs with DJANGO_DEBUG=True.")

        teacher = self._user("teacher", User.Role.TEACHER)
        student = self._user("student", User.Role.STUDENT)
        activity, _ = Activity.objects.get_or_create(owner=teacher, title="Demo: tapes and loops")
        Enrollment.objects.get_or_create(student=student, activity=activity)

        files = sorted(EXAMPLES.glob("*.json"))
        for order, path in enumerate(files, start=1):
            spec = load_level_file(path)
            is_test = path == files[-1]
            level = Level.objects.filter(activity=activity, name=spec.name).first() or Level(activity=activity)
            level.order, level.is_test = (0 if is_test else order), is_test
            level.apply_spec(spec)
            level.full_clean()
            level.save()

        self.stdout.write(self.style.SUCCESS(
            f"Demo ready. Log in as teacher / teacher or student / student. Join code: {activity.join_code}"
        ))

    def _user(self, username, role):
        user, created = User.objects.get_or_create(username=username, defaults={"role": role})
        if created:
            user.set_password(username)
            user.save()
        return user
