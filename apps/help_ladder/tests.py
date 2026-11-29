import re
from unittest import mock

from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import User
from apps.activities.models import Activity, Enrollment
from apps.analytics.models import Attempt, LevelProgress
from apps.analytics.services import record_attempt
from apps.engine.interpreter import run
from apps.levels.models import Level
from apps.levels.schema import validate_level
from apps.tutor import ai_service
from contracts.diagnosis import ErrorType
from contracts.models import LevelStats

from . import messages, services
from .models import LevelHint

LEVEL = {
    "name": "L",
    "expected_outputs": {"CT_OUTPUT_1": [1]},
    "blocks": [{"type": "write"}, {"type": "number"}, {"type": "math", "label": "calc"}],
}


def num(v):
    return {"type": "number", "params": {"value": v}}


def write(value, id="w1"):
    return {"id": id, "type": "write", "params": {"tape": 1}, "args": {"value": value}}


PROGRAMS = {
    "pass": [write(num(1))],
    "wrong": [write(num(2))],  # wrong_output
    "div": [write({"id": "m1", "type": "math", "params": {"op": "//"}, "args": {"left": num(1), "right": num(0)}})],
    "empty": [],  # empty_program
}


class Fixture:
    def setUp(self):
        self.teacher = User.objects.create_user("alice", password="pw", role=User.Role.TEACHER)
        self.other_teacher = User.objects.create_user("bob", password="pw", role=User.Role.TEACHER)
        self.student = User.objects.create_user("kid", password="pw")
        self.outsider = User.objects.create_user("stranger", password="pw")
        self.activity = Activity.objects.create(owner=self.teacher, title="Alice class")
        self.level = Level(activity=self.activity, order=1)
        self.level.apply_spec(validate_level(LEVEL))
        self.level.save()
        Enrollment.objects.create(student=self.student, activity=self.activity)
        self.client.force_login(self.student)

    def attempt(self, kind, student=None):
        program = PROGRAMS[kind]
        record_attempt(student=student or self.student, level=self.level, program=program, result=run(program, [], [[1]]))
        return Attempt.objects.filter(level=self.level).order_by("-pk").first()

    def observe(self):
        return self.client.post(reverse("help_ladder:observe", args=[self.level.pk]))

    def fail(self, kind="div", times=1):
        for _ in range(times):
            self.attempt(kind)
            response = self.observe()
        return response.json()

    def ask_hint(self):
        return self.client.post(reverse("help_ladder:hint", args=[self.level.pk]))


# --- the locale files -------------------------------------------------------------------


class MessageTests(SimpleTestCase):
    def test_every_error_type_has_a_template_in_every_language(self):
        for lang in messages.LANGUAGES:
            data = messages.catalog(lang)
            self.assertEqual(set(data["errors"]), {e.value for e in ErrorType}, lang)
            self.assertEqual(set(data["ui"]), set(messages.catalog("en")["ui"]), lang)

    def test_templates_use_only_the_agreed_placeholders(self):
        for lang in messages.LANGUAGES:
            for key, template in messages.catalog(lang)["errors"].items():
                used = set(re.findall(r"\{(\w+)\}", template))
                self.assertLessEqual(used, messages.PLACEHOLDERS, f"{lang}.{key}")
                # Same placeholders in every language, so no translation loses information.
                self.assertEqual(used, set(re.findall(r"\{(\w+)\}", messages.catalog("en")["errors"][key])), f"{lang}.{key}")

    def test_templates_give_no_code(self):
        for lang in messages.LANGUAGES:
            for key, template in messages.catalog(lang)["errors"].items():
                self.assertEqual(ai_service.safety_filter(template, fallback="BLOCKED"), template, f"{lang}.{key}")

    def test_render_fills_placeholders_and_falls_back(self):
        text = messages.render(ErrorType.EMPTY_TAPE, "es", tape="CT_INPUT_2", step=7, block="read")
        self.assertIn("CT_INPUT_2", text)
        self.assertIn("7", text)
        text = messages.render(ErrorType.DIVISION_BY_ZERO, "ca", step=3)
        self.assertIn("el bloc marcat", text)
        self.assertNotIn("{", text)
        self.assertIn("el bloque «calc»", messages.render("division_by_zero", "es", step=1, block="calc"))

    def test_language_mapping(self):
        self.assertEqual(messages.language("es-ES"), "es")
        self.assertEqual(messages.language("ca"), "ca")
        self.assertEqual(messages.language("fr"), "en")
        self.assertEqual(messages.language("en-us"), "en")


# --- counting -----------------------------------------------------------------------------


