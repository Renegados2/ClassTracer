from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse

from apps.analytics.services import record_attempt
from apps.engine.interpreter import run
from contracts.models import ConceptStats, StudentProfile

from . import services, summary
from .tests import HelpFixture, solve


def divide_by_zero():
    """write(1 // 0): a ZeroDivisionError raised by the math block (concept: operator)."""
    math = {"id": "m", "type": "math", "params": {"op": "//"},
            "args": {"left": {"type": "number", "params": {"value": 1}}, "right": {"type": "number", "params": {"value": 0}}}}
    return [{"id": "w", "type": "write", "params": {"tape": 1}, "args": {"value": math}}]


def wrong_output():
    return [{"id": "w", "type": "write", "params": {"tape": 1}, "args": {"value": {"type": "number", "params": {"value": 2}}}}]


class SummaryFixture(HelpFixture):
    def setUp(self):
        super().setUp()
        self.as_user(self.student)
        self.request_id = self.ask().json()["request"]["id"]
        self.help_request = services.open_request_for(self.student, self.activity)

    def attempt(self, program):
        record_attempt(student=self.student, level=self.level, program=program, result=run(program, [], [[1]]), time_spent_ms=0)

    def fetch(self, user=None):
        self.as_user(user or self.teacher)
        return self.client.get(reverse("help:summary", args=[self.request_id]))


@override_settings(AI_ENABLED=False)
class StatsPathTests(SummaryFixture, TestCase):
    def test_ai_disabled_shows_deterministic_stats_without_calling_ai(self):
        self.attempt(divide_by_zero())
        self.attempt(divide_by_zero())
        self.attempt(wrong_output())
        with mock.patch("apps.tutor.ai_service.summarize_for_teacher") as ai:
            response = self.fetch()
        ai.assert_not_called()
        self.assertEqual(response.status_code, 200)
        data = response.json()["summary"]
        self.assertEqual(data["source"], "stats")
        self.assertEqual(data["stats"], {"attempts": 3, "solved": False, "last_error_type": "wrong_output", "stuck_concept": "operator"})
        self.assertEqual(data["lines"], ["3 attempts on this level", "Last error: wrong output", "Stuck on: operator"])

    def test_no_attempts_yet(self):
        data = self.fetch().json()["summary"]
        self.assertEqual(data["stats"], {"attempts": 0, "solved": False, "last_error_type": None, "stuck_concept": None})
        self.assertEqual(data["lines"][0], "0 attempts on this level")

    def test_solved_level_has_no_last_error(self):
        self.attempt(divide_by_zero())
        solve(self.student, self.level)
        stats = self.fetch().json()["summary"]["stats"]
        self.assertEqual((stats["attempts"], stats["solved"], stats["last_error_type"]), (2, True, None))

    def test_profile_concept_stats_win_over_attempts(self):
        self.attempt(divide_by_zero())  # attempts alone would say "operator"
        # The attempt already created the profile (analytics signal); overwrite its concept stats.
        profile, _ = StudentProfile.objects.get_or_create(student=self.student)
        ConceptStats.objects.update_or_create(profile=profile, concept="loop", defaults={"attempts": 5, "successes": 1, "error_counts": {"infinite_loop": 4}})
        ConceptStats.objects.update_or_create(profile=profile, concept="operator", defaults={"attempts": 5, "successes": 4, "error_counts": {"division_by_zero": 1}})
        self.assertEqual(self.fetch().json()["summary"]["stats"]["stuck_concept"], "loop")

    def test_profile_summary_matches_contract_shape(self):
        self.assertIsNone(summary.profile_summary(self.student, self.level))
        profile = StudentProfile.objects.create(student=self.student)
        ConceptStats.objects.create(profile=profile, concept="loop", attempts=2, successes=1, error_counts={"timeout": 1})
        data = summary.profile_summary(self.student, self.level)
        self.assertEqual(data, {"pseudonym": str(profile.pseudonym), "concepts": {"loop": {"attempts": 2, "successes": 1, "errors": {"timeout": 1}}}, "level": None})


