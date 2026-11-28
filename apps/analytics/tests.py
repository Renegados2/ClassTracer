import json
from io import StringIO

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase

from apps.accounts.models import User
from apps.activities.models import Activity, Enrollment
from apps.engine.interpreter import run
from apps.levels.models import Level
from apps.levels.schema import validate_level

from .exports import progress_records
from .models import Attempt, LevelProgress
from .services import is_unlocked, next_level, record_attempt, unlocked_level_ids

LEVEL = {"name": "Say 1", "expected_outputs": {"CT_OUTPUT_1": [1]}, "blocks": [{"type": "write"}, {"type": "number"}]}


def write(value):
    return [{"id": "w", "type": "write", "params": {"tape": 1}, "args": {"value": {"type": "number", "params": {"value": value}}}}]


GOOD, WRONG = write(1), write(2)
CRASH = [{"id": "w", "type": "write", "params": {"tape": 1}, "args": {"value": {"type": "math", "params": {"op": "//"}, "args": {
    "left": {"type": "number", "params": {"value": 1}}, "right": {"type": "number", "params": {"value": 0}}}}}}]


def make_level(activity, order, name=None, is_test=False):
    level = Level(activity=activity, order=order, is_test=is_test)
    level.apply_spec(validate_level({**LEVEL, "name": name or f"L{order}"}))
    level.save()
    return level


class Fixture(TestCase):
    def setUp(self):
        self.teacher = User.objects.create_user("t", password="pw", role=User.Role.TEACHER)
        self.student = User.objects.create_user("s", password="pw")
        self.activity = Activity.objects.create(owner=self.teacher, title="A")
        Enrollment.objects.create(student=self.student, activity=self.activity)
        self.l1 = make_level(self.activity, 1)
        self.l2 = make_level(self.activity, 2)
        self.test = make_level(self.activity, 0, "Final", is_test=True)

    def attempt(self, level, program, ms=1000, view="blocks", code=""):
        result = run(program, [], [[1]])
        return record_attempt(student=self.student, level=level, program=program, result=result, time_spent_ms=ms, view=view, code=code)


class AttemptLogTests(Fixture):
    def test_every_attempt_is_logged_with_try_number_and_error_type(self):
        a1, _, _ = self.attempt(self.l1, WRONG, ms=5000)
        a2, _, _ = self.attempt(self.l1, CRASH, ms=3000, view="code", code="CT_OUTPUT_1.append(1 // 0)")
        a3, _, _ = self.attempt(self.l1, GOOD, ms=2000)
        self.assertEqual([a1.try_number, a2.try_number, a3.try_number], [1, 2, 3])
        self.assertEqual([a1.result, a2.result, a3.result], ["failed", "error", "passed"])
        self.assertEqual(a2.error_type, "ZeroDivisionError")
        self.assertEqual(a2.view, "code")
        self.assertEqual(a2.code, "CT_OUTPUT_1.append(1 // 0)")
        self.assertEqual(a1.error_type, "")

    def test_time_is_clamped(self):
        a, _, _ = self.attempt(self.l1, GOOD, ms=-5)
        self.assertEqual(a.time_spent_ms, 0)
        a, _, _ = self.attempt(self.l1, GOOD, ms=10**12)
        self.assertEqual(a.time_spent_ms, 6 * 60 * 60 * 1000)

    def test_attempt_requires_enrollment(self):
        other = User.objects.create_user("o", password="pw")
        attempt = Attempt(student=other, level=self.l1, program=GOOD, result="passed")
        with self.assertRaisesMessage(ValidationError, "not enrolled"):
            attempt.full_clean()


class AggregateTests(Fixture):
    def test_progress_aggregates_attempts(self):
        self.attempt(self.l1, WRONG, ms=5000)
        self.attempt(self.l1, CRASH, ms=3000, view="code")
        self.attempt(self.l1, GOOD, ms=2000)
        _, progress, _ = self.attempt(self.l1, WRONG, ms=1000)  # after solving
        self.assertEqual(progress.tries, 4)
        self.assertTrue(progress.solved)
        self.assertEqual(progress.tries_to_solve, 3)
        self.assertEqual(progress.time_to_solve_ms, 10_000)
        self.assertEqual(progress.time_spent_ms, 11_000)
        self.assertEqual(progress.result_counts, {"failed": 2, "error": 1, "passed": 1})
        self.assertEqual(progress.error_counts, {"ZeroDivisionError": 1})
        self.assertEqual(progress.view_counts, {"blocks": 3, "code": 1})
        self.assertEqual(progress.last_result, "failed")
        self.assertEqual(progress.best_steps, 2)

    def test_record_for_ai_is_flat_json(self):
        self.attempt(self.l1, CRASH)
        record = LevelProgress.objects.get().as_record()
        json.dumps(record)  # serialisable
        self.assertEqual(record["level"], "L1")
        self.assertFalse(record["solved"])
        self.assertEqual(record["error_counts"], {"ZeroDivisionError": 1})

    def test_export_includes_attempts(self):
        self.attempt(self.l1, WRONG)
        self.attempt(self.l1, GOOD)
        records = list(progress_records(activity_id=self.activity.pk, include_attempts=True))
        self.assertEqual(len(records), 1)
        self.assertEqual([a["result"] for a in records[0]["attempts"]], ["failed", "passed"])
        out = StringIO()
        call_command("export_progress", "--activity", str(self.activity.pk), stdout=out)
        self.assertEqual(json.loads(out.getvalue().splitlines()[0])["tries"], 2)

    def test_rebuild_progress(self):
        self.attempt(self.l1, WRONG)
        self.attempt(self.l1, GOOD)
        LevelProgress.objects.update(tries=99, solved=False)
        call_command("rebuild_progress", stdout=StringIO())
        progress = LevelProgress.objects.get()
        self.assertEqual((progress.tries, progress.solved), (2, True))


class UnlockTests(Fixture):
    def test_levels_unlock_in_order(self):
        self.assertEqual(unlocked_level_ids(self.student, self.activity), {self.l1.pk})
        _, _, newly = self.attempt(self.l1, WRONG)
        self.assertEqual(newly, set())
        _, _, newly = self.attempt(self.l1, GOOD)
        self.assertEqual(newly, {self.l2.pk})
        _, _, newly = self.attempt(self.l2, GOOD)
        self.assertEqual(newly, {self.test.pk})  # the Test comes last

    def test_next_level(self):
        self.assertEqual(next_level(self.l1), self.l2)
        self.assertEqual(next_level(self.l2), self.test)
        self.assertIsNone(next_level(self.test))

    def test_teachers_see_everything(self):
        self.assertTrue(is_unlocked(self.teacher, self.test))
        self.assertFalse(is_unlocked(self.student, self.test))

    def test_solved_levels_stay_open_after_reordering(self):
        self.attempt(self.l1, GOOD)
        self.attempt(self.l2, GOOD)
        Level.objects.filter(pk=self.l1.pk).update(order=5)  # l2 is now first
        self.assertIn(self.l1.pk, unlocked_level_ids(self.student, self.activity))
