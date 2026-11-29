import json
import uuid
from datetime import timedelta
from io import StringIO

from django.conf import settings
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.activities.models import Activity, Enrollment
from apps.engine.interpreter import run
from apps.levels.models import Level
from apps.levels.schema import validate_level
from apps.levels.tests import VALID
from contracts.ai import ProfileSummary
from contracts.diagnosis import Concept, ErrorType
from contracts.models import ConceptStats, LevelStats, StudentProfile

from .models import Attempt
from .profiles import apply_retention, diagnose, profile_summary
from .services import record_attempt

C = Concept


def node(id, type, params=None, args=None, **bodies):
    return {"id": id, "type": type, "params": params or {}, "args": args or {}, **bodies}


# One program that uses every concept; each error case blames one of its blocks by id.
PROGRAM = [
    node("loop", "while", args={"condition": node("has", "has_input", {"tape": 1})}, body=[
        node("set", "set", {"var": "x"}, {"value": node("math", "math", {"op": "//"}, {
            "left": node("read", "read", {"tape": 1}),
            "right": node("zero", "number", {"value": 0}),
        })}),
        node("if", "if", args={"condition": node("cmp", "compare", {"op": ">"}, {
            "left": node("var", "variable", {"var": "x"}),
            "right": node("one", "number", {"value": 1}),
        })}, body=[node("write", "write", {"tape": 1}, {"value": node("var2", "variable", {"var": "x"})})]),
    ]),
]
ALL = {C.LOOP, C.CONDITIONAL, C.OPERATOR, C.VARIABLE, C.SEQUENCE}
LOOSE_LOOP = {"start": {"x": 10, "y": 10}, "loose": [{"x": 200, "y": 90, "blocks": [node("l1", "while", body=[])]}]}

# ErrorType -> (status, engine error name, blamed block, program, layout, message, concepts expected)
CASES = {
    ErrorType.EMPTY_PROGRAM: ("empty_program", "EmptyProgram", None, [], None, "", {C.SEQUENCE}),
    ErrorType.UNCONNECTED_BLOCKS: ("empty_program", "EmptyProgram", None, [], LOOSE_LOOP, "", {C.LOOP}),
    ErrorType.INFINITE_LOOP: ("step_limit", "StepLimitExceeded", "loop", PROGRAM, None, "", {C.LOOP}),
    ErrorType.EMPTY_TAPE: ("error", "EmptyInputError", "read", PROGRAM, None, "", {C.SEQUENCE}),
    ErrorType.WRONG_OUTPUT: ("failed", None, "write", PROGRAM, None, "", {C.SEQUENCE}),
    ErrorType.RUNTIME_ERROR: ("error", "SomeNewError", "set", PROGRAM, None, "", {C.VARIABLE, C.SEQUENCE}),
    ErrorType.DIVISION_BY_ZERO: ("error", "ZeroDivisionError", "math", PROGRAM, None, "", {C.OPERATOR}),
    ErrorType.UNDEFINED_VARIABLE: ("error", "NameError", "var", PROGRAM, None, "", {C.VARIABLE}),
    ErrorType.TYPE_MISMATCH: ("error", "TypeError", "cmp", PROGRAM, None, "", {C.OPERATOR, C.CONDITIONAL}),
    ErrorType.BAD_VALUE: ("error", "ValueError", "set", PROGRAM, None, "", {C.VARIABLE, C.SEQUENCE}),
    ErrorType.NUMBER_TOO_BIG: ("error", "OverflowError", "math", PROGRAM, None, "", {C.OPERATOR}),
    ErrorType.OUTPUT_LIMIT: ("error", "OutputLimitError", "write", PROGRAM, None, "", {C.SEQUENCE}),
    ErrorType.MEMORY_LIMIT: ("error", "MemoryError", "loop", PROGRAM, None, "", {C.LOOP}),
    ErrorType.TIMEOUT: ("timeout", "TimeoutError", None, PROGRAM, None, "", ALL),  # no block: all concepts
    ErrorType.INVALID_PROGRAM: (
        "invalid_program", "InvalidProgram", "if", PROGRAM, None,
        "program[0].body[1]: block 'if' is not available in this level", {C.CONDITIONAL},
    ),
}


def engine_result(status, error_name=None, block=None, message="", steps=7):
    error = None if error_name is None else {"type": error_name, "message": message or "boom", "block": block}
    return {
        "success": status == "passed",
        "status": status,
        "steps": steps,
        "error": error,
        "failing_block": block,
        "tapes": {"inputs": [], "outputs": [{"name": "CT_OUTPUT_1", "actual": []}]},
    }


