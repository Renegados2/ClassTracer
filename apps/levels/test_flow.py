"""Student flow over HTTP: locked levels, unlocking, attempt logging, code view conversion."""

import json

from django.conf import settings
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import User
from apps.activities.models import Activity, Enrollment
from apps.analytics.models import Attempt, LevelProgress

from .models import Level
from .schema import validate_level

LEVEL = {
    "name": "Copy",
    "inputs": {"CT_INPUT_1": [1, 2]},
    "expected_outputs": {"CT_OUTPUT_1": [1, 2]},
    "blocks": [
        {"type": "while", "label": "repeat while"},
        {"type": "has_input"},
        {"type": "read"},
        {"type": "write"},
    ],
}
SOLUTION_CODE = "while len(CT_INPUT_1) > 0:\n    CT_OUTPUT_1.append(CT_INPUT_1.pop(0))\n"


@override_settings(ENGINE_SANDBOX={**settings.ENGINE_SANDBOX, "ENABLED": False})
class StudentFlowTests(TestCase):
    def setUp(self):
        self.teacher = User.objects.create_user("t", password="pw", role=User.Role.TEACHER)
        self.student = User.objects.create_user("s", password="pw")
        self.activity = Activity.objects.create(owner=self.teacher, title="A")
        self.levels = []
        for order in (1, 2):
            level = Level(activity=self.activity, order=order)
            level.apply_spec(validate_level({**LEVEL, "name": f"Copy {order}"}))
            level.save()
            self.levels.append(level)
        self.client.force_login(self.student)

    def join(self):
        return self.client.post(reverse("activities:join"), {"code": self.activity.join_code.lower()})

    def convert(self, level, payload):
        return self.client.post(reverse("levels:convert", args=[level.pk]), json.dumps(payload), content_type="application/json")

    def run_code(self, level, code, elapsed=1500):
        program = self.convert(level, {"to": "blocks", "code": code}).json()["program"]
        payload = {"program": program, "view": "code", "code": code, "elapsed_ms": elapsed}
        return self.client.post(reverse("levels:run", args=[level.pk]), json.dumps(payload), content_type="application/json")

    def test_full_flow(self):
        first, second = self.levels
        self.assertRedirects(self.join(), reverse("activities:detail", args=[self.activity.pk]))

        detail = self.client.get(reverse("activities:detail", args=[self.activity.pk]))
        self.assertContains(detail, reverse("levels:play", args=[first.pk]))
        self.assertNotContains(detail, reverse("levels:play", args=[second.pk]))  # locked: no link

        # the second level is locked
        self.assertRedirects(self.client.get(reverse("levels:play", args=[second.pk])), reverse("activities:detail", args=[self.activity.pk]))
        self.assertEqual(self.run_code(second, SOLUTION_CODE).status_code, 403)

        # a wrong try, then the solution
        wrong = self.run_code(first, "CT_OUTPUT_1.append(CT_INPUT_1.pop(0))\n").json()
        self.assertEqual(wrong["status"], "failed")
        self.assertIsNone(wrong["progress"]["next_url"])
        right = self.run_code(first, SOLUTION_CODE, elapsed=4000).json()
        self.assertTrue(right["success"])
        self.assertEqual(right["progress"], {
            "tries": 2, "solved": True, "next_url": reverse("levels:play", args=[second.pk]), "just_unlocked": True,
        })

        self.assertEqual(self.client.get(reverse("levels:play", args=[second.pk])).status_code, 200)
        attempts = list(Attempt.objects.order_by("created_at"))
        self.assertEqual([(a.try_number, a.result, a.view, a.time_spent_ms) for a in attempts], [(1, "failed", "code", 1500), (2, "passed", "code", 4000)])
        self.assertEqual(attempts[1].code, SOLUTION_CODE)
        progress = LevelProgress.objects.get(level=first)
        self.assertEqual((progress.tries_to_solve, progress.time_to_solve_ms), (2, 5500))

        profile = self.client.get(reverse("accounts:profile"))
        self.assertContains(profile, "Copy 1")
        self.assertContains(profile, "5s")

    def test_unenrolled_student_cannot_play(self):
        self.assertEqual(self.client.get(reverse("levels:play", args=[self.levels[0].pk])).status_code, 404)


@override_settings(ENGINE_SANDBOX={**settings.ENGINE_SANDBOX, "ENABLED": False})
class ConvertEndpointTests(TestCase):
    def setUp(self):
        teacher = User.objects.create_user("t", password="pw", role=User.Role.TEACHER)
        student = User.objects.create_user("s", password="pw")
        activity = Activity.objects.create(owner=teacher, title="A")
        Enrollment.objects.create(student=student, activity=activity)
        self.level = Level(activity=activity, order=1)
        self.level.apply_spec(validate_level(LEVEL))
        self.level.save()
        self.url = reverse("levels:convert", args=[self.level.pk])
        self.client.force_login(student)

    def post(self, payload):
        return self.client.post(self.url, json.dumps(payload), content_type="application/json")

    def test_round_trip(self):
        blocks = self.post({"to": "blocks", "code": SOLUTION_CODE}).json()
        self.assertEqual(blocks["program"][0]["type"], "while")
        self.assertEqual(blocks["lines"]["b1"], 1)
        code = self.post({"to": "python", "program": blocks["program"]}).json()
        self.assertTrue(code["code"].startswith("# Tapes (set by the level)\nCT_INPUT_1 = [1, 2]\n"))
        self.assertTrue(code["code"].endswith(SOLUTION_CODE))

    def test_code_using_a_block_the_level_lacks(self):
        response = self.post({"to": "blocks", "code": "x = 1\n"})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["line"], 1)
        self.assertIn("isn't available in this level", response.json()["error"]["message"])

    def test_bad_requests(self):
        self.assertEqual(self.post({"to": "elsewhere"}).status_code, 400)
        self.assertEqual(self.post({"to": "python", "program": "nope"}).status_code, 400)
        self.assertEqual(self.post({"to": "python", "program": [{"type": "write"}]}).status_code, 400)
