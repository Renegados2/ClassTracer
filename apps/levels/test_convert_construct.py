"""convert_construct mode: rewrite a working program with another construct (while -> for)."""

import json

from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from apps.accounts.models import User
from apps.activities.models import Activity, Enrollment
from apps.analytics.models import Attempt
from apps.engine.pycode import from_python
from contracts.diagnosis import ErrorType, error_type_for

from .models import Level
from .modes import get_mode, is_registered
from .modes.convert_construct import constructs_in
from .schema import validate_level
from .test_modes import NO_SANDBOX

LEVEL = {
    "schema_version": 1,
    "name": "Double three",
    "inputs": {"CT_INPUT_1": [1, 2, 3]},
    "expected_outputs": {"CT_OUTPUT_1": [2, 4, 6]},
    "blocks": [
        {"type": t, "label": t}
        for t in ("set", "variable", "while", "repeat", "compare", "math", "number", "read", "write", "has_input")
    ],
}

ORIGINAL = """\
i = 0
while (i < 3):
    CT_OUTPUT_1.append((CT_INPUT_1.pop(0) * 2))
    i = (i + 1)
"""
CONVERTED = """\
for _ in range(3):
    CT_OUTPUT_1.append((CT_INPUT_1.pop(0) * 2))
"""
TOO_FEW = CONVERTED.replace("range(3)", "range(2)")  # a for loop, but writes one value short
TOO_MANY = CONVERTED.replace("range(3)", "range(4)")  # reads past the end of the input
UNROLLED = "CT_OUTPUT_1.append((CT_INPUT_1.pop(0) * 2))\n" * 3  # equivalent, but no for loop
STILL_WHILE = """\
while (len(CT_INPUT_1) > 0):
    CT_OUTPUT_1.append((CT_INPUT_1.pop(0) * 2))
"""  # equivalent, a different while: still the wrong construct
EXTRA_CASE = {"inputs": {"CT_INPUT_1": [4, 5, 6]}, "expected_outputs": {"CT_OUTPUT_1": [8, 10, 12]}}


def spec():
    return validate_level(json.loads(json.dumps(LEVEL)), check_solution=False)


def blocks(code):
    return from_python(code, n_inputs=1, n_outputs=1)[0]


def config(**overrides):
    return {"snippet": blocks(ORIGINAL), "source": "while", "target": "for", "test_cases": [EXTRA_CASE], **overrides}


MODE = get_mode("convert_construct") if is_registered("convert_construct") else None


@NO_SANDBOX
class ValidatorTests(SimpleTestCase):
    """Correct = every test case passes AND the AST has the target construct and no source construct."""

    def check(self, code, **overrides):
        return MODE.check(config(**overrides), spec(), {"program": blocks(code)})

    def test_registered_with_both_outcomes(self):
        self.assertTrue(is_registered("convert_construct"))
        self.assertIn("not_equivalent", MODE.error_types)
        self.assertIn("wrong_construct", MODE.error_types)

    def test_correct_conversion_passes(self):
        outcome = self.check(CONVERTED)
        self.assertEqual(outcome.name, "converted")
        self.assertEqual(outcome.details["test_count"], 2)

    def test_unchanged_original_fails(self):
        outcome = self.check(ORIGINAL)
        self.assertEqual(outcome.name, "wrong_construct")
        self.assertTrue(outcome.details["still_uses_source"])
        self.assertEqual(outcome.failing_block, blocks(ORIGINAL)[1]["id"])  # DUM-E points at the while

    def test_equivalent_but_wrong_construct(self):
        for code, still_source in [(UNROLLED, False), (STILL_WHILE, True)]:
            with self.subTest(code=code):
                outcome = self.check(code)
                self.assertEqual(outcome.name, "wrong_construct")
                self.assertEqual(outcome.details["still_uses_source"], still_source)
                self.assertFalse(outcome.details["uses_target"])

    def test_target_and_source_together_is_wrong_construct(self):
        both = CONVERTED + "i = 0\nwhile (i < 0):\n    i = (i + 1)\n"
        self.assertEqual(self.check(both).name, "wrong_construct")

    def test_not_equivalent_on_the_level_tapes(self):
        outcome = self.check(TOO_FEW)
        self.assertEqual(outcome.name, "not_equivalent")
        self.assertEqual(outcome.details["failed_test"], 1)
        self.assertIsNone(outcome.details["error"])

    def test_not_equivalent_runtime_error_names_the_exception(self):
        outcome = self.check(TOO_MANY)
        self.assertEqual(outcome.name, "not_equivalent")
        self.assertEqual(outcome.details["error"], "EmptyInputError")

    def test_hidden_test_case_catches_what_the_level_tapes_miss(self):
        # Writes 2, 4, 6 whatever the input: passes the level's tapes, fails the extra case.
        constant = "for _ in range(3):\n    CT_OUTPUT_1.append((CT_INPUT_1.pop(0) * 0))\n"
        hard = {"inputs": {"CT_INPUT_1": [1, 2, 3]}, "expected_outputs": {"CT_OUTPUT_1": [2, 4, 6]}}
        self.assertEqual(self.check(constant, test_cases=[hard]).name, "not_equivalent")
        cheat = "for _ in range(3):\n    x = CT_INPUT_1.pop(0)\nCT_OUTPUT_1.append(2)\nCT_OUTPUT_1.append(4)\nCT_OUTPUT_1.append(6)\n"
        self.assertEqual(self.check(cheat, test_cases=[]).name, "converted")  # level tapes only: fooled
        outcome = self.check(cheat)  # with the extra case
        self.assertEqual((outcome.name, outcome.details["failed_test"]), ("not_equivalent", 2))

    def test_empty_and_invalid_programs(self):
        self.assertEqual(MODE.check(config(), spec(), {"program": []}).name, "empty")
        self.assertEqual(MODE.check(config(), spec(), {"program": "nope"}).name, "invalid")

    def test_ast_check(self):
        self.assertEqual(constructs_in(blocks(ORIGINAL)), {"while"})
        self.assertEqual(constructs_in(blocks(CONVERTED)), {"for"})
        self.assertEqual(constructs_in(blocks(UNROLLED)), set())
        self.assertEqual(constructs_in([]), set())