class CountingTests(Fixture, TestCase):
    def test_hint_offered_only_after_three_failures_of_the_same_kind(self):
        with self.settings(AI_ENABLED=True):
            state = self.fail("div", 2)["state"]
            self.assertEqual((state["error_type"], state["count"]), ("division_by_zero", 2))
            self.assertFalse(state["hint_available"])
            state = self.fail("div")["state"]
            self.assertEqual(state["count"], 3)
            self.assertTrue(state["hint_available"])

    @override_settings(AI_ENABLED=True)
    def test_different_error_types_are_counted_separately(self):
        self.fail("div", 2)
        state = self.fail("wrong", 2)["state"]
        self.assertEqual((state["error_type"], state["count"]), ("wrong_output", 2))
        self.assertFalse(state["hint_available"])
        state = self.fail("div")["state"]  # the third division error
        self.assertEqual((state["error_type"], state["count"]), ("division_by_zero", 3))
        self.assertTrue(state["hint_available"])

    @override_settings(AI_ENABLED=True)
    def test_the_same_attempt_is_counted_once(self):
        self.attempt("div")
        for _ in range(4):
            state = self.observe().json()["state"]
        self.assertEqual(state["count"], 1)

    @override_settings(AI_ENABLED=True)
    def test_passing_resets_the_level(self):
        self.fail("div", 3)
        self.attempt("pass")
        state = self.observe().json()["state"]
        self.assertEqual((state["error_type"], state["count"], state["hint_available"]), (None, 0, False))
        self.assertEqual(self.fail("div")["state"]["count"], 1)

    @override_settings(AI_ENABLED=True)
    def test_counts_live_in_the_session(self):
        self.fail("div", 3)
        self.client.logout()
        self.client.force_login(self.student)  # a new session starts from zero
        state = self.client.get(reverse("help_ladder:config", args=[self.level.pk])).json()["state"]
        self.assertEqual((state["count"], state["hint_available"]), (0, False))
        self.assertEqual(self.fail("div")["state"]["count"], 1)

    @override_settings(AI_ENABLED=True, HELP_LADDER_HINT_AFTER=2)
    def test_threshold_is_a_setting(self):
        self.assertTrue(self.fail("div", 2)["state"]["hint_available"])

    def test_message_is_dume_voiced_and_names_the_block(self):
        self.attempt("div")
        message = self.observe().json()["message"]
        self.assertEqual(message, messages.render("division_by_zero", "en", step=Attempt.objects.first().steps, block="calc"))
        self.attempt("wrong")
        self.assertIn("CT_OUTPUT_1", self.observe().json()["message"])

    def test_empty_program_with_loose_blocks_is_unconnected(self):
        attempt = self.attempt("empty")
        attempt.layout = {"start": {"x": 0, "y": 0}, "loose": [{"x": 5, "y": 5, "blocks": [write(num(1))]}]}
        attempt.save()
        self.assertEqual(self.observe().json()["state"]["error_type"], "unconnected_blocks")

    def test_config_sends_messages_for_the_active_language(self):
        with self.settings(LANGUAGE_CODE="es"):
            from django.utils import translation

            with translation.override("es"):
                data = self.client.get(reverse("help_ladder:config", args=[self.level.pk])).json()
        self.assertEqual(data["lang"], "es")
        self.assertEqual(data["messages"]["ui"]["hint_button"], "Pedir pista")
        self.assertEqual(data["engine_errors"]["ZeroDivisionError"], "division_by_zero")


# --- priority -----------------------------------------------------------------------------


