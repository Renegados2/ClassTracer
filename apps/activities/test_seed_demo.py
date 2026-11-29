from io import StringIO

from django.core.management import call_command
from django.test import TestCase, override_settings

from apps.accounts.models import User
from apps.activities import demo_data as D
from apps.activities.models import Activity
from apps.analytics.models import Attempt, LevelProgress
from apps.engine import interpreter
from apps.help.models import HelpRequest


@override_settings(DEBUG=True, AI_ENABLED=False)
class SeedDemoTests(TestCase):
    def seed(self):
        call_command("seed_demo", stdout=StringIO())

    def test_creates_users_activities_and_valid_levels(self):
        self.seed()
        self.assertEqual(User.objects.filter(role=User.Role.TEACHER).count(), len(D.TEACHERS))
        self.assertEqual(User.objects.filter(role=User.Role.STUDENT).count(), len(D.STUDENTS))
        self.assertTrue(User.objects.get(username="anna.vidal").check_password("anna.vidal"))
        for spec in D.ACTIVITIES:
            activity = Activity.objects.get(title=spec["title"])
            self.assertEqual(activity.owner.username, spec["owner"])
            self.assertEqual(activity.levels.count(), len(spec["levels"]))
            self.assertEqual(activity.levels.filter(is_test=True).count(), 1)
            self.assertEqual(activity.enrollments.count(), len(spec["students"]))
            for level in activity.levels.all():
                level.full_clean()  # schema + the solution really solves the level
                spec_ = level.spec()
                result = interpreter.run(level.solution, spec_.inputs, spec_.expected_outputs, allowed=spec_.allowed)
                self.assertEqual(result["status"], "passed", level.name)

    def test_play_history_is_realistic_and_not_duplicated(self):
        self.seed()
        attempts = Attempt.objects.count()
        self.assertGreater(attempts, 100)
        results = set(Attempt.objects.values_list("result", flat=True))
        self.assertTrue({"passed", "failed"} <= results)
        self.assertTrue(LevelProgress.objects.filter(solved=True).exists())
        self.assertTrue(LevelProgress.objects.filter(solved=False).exists())  # somebody is stuck
        self.assertEqual(HelpRequest.objects.filter(status=HelpRequest.Status.RESOLVED).count(), len(D.HELP_CHATS))
        self.assertEqual(HelpRequest.objects.filter(status=HelpRequest.Status.PENDING).count(), len(D.HELP_PENDING))
        help_rows = HelpRequest.objects.count()

        self.seed()  # idempotent
        self.assertEqual(Attempt.objects.count(), attempts)
        self.assertEqual(HelpRequest.objects.count(), help_rows)

    @override_settings(DEBUG=False)
    def test_refuses_without_debug(self):
        from django.core.management.base import CommandError

        with self.assertRaises(CommandError):
            self.seed()