@override_settings(AI_ENABLED=True)
class AiPathTests(SummaryFixture, TestCase):
    def test_ai_summary_is_used_and_cut_to_three_lines(self):
        reply = {"summary": "Line one.\nLine two.\n\nLine three.\nLine four.", "stuck_concept": "loop", "suggestion": "Ask about the loop."}
        self.attempt(divide_by_zero())
        with mock.patch("apps.tutor.ai_service.summarize_for_teacher", return_value=reply) as ai:
            data = self.fetch().json()["summary"]
        ai.assert_called_once_with(self.student.pk, self.level.pk)
        self.assertEqual(data["source"], "ai")
        self.assertEqual(data["lines"], ["Line one.", "Line two.", "Line three."])
        self.assertEqual(data["stats"]["stuck_concept"], "loop")
        self.assertEqual(data["stats"]["attempts"], 1)

    def test_suggestion_fills_remaining_lines(self):
        reply = {"summary": "Stuck on division.", "stuck_concept": None, "suggestion": "Ask which value can be 0."}
        with mock.patch("apps.tutor.ai_service.summarize_for_teacher", return_value=reply):
            data = self.fetch().json()["summary"]
        self.assertEqual(data["lines"], ["Stuck on division.", "Ask which value can be 0."])

    def test_unknown_ai_concept_keeps_the_deterministic_one(self):
        self.attempt(divide_by_zero())
        reply = {"summary": "Something.", "stuck_concept": "recursion", "suggestion": ""}
        with mock.patch("apps.tutor.ai_service.summarize_for_teacher", return_value=reply):
            self.assertEqual(self.fetch().json()["summary"]["stats"]["stuck_concept"], "operator")

    def test_ai_failure_falls_back_to_stats(self):
        self.attempt(divide_by_zero())
        with mock.patch("apps.tutor.ai_service.summarize_for_teacher", side_effect=RuntimeError("provider down")), \
                self.assertLogs("apps.help.summary", "ERROR"):
            data = self.fetch().json()["summary"]
        self.assertEqual(data["source"], "stats")
        self.assertEqual(data["lines"][1], "Last error: division by zero")

    def test_ai_fallback_reply_falls_back_to_stats(self):
        # The real stub has no provider: it returns its fallback, which must not be shown as an AI summary.
        self.assertEqual(self.fetch().json()["summary"]["source"], "stats")

    def test_bad_ai_reply_falls_back_to_stats(self):
        for reply in [None, "text", {"summary": "   "}, {"summary": 3}]:
            with self.subTest(reply=reply), mock.patch("apps.tutor.ai_service.summarize_for_teacher", return_value=reply):
                self.assertEqual(self.fetch().json()["summary"]["source"], "stats")


class SummaryAccessTests(SummaryFixture, TestCase):
    def test_only_the_activity_owner_sees_it(self):
        self.assertEqual(self.fetch(self.other_teacher).status_code, 404)
        self.assertEqual(self.fetch(self.student).status_code, 404)
        self.assertEqual(self.fetch(self.other_student).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("help:summary", args=[self.request_id])).status_code, 302)

    def test_get_only(self):
        self.as_user(self.teacher)
        self.assertEqual(self.client.post(reverse("help:summary", args=[self.request_id])).status_code, 405)

    def test_serialized_request_links_the_summary(self):
        self.assertEqual(services.serialize(self.help_request)["urls"]["summary"], reverse("help:summary", args=[self.request_id]))

    def test_ai_gets_ids_not_names(self):
        with override_settings(AI_ENABLED=True), mock.patch("apps.tutor.ai_service.summarize_for_teacher") as ai:
            ai.return_value = {"summary": "ok", "stuck_concept": None, "suggestion": ""}
            self.fetch()
        args = ai.call_args.args
        self.assertEqual(args, (self.student.pk, self.level.pk))  # ids only; ai_service maps to the pseudonym