class PriorityTests(Fixture, TestCase):
    @override_settings(AI_ENABLED=True)
    def test_teacher_hint_comes_before_ai(self):
        LevelHint.objects.create(level=self.level, text="Look at what you divide by.")
        self.fail("div", 3)
        with mock.patch.object(ai_service, "get_hint") as ai:
            response = self.ask_hint()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["hint"], {"text": "Look at what you divide by.", "source": "teacher"})
        ai.assert_not_called()

    @override_settings(AI_ENABLED=True)
    def test_ai_hint_when_no_teacher_hint_works_with_the_stub(self):
        self.fail("div", 3)
        with mock.patch.object(ai_service, "get_hint", wraps=ai_service.get_hint) as ai:
            response = self.ask_hint()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["hint"]["source"], "ai")
        self.assertEqual(response.json()["hint"]["text"], ai_service.FALLBACK_HINTS[ErrorType.DIVISION_BY_ZERO])
        level_id, diagnosis, profile = ai.call_args.args
        self.assertEqual((level_id, diagnosis.error_type, diagnosis.failing_block_id), (self.level.pk, ErrorType.DIVISION_BY_ZERO, "m1"))
        self.assertIsNone(profile)  # nothing about the student goes to the AI service

    @override_settings(AI_ENABLED=True)
    def test_whitespace_teacher_hint_does_not_count(self):
        LevelHint.objects.create(level=self.level, text="   ")
        self.fail("div", 3)
        self.assertEqual(self.ask_hint().json()["hint"]["source"], "ai")

    @override_settings(AI_ENABLED=True)
    def test_one_hint_then_still_failing_points_to_the_teacher(self):
        self.fail("div", 3)
        state = self.ask_hint().json()["state"]
        self.assertEqual((state["hint_used"], state["hint_available"], state["suggest_teacher"]), (True, False, False))
        self.assertEqual(self.ask_hint().status_code, 409)  # only one hint
        state = self.fail("div")["state"]
        self.assertTrue(state["suggest_teacher"])
        self.assertFalse(state["hint_available"])

    @override_settings(AI_ENABLED=True)
    def test_no_hint_before_the_threshold(self):
        self.fail("div", 2)
        response = self.ask_hint()
        self.assertEqual(response.status_code, 409)
        self.assertFalse(LevelStats.objects.filter(hints_used__gt=0).exists())  # no hint counted

    @override_settings(AI_ENABLED=True)
    def test_hints_never_change_grading(self):
        self.fail("div", 3)
        before = list(LevelProgress.objects.values())
        attempts = Attempt.objects.count()
        self.ask_hint()
        self.assertEqual(list(LevelProgress.objects.values()), before)
        self.assertEqual(Attempt.objects.count(), attempts)
        self.attempt("pass")
        progress = LevelProgress.objects.get(student=self.student, level=self.level)
        self.assertTrue(progress.solved)
        self.assertEqual(progress.tries_to_solve, 4)
        self.assertEqual(LevelStats.objects.get(level=self.level).hints_used, 1)


# --- AI_ENABLED=False ---------------------------------------------------------------------


@override_settings(AI_ENABLED=False)
class AIDisabledTests(Fixture, TestCase):
    def test_without_teacher_hint_the_hint_rung_is_skipped(self):
        with mock.patch.object(ai_service, "get_hint") as ai:
            state = self.fail("div", 3)["state"]
            self.assertFalse(state["hint_available"])
            self.assertTrue(state["suggest_teacher"])  # straight to the HelpRequest flow
            self.assertEqual(self.ask_hint().status_code, 409)
        ai.assert_not_called()
        self.assertFalse(LevelStats.objects.filter(hints_used__gt=0).exists())  # no hint counted

    def test_teacher_hint_still_works(self):
        LevelHint.objects.create(level=self.level, text="Which value can be zero?")
        state = self.fail("div", 3)["state"]
        self.assertTrue(state["hint_available"])
        self.assertEqual(self.ask_hint().json()["hint"]["source"], "teacher")

    def test_messages_do_not_need_ai(self):
        self.assertIn("zero", self.fail("div")["message"])

    def test_get_hint_returns_none(self):
        self.attempt("div")
        self.assertIsNone(services.get_hint(self.level, services.diagnose(Attempt.objects.first())))


# --- permissions and the teacher page -----------------------------------------------------


class PermissionTests(Fixture, TestCase):
    def test_not_enrolled_or_not_a_student_gets_404(self):
        for user in (self.outsider, self.teacher):
            self.client.force_login(user)
            self.assertEqual(self.observe().status_code, 404, user)
            self.assertEqual(self.ask_hint().status_code, 404, user)
            self.assertEqual(self.client.get(reverse("help_ladder:config", args=[self.level.pk])).status_code, 404, user)

    def test_observe_needs_post(self):
        self.assertEqual(self.client.get(reverse("help_ladder:observe", args=[self.level.pk])).status_code, 405)

    def test_teacher_writes_and_removes_the_hint(self):
        self.client.force_login(self.teacher)
        url = reverse("help_ladder:edit_hint", args=[self.level.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.post(url, {"text": "Check the divisor."})
        self.assertEqual(LevelHint.objects.get(level=self.level).text, "Check the divisor.")
        self.client.post(url, {"text": "  "})
        self.assertFalse(LevelHint.objects.exists())

    def test_other_teacher_and_students_cannot_edit(self):
        url = reverse("help_ladder:edit_hint", args=[self.level.pk])
        self.client.force_login(self.other_teacher)
        self.assertEqual(self.client.post(url, {"text": "x"}).status_code, 404)
        self.client.force_login(self.student)
        self.assertNotEqual(self.client.get(url).status_code, 200)
        self.assertFalse(LevelHint.objects.exists())

    def test_game_screen_loads_the_ladder_for_students(self):
        page = self.client.get(reverse("levels:play", args=[self.level.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertTrue(page.context["game_data"]["help"])  # ladder.js starts only when help data is present
        self.assertEqual(page.context["game_data"]["level_id"], self.level.pk)  # ladder.js builds its URL from it