class ProfileTestCase(TestCase):
    def setUp(self):
        self.teacher = User.objects.create_user("teacher", password="pw", role=User.Role.TEACHER)
        self.activity = Activity.objects.create(owner=self.teacher, title="A")
        self.level = Level(activity=self.activity, order=1)
        self.level.apply_spec(validate_level(VALID))
        self.level.save()
        self.student = self.make_student("student")

    def make_student(self, name):
        student = User.objects.create_user(name, password="pw")
        Enrollment.objects.create(student=student, activity=self.activity)
        return student

    def record(self, student, result, program=PROGRAM, layout=None, time_spent_ms=1500):
        attempt, _, _ = record_attempt(
            student=student, level=self.level, program=program, result=result, layout=layout, time_spent_ms=time_spent_ms
        )
        return attempt

    def concept_stats(self, student):
        return {s.concept: s for s in ConceptStats.objects.filter(profile__student=student)}


class SuccessTests(ProfileTestCase):
    def test_passing_run_counts_a_success_for_every_concept_it_uses(self):
        result = run(VALID["solution"], [[1, 2, 3]], [[2, 4, 6]])
        self.assertEqual(result["status"], "passed")
        self.record(self.student, result, program=VALID["solution"])
        self.record(self.student, result, program=VALID["solution"], time_spent_ms=500)

        stats = self.concept_stats(self.student)
        # while -> loop, has_input -> conditional, math -> operator, write/read/number -> sequence
        self.assertEqual(set(stats), {"loop", "conditional", "operator", "sequence"})
        for s in stats.values():
            self.assertEqual((s.attempts, s.successes, s.error_counts), (2, 2, {}))
        level = LevelStats.objects.get(profile__student=self.student, level=self.level)
        self.assertEqual((level.attempts, level.time_spent_ms, level.hints_used), (2, 2000, 0))
        self.assertIsNone(diagnose(Attempt.objects.first()).error_type)

    def test_successes_and_errors_accumulate_on_the_same_concept(self):
        self.record(self.student, engine_result("error", "ZeroDivisionError", "math"))
        self.record(self.student, engine_result("passed"))
        operator = self.concept_stats(self.student)["operator"]
        self.assertEqual((operator.attempts, operator.successes, operator.error_counts), (2, 1, {"division_by_zero": 1}))

    def test_real_run_through_the_game_endpoint_updates_the_profile(self):
        self.client.force_login(self.student)
        program = [node("w", "write", {"tape": 1}, {"value": node("r", "read", {"tape": 1})})] * 4
        with override_settings(ENGINE_SANDBOX={**settings.ENGINE_SANDBOX, "ENABLED": False}):
            data = self.client.post(
                reverse("levels:run", args=[self.level.pk]), json.dumps({"program": program}), content_type="application/json"
            ).json()
        self.assertEqual(data["error"]["type"], "EmptyInputError")
        attempt = Attempt.objects.get()
        self.assertEqual(attempt.failing_block, "r")
        self.assertEqual(self.concept_stats(self.student)["sequence"].error_counts, {"empty_tape": 1})

    def test_resaving_an_attempt_does_not_count_twice(self):
        attempt = self.record(self.student, engine_result("passed"))
        attempt.save()
        self.assertEqual(LevelStats.objects.get(profile__student=self.student).attempts, 1)


class ErrorTypeTests(ProfileTestCase):
    def test_cases_cover_every_error_type(self):
        self.assertEqual(set(CASES), set(ErrorType))

    def test_each_error_type_is_counted_on_the_blamed_concepts(self):
        for i, (error_type, case) in enumerate(CASES.items()):
            status, error_name, block, program, layout, message, expected = case
            with self.subTest(error_type=error_type.value):
                student = self.make_student(f"s{i}")
                attempt = self.record(student, engine_result(status, error_name, block, message), program, layout)

                diagnosis = diagnose(attempt)
                self.assertEqual(diagnosis.error_type, error_type)
                self.assertEqual(set(diagnosis.concepts), expected)
                stats = self.concept_stats(student)
                self.assertEqual(set(stats), {c.value for c in expected})
                for s in stats.values():
                    self.assertEqual((s.attempts, s.successes, s.error_counts), (1, 0, {error_type.value: 1}))
                self.assertEqual(LevelStats.objects.get(profile__student=student).attempts, 1)

    def test_empty_slot_counts_as_unconnected_blocks(self):
        result = engine_result("invalid_program", "InvalidProgram", "write", "program[0].args.value: the 'value' slot of block 'write' is empty")
        attempt = self.record(self.student, result)
        self.assertEqual(diagnose(attempt).error_type, ErrorType.UNCONNECTED_BLOCKS)
        self.assertEqual(self.concept_stats(self.student)["sequence"].error_counts, {"unconnected_blocks": 1})

    def test_malformed_stored_program_does_not_break_the_signal(self):
        program = [{"type": "while", "body": "nope", "args": [1]}, "junk", {"type": "unknown"}]
        self.record(self.student, engine_result("invalid_program", "InvalidProgram", None, "bad"), program)
        self.assertEqual(self.concept_stats(self.student)["loop"].error_counts, {"invalid_program": 1})