@NO_SANDBOX
class HintTests(SimpleTestCase):
    """DUM-E guides towards equivalence and never gives code."""

    CODE_HINTS = ("range(", "append", "CT_", "pop(", "=", "for _", "while (", ":\n")

    def summary(self, code):
        result, _, tutor = MODE.evaluate(config(), spec(), {"program": blocks(code)})
        return result, tutor

    def test_hints_never_contain_code(self):
        for code in (ORIGINAL, UNROLLED, TOO_FEW, TOO_MANY, CONVERTED):
            with self.subTest(code=code):
                _, tutor = self.summary(code)
                for fragment in self.CODE_HINTS:
                    self.assertNotIn(fragment, tutor["text"])

    def test_hints_point_at_equivalence_or_the_construct(self):
        self.assertIn("test 1", self.summary(TOO_FEW)[1]["text"])
        self.assertIn("same", self.summary(TOO_FEW)[1]["text"].lower())
        self.assertIn("still uses a while loop", self.summary(ORIGINAL)[1]["text"])
        self.assertIn("doesn't use a for loop", self.summary(UNROLLED)[1]["text"])

    def test_outcomes_classify_as_their_error_types(self):
        cases = {CONVERTED: None, TOO_FEW: ErrorType.WRONG_OUTPUT, ORIGINAL: ErrorType.INVALID_PROGRAM}
        for code, error_type in cases.items():
            with self.subTest(code=code):
                result, _ = self.summary(code)
                self.assertEqual(error_type_for(result), error_type)
        self.assertEqual(self.summary(ORIGINAL)[0]["mode"]["outcome"], "wrong_construct")
        self.assertEqual(self.summary(TOO_FEW)[0]["mode"]["outcome"], "not_equivalent")


@NO_SANDBOX
class ConfigTests(SimpleTestCase):
    def messages(self, cfg):
        return [str(issue) for issue in MODE.validate(cfg, spec())]

    def test_valid_config(self):
        self.assertEqual(self.messages(config()), [])

    def test_snippet_must_use_source_and_not_target(self):
        self.assertTrue(any("must use the source construct" in m for m in self.messages(config(snippet=blocks(UNROLLED)))))
        self.assertTrue(any("already uses the target" in m for m in self.messages(config(snippet=blocks(CONVERTED + ORIGINAL)))))

    def test_snippet_must_pass_every_test_case(self):
        wrong = {"inputs": {"CT_INPUT_1": [1, 1, 1]}, "expected_outputs": {"CT_OUTPUT_1": [9, 9, 9]}}
        found = self.messages(config(test_cases=[EXTRA_CASE, wrong]))
        self.assertTrue(any(m.startswith("test_cases[1]") and "solution writes" in m for m in found), found)

    def test_test_case_shape_and_tape_count(self):
        self.assertTrue(any("must look like" in m for m in self.messages(config(test_cases=[{"inputs": {}}]))))
        two_outputs = {"inputs": {"CT_INPUT_1": [1, 2, 3]}, "expected_outputs": {"CT_OUTPUT_1": [2, 4, 6], "CT_OUTPUT_2": []}}
        self.assertTrue(any("needs 1 input and 1 output" in m for m in self.messages(config(test_cases=[two_outputs]))))
        self.assertTrue(any("tape values" in m for m in self.messages(config(test_cases=[{"expected_outputs": {"CT_OUTPUT_1": [[1]]}}]))))

    def test_constructs_must_differ_and_be_allowed(self):
        self.assertIn("target: must differ from the source construct", self.messages(config(target="while")))
        self.assertTrue(any("one of" in m for m in self.messages(config(target="goto"))))
        no_repeat = {**LEVEL, "blocks": [b for b in LEVEL["blocks"] if b["type"] != "repeat"]}
        issues = MODE.validate(config(), validate_level(no_repeat, check_solution=False))
        self.assertIn("repeat", str(issues[0]))

    def test_public_config_hides_the_test_cases(self):
        public = MODE.public_config(config(), spec())
        self.assertEqual((public["source"], public["target"], public["test_count"]), ("while", "for", 2))
        self.assertNotIn("8, 10, 12", json.dumps(public))


