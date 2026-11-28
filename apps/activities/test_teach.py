"""Teacher authoring UI."""

import json

from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import User
from apps.analytics.models import Attempt
from apps.analytics.services import record_attempt
from apps.engine.interpreter import run
from apps.levels.models import Level
from apps.levels.schema import validate_level

from .models import Activity, Enrollment

SOLUTION = "while len(CT_INPUT_1) > 0:\n    CT_OUTPUT_1.append(CT_INPUT_1.pop(0) * 2)\n"


def level_post(**overrides):
    data = {
        "name": "Double",
        "description": "",
        "inputs": "1, 2, 3",
        "outputs": "2, 4, 6",
        "solution_code": SOLUTION,
        "b_while": "on", "b_while_label": "repeat while",
        "b_has_input": "on", "b_has_input_label": "input has values",
        "b_read": "on", "b_read_label": "read",
        "b_write": "on", "b_write_label": "write",
        "b_math": "on", "b_math_label": "math", "b_math_op": ["*", "+"],
        "b_number": "on", "b_number_label": "number",
    }
    data.update(overrides)
    return data


class TeacherUITests(TestCase):
    def setUp(self):
        self.alice = User.objects.create_user("alice", password="pw", role=User.Role.TEACHER)
        self.bob = User.objects.create_user("bob", password="pw", role=User.Role.TEACHER)
        self.activity = Activity.objects.create(owner=self.alice, title="Alice class")
        self.bob_activity = Activity.objects.create(owner=self.bob, title="Bob class")
        self.client.force_login(self.alice)

    def add_level(self, name, **kw):
        response = self.client.post(reverse("teach:level_create", args=[self.activity.pk]), level_post(name=name, **kw))
        self.assertEqual(response.status_code, 302, getattr(response, "context", {}) and response.context["form"].errors)
        return Level.objects.get(name=name)

    def test_home_lists_only_own_activities_and_creates(self):
        response = self.client.get(reverse("teach:home"))
        self.assertContains(response, "Alice class")
        self.assertNotContains(response, "Bob class")
        response = self.client.post(reverse("teach:home"), {"title": "New one", "description": ""})
        new = Activity.objects.get(title="New one")
        self.assertRedirects(response, reverse("teach:activity", args=[new.pk]))
        self.assertEqual(new.owner, self.alice)
        self.assertEqual(len(new.join_code), 6)

    def test_teacher_root_redirects_to_teach(self):
        self.assertRedirects(self.client.get(reverse("activities:home")), reverse("teach:home"))

    def test_create_level_with_valid_solution(self):
        level = self.add_level("Double")
        self.assertEqual(level.inputs, {"CT_INPUT_1": [1, 2, 3]})
        self.assertEqual(level.expected_outputs, {"CT_OUTPUT_1": [2, 4, 6]})
        self.assertEqual(level.order, 1)
        blocks = {b["type"]: b for b in level.available_blocks}
        self.assertEqual(blocks["math"]["params"], {"op": {"options": ["+", "*"]}})
        self.assertEqual(level.solution[0]["type"], "while")
        self.assertEqual(self.add_level("Second").order, 2)

    def test_solution_must_produce_expected_outputs(self):
        response = self.client.post(reverse("teach:level_create", args=[self.activity.pk]), level_post(outputs="2, 4, 7"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "the solution writes [2, 4, 6] to CT_OUTPUT_1, but expected_outputs says [2, 4, 7]")
        self.assertFalse(Level.objects.exists())

    def test_solution_must_use_allowed_blocks(self):
        data = level_post()
        del data["b_math"]
        response = self.client.post(reverse("teach:level_create", args=[self.activity.pk]), data)
        self.assertContains(response, "needs the &#x27;math&#x27; block")

    def test_bad_python_and_bad_tapes(self):
        response = self.client.post(reverse("teach:level_create", args=[self.activity.pk]), level_post(solution_code="while:\n", inputs="[1, 2"))
        self.assertContains(response, "CT_INPUT_1: couldn&#x27;t read this list")
        response = self.client.post(reverse("teach:level_create", args=[self.activity.pk]), level_post(solution_code="while:\n"))
        self.assertContains(response, "line 1: invalid Python")

    def test_tape_formats(self):
        level = self.add_level(
            "Mixed",
            inputs='CT_INPUT_1 = [1, "a", True]\n4, b, 2.5',
            outputs="1, 2",
            solution_code="CT_OUTPUT_1.append(1)\nCT_OUTPUT_1.append(2)\n",
        )
        self.assertEqual(level.inputs, {"CT_INPUT_1": [1, "a", True], "CT_INPUT_2": [4, "b", 2.5]})

    def test_edit_level_round_trips_the_form(self):
        level = self.add_level("Double")
        response = self.client.get(reverse("teach:level_edit", args=[level.pk]))
        form = response.context["form"]
        self.assertEqual(form.initial["inputs"], "1, 2, 3")
        self.assertEqual(form.initial["solution_code"], SOLUTION)
        self.assertEqual(form.initial["b_math_op"], ["+", "*"])
        post = level_post(name="Double (edited)")
        self.assertEqual(self.client.post(reverse("teach:level_edit", args=[level.pk]), post).status_code, 302)
        level.refresh_from_db()
        self.assertEqual(level.name, "Double (edited)")

    def test_reorder_levels_and_pick_test(self):
        a, b, c = (self.add_level(n) for n in ("A", "B", "C"))
        url = reverse("teach:reorder", args=[self.activity.pk])
        response = self.client.post(url, json.dumps({"order": [c.pk, a.pk], "test": b.pk}), content_type="application/json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([lvl.name for lvl in self.activity.ordered_levels], ["C", "A"])
        self.assertEqual(self.activity.test, b)
        # every level must be listed once
        bad = self.client.post(url, json.dumps({"order": [c.pk], "test": None}), content_type="application/json")
        self.assertEqual(bad.status_code, 400)
        # back to no test
        self.client.post(url, json.dumps({"order": [a.pk, b.pk, c.pk], "test": None}), content_type="application/json")
        self.assertIsNone(self.activity.test)

    def test_new_join_code(self):
        old = self.activity.join_code
        self.client.post(reverse("teach:join_code", args=[self.activity.pk]))
        self.activity.refresh_from_db()
        self.assertNotEqual(self.activity.join_code, old)

    def test_students_and_their_progress(self):
        level = self.add_level("Double")
        student = User.objects.create_user("kid", password="pw")
        Enrollment.objects.create(student=student, activity=self.activity)
        program = validate_level(level.to_schema_dict()).solution
        result = run(program, [[1, 2, 3]], [[2, 4, 6]])
        record_attempt(student=student, level=level, program=program, result=result, time_spent_ms=65_000)

        page = self.client.get(reverse("teach:activity", args=[self.activity.pk]))
        self.assertContains(page, "kid")
        self.assertContains(page, "1 / 1")
        self.assertContains(page, "1m 5s")
        detail = self.client.get(reverse("teach:student", args=[self.activity.pk, student.pk]))
        self.assertContains(detail, "CT_OUTPUT_1.append(CT_INPUT_1.pop(0) * 2)")  # attempt shown as Python
        export = self.client.get(reverse("teach:export", args=[self.activity.pk]) + "?attempts=1").json()
        self.assertEqual(export["records"][0]["tries"], 1)
        self.assertEqual(export["records"][0]["attempts"][0]["result"], "passed")
        self.assertEqual(Attempt.objects.count(), 1)

    def test_cannot_touch_other_teachers_activity(self):
        pk = self.bob_activity.pk
        for name in ("teach:activity", "teach:export", "teach:level_create"):
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(name, args=[pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("teach:reorder", args=[pk]), "{}", content_type="application/json").status_code, 404)
        self.assertEqual(self.client.post(reverse("teach:activity_delete", args=[pk])).status_code, 404)
        self.assertTrue(Activity.objects.filter(pk=pk).exists())

    def test_teacher_admin_pages_open(self):
        for url in ("/admin/", "/admin/activities/activity/", "/admin/levels/level/",
                    "/admin/analytics/attempt/", "/admin/analytics/levelprogress/"):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_students_cannot_use_teacher_pages(self):
        self.client.force_login(User.objects.create_user("kid", password="pw"))
        response = self.client.get(reverse("teach:home"))
        self.assertEqual(response.status_code, 302)