class ProfileSummaryTests(ProfileTestCase):
    def test_shape_is_the_contract_and_pseudonymous(self):
        self.record(self.student, engine_result("error", "ZeroDivisionError", "math"))
        self.record(self.student, engine_result("passed"))
        summary = profile_summary(self.student.pk, level_id=self.level.pk)

        self.assertEqual(set(summary), set(ProfileSummary.__annotations__))
        profile = StudentProfile.objects.get(student=self.student)
        self.assertEqual(summary["pseudonym"], str(profile.pseudonym))
        uuid.UUID(summary["pseudonym"])
        self.assertEqual(summary["concepts"]["operator"], {"attempts": 2, "successes": 1, "errors": {"division_by_zero": 1}})
        self.assertEqual(summary["level"], {"attempts": 2, "time_spent_ms": 3000, "hints_used": 0})
        self.assertLessEqual(len(summary["concepts"]), len(Concept))

        text = json.dumps(summary)  # JSON-safe, and nothing that identifies the student
        for secret in (self.student.username, f'"{self.student.pk}"', "student_id", "username", "email"):
            self.assertNotIn(secret, text)

    def test_level_is_optional_and_zero_when_not_played(self):
        self.record(self.student, engine_result("passed"))
        self.assertIsNone(profile_summary(self.student.pk)["level"])
        other = Level(activity=self.activity, order=2)
        other.apply_spec(validate_level(VALID))
        other.save()
        self.assertEqual(profile_summary(self.student.pk, other.pk)["level"], {"attempts": 0, "time_spent_ms": 0, "hints_used": 0})

    def test_no_profile_yet(self):
        self.assertIsNone(profile_summary(self.student.pk))


class RetentionTests(ProfileTestCase):
    def setUp(self):
        super().setUp()
        self.other = self.make_student("other")
        self.record(self.student, engine_result("error", "NameError", "var"))
        self.record(self.other, engine_result("passed"))
        StudentProfile.objects.filter(student=self.student).update(updated_at=timezone.now() - timedelta(days=40))

    def test_deletes_profiles_older_than_the_limit_with_their_stats(self):
        self.assertEqual(apply_retention(30), 1)
        self.assertFalse(StudentProfile.objects.filter(student=self.student).exists())
        self.assertFalse(ConceptStats.objects.filter(profile__student=self.student).exists())
        self.assertFalse(LevelStats.objects.filter(profile__student=self.student).exists())
        self.assertTrue(StudentProfile.objects.filter(student=self.other).exists())
        self.assertEqual(Attempt.objects.count(), 2)  # attempts are kept: unlocking is built from them

    def test_keeps_profiles_inside_the_limit_and_dry_run_deletes_nothing(self):
        self.assertEqual(apply_retention(50), 0)
        self.assertEqual(apply_retention(30, dry_run=True), 1)
        self.assertEqual(StudentProfile.objects.count(), 2)

    @override_settings(STUDENT_PROFILE_RETENTION_DAYS=10)
    def test_default_comes_from_settings_and_the_command(self):
        out = StringIO()
        call_command("apply_retention", "--dry-run", stdout=out)
        self.assertIn("Would delete 1", out.getvalue())
        call_command("apply_retention", stdout=out)
        self.assertIn("Deleted 1", out.getvalue())
        self.assertEqual(StudentProfile.objects.count(), 1)

    def test_new_activity_keeps_a_profile(self):
        self.record(self.student, engine_result("passed"))  # touches updated_at
        self.assertEqual(apply_retention(30), 0)

    def test_deleted_profile_restarts_with_a_new_pseudonym(self):
        old = StudentProfile.objects.get(student=self.student).pseudonym
        apply_retention(30)
        self.record(self.student, engine_result("passed"))
        self.assertNotEqual(StudentProfile.objects.get(student=self.student).pseudonym, old)

    def test_rejects_less_than_a_day(self):
        with self.assertRaises(ValueError):
            apply_retention(0)