class PlayTests(TestCase):
    """End to end through levels:run, in the real sandbox."""

    def setUp(self):
        teacher = User.objects.create_user("teacher", password="pw", role=User.Role.TEACHER)
        self.student = User.objects.create_user("student", password="pw")
        activity = Activity.objects.create(owner=teacher, title="A")
        Enrollment.objects.create(student=self.student, activity=activity)
        self.level = Level(activity=activity, order=1, mode="convert_construct", mode_config=config())
        self.level.apply_spec(spec())
        self.level.full_clean()
        self.level.save()
        self.client.force_login(self.student)

    def submit(self, code):
        url = reverse("levels:run", args=[self.level.pk])
        return self.client.post(url, {"program": blocks(code), "view": "blocks"}, content_type="application/json").json()

    def test_game_screen_starts_from_the_original(self):
        mode = self.client.get(reverse("levels:play", args=[self.level.pk])).context["game_data"]["mode"]
        self.assertEqual(mode["name"], "convert_construct")
        self.assertEqual(mode["snippet"], config()["snippet"])
        self.assertTrue(mode["ui"].endswith("js/game/modes/convert_construct.js"))
        self.assertNotIn("test_cases", mode["config"])

    def test_correct_unchanged_and_wrong_construct_are_logged(self):
        self.assertEqual(self.submit(ORIGINAL)["mode"]["outcome"], "wrong_construct")
        self.assertEqual(self.submit(UNROLLED)["mode"]["outcome"], "wrong_construct")
        data = self.submit(CONVERTED)
        self.assertEqual((data["status"], data["mode"]["outcome"]), ("passed", "converted"))
        attempts = list(Attempt.objects.filter(student=self.student).order_by("try_number"))
        self.assertEqual([a.result for a in attempts], ["invalid_program", "invalid_program", "passed"])


class EditorTests(TestCase):
    def setUp(self):
        teacher = User.objects.create_user("teacher", password="pw", role=User.Role.TEACHER)
        self.activity = Activity.objects.create(owner=teacher, title="A")
        self.client.force_login(teacher)
        self.url = reverse("teach:level_create", args=[self.activity.pk])

    def post(self, **overrides):
        from apps.activities.test_teach import level_post

        data = level_post(**{"b_set": "on", "b_set_label": "set", "b_variable": "on", "b_variable_label": "variable",
                             "b_repeat": "on", "b_repeat_label": "repeat", "b_compare": "on", "b_compare_label": "compare",
                             "mode": "convert_construct",
                             "mode-convert_construct-snippet_code": "i = 0\nwhile (i < 3):\n    CT_OUTPUT_1.append((CT_INPUT_1.pop(0) * 2))\n    i = (i + 1)\n",
                             "mode-convert_construct-source": "while", "mode-convert_construct-target": "for",
                             "mode-convert_construct-test_cases": json.dumps([EXTRA_CASE])})
        data.update(overrides)
        return self.client.post(self.url, data)

    def test_saves_and_reloads_the_config(self):
        response = self.post()
        self.assertEqual(response.status_code, 302, getattr(response, "context", {}) and response.context["form"].errors)
        level = Level.objects.get(activity=self.activity)
        self.assertEqual((level.mode, level.mode_config["source"], level.mode_config["target"]), ("convert_construct", "while", "for"))
        self.assertEqual(level.mode_config["test_cases"], [EXTRA_CASE])
        edit = self.client.get(reverse("teach:level_edit", args=[level.pk]))
        self.assertContains(edit, "while i &lt; 3:")

    def test_bad_settings_block_saving(self):
        self.assertEqual(self.post(**{"mode-convert_construct-test_cases": "[{"}).status_code, 200)
        self.assertEqual(self.post(**{"mode-convert_construct-target": "while"}).status_code, 200)
        self.assertFalse(Level.objects.exists())
