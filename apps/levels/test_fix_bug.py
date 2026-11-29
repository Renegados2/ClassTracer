"""The fix_bug level mode (apps/levels/modes/fix_bug.py): config, edit rules, judging, logging."""

import copy
import json

from django.conf import settings
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import User
from apps.activities.models import Activity, Enrollment
from apps.activities.test_teach import level_post
from apps.analytics.models import Attempt
from apps.analytics.profiles import diagnose
from apps.engine.pycode import from_python
from contracts.diagnosis import ErrorType

from .models import Level
from .modes import get_mode
from .modes.fix_bug import BUG_HINTS, edit_problem
from .schema import validate_level
from .tests import VALID

NO_SANDBOX = override_settings(ENGINE_SANDBOX={**settings.ENGINE_SANDBOX, "ENABLED": False})
MODE = get_mode("fix_bug")

BUGGY_CODE = (
    "# doubles every number... or does it?\n"
    "\n"
    "while len(CT_INPUT_1) > 0:\n"
    "    CT_OUTPUT_1.append(CT_INPUT_1.pop(0) + 2)  # editable\n"
)
FIX_CODE = "while len(CT_INPUT_1) > 0:\n    CT_OUTPUT_1.append(CT_INPUT_1.pop(0) * 2)\n"
TESTS = "1, 2, 3 | 2, 4, 6\n5, 0 | 10, 0"


def spec():
    data = copy.deepcopy(VALID)
    data["blocks"].append({"type": "repeat", "label": "repeat"})
    return validate_level(data, check_solution=False)


def blocks(code):
    program, _ = from_python(code, n_inputs=1, n_outputs=1)
    return program


def form_data(**overrides):
    data = {"prompt": "Double every number.", "bug_type": "operator", "buggy_code": BUGGY_CODE, "tests": TESTS, "fix_code": FIX_CODE}
    data.update(overrides)
    return data


def make_config(**overrides):
    return MODE.config_from_form(form_data(**overrides), spec())


class FixBugConfigTests(SimpleTestCase):
    def test_markers_become_canonical_lines(self):
        config = make_config()
        # The comment and blank line are dropped: the marked line is line 2 of the program.
        self.assertEqual(config["editable_lines"], [2])
        self.assertNotIn("editable_slots", config)
        self.assertEqual(config["tests"], [{"inputs": [[1, 2, 3]], "expected": [[2, 4, 6]]}, {"inputs": [[5, 0]], "expected": [[10, 0]]}])
        self.assertEqual(MODE.validate(config, spec()), [])

    def test_slot_markers(self):
        code = "while len(CT_INPUT_1) > 0:\n    CT_OUTPUT_1.append(CT_INPUT_1.pop(0) + 2)  # editable: value.op\n"
        config = make_config(buggy_code=code)
        self.assertEqual(config["editable_slots"], ["2:value.op"])
        self.assertEqual(MODE.validate(config, spec()), [])
        # The form shows the same markers again.
        self.assertIn("# editable: value.op", MODE.form_initial(config, spec())["buggy_code"])

    def test_empty_tests_default_to_the_level_tapes(self):
        config = make_config(tests="")
        self.assertEqual(config["tests"], [{"inputs": [[1, 2, 3]], "expected": [[2, 4, 6]]}])

    def test_teacher_mistakes_are_reported(self):
        def problems(**overrides):
            return " ".join(str(i) for i in MODE.validate(make_config(**overrides), spec()))

        self.assertIn("mark at least one line", problems(buggy_code=BUGGY_CODE.replace("  # editable", "")))
        self.assertIn("no bug to find", problems(buggy_code=FIX_CODE.replace("* 2)", "* 2)  # editable"), fix_code=""))
        self.assertIn("isn't marked as editable", problems(fix_code="while len(CT_INPUT_1) > 0:\n    CT_OUTPUT_1.append(CT_INPUT_1.pop(0) * 2)\n    CT_OUTPUT_1.append(0)\n"))
        self.assertIn("doesn't pass test", problems(fix_code=FIX_CODE.replace("* 2", "+ 3")))
        self.assertIn("needs 1 tape(s)", problems(tests="1 ; 2 | 2"))
        self.assertIn("has no “value.nope”", problems(buggy_code=BUGGY_CODE.replace("# editable", "# editable: value.nope")))

    def test_public_config_never_has_the_fix_or_bug_type(self):
        public = MODE.public_config(make_config(), spec())
        self.assertNotIn("* 2", json.dumps(public))
        self.assertEqual(set(public), {"prompt", "lines", "tests"})
        # Numbers match the code view: 5 header lines (comment, 1 input, 1 output, blank, comment).
        self.assertEqual([(line["n"], line["editable"]) for line in public["lines"]], [(6, False), (7, True)])
        # "Actual" is what the buggy program really writes.
        self.assertEqual(public["tests"][0]["actual"], [[3, 4, 5]])

    def test_slot_allows_only_that_slot(self):
        code = "while len(CT_INPUT_1) > 0:\n    CT_OUTPUT_1.append(CT_INPUT_1.pop(0) + 2)  # editable: value.op\n"
        config = make_config(buggy_code=code)
        self.assertIsNone(edit_problem(config, blocks(FIX_CODE)))
        self.assertEqual(edit_problem(config, blocks(FIX_CODE.replace("* 2", "+ 3"))), ("changed", 2))


@NO_SANDBOX
class FixBugPlayTests(TestCase):
    def setUp(self):
        teacher = User.objects.create_user("teacher", password="pw", role=User.Role.TEACHER)
        self.student = User.objects.create_user("student", password="pw")
        activity = Activity.objects.create(owner=teacher, title="A")
        Enrollment.objects.create(student=self.student, activity=activity)
        self.config = make_config()
        self.level = Level(activity=activity, order=1, mode="fix_bug", mode_config=self.config)
        self.level.apply_spec(spec())
        self.level.full_clean()
        self.level.save()
        self.client.force_login(self.student)

    def submit(self, code):
        url = reverse("levels:run", args=[self.level.pk])
        return self.client.post(url, {"program": blocks(code), "view": "code", "code": code}, content_type="application/json").json()

    def test_valid_fix_passes_and_is_logged(self):
        data = self.submit(FIX_CODE)
        self.assertEqual(data["status"], "passed")
        self.assertEqual(data["mode"]["outcome"], "fixed")
        self.assertEqual((data["mode"]["passed"], data["mode"]["total"]), (2, 2))
        self.assertEqual(data["tutor"]["mood"], "happy")
        self.assertTrue(data["progress"]["solved"])
        attempt = Attempt.objects.get()
        self.assertEqual(attempt.result, "passed")
        self.assertEqual(attempt.program, blocks(FIX_CODE))  # the student's fix, not the snippet

    def test_edit_outside_allowed_lines_is_rejected(self):
        # Line 1 (the loop) isn't marked: changing it is refused before any test runs.
        data = self.submit("for _ in range(3):\n    CT_OUTPUT_1.append(CT_INPUT_1.pop(0) * 2)\n")
        self.assertEqual(data["status"], "invalid_program")
        self.assertEqual(data["mode"]["outcome"], "outside")
        self.assertEqual(data["mode"]["line"], 6)  # as numbered in the code view
        self.assertNotIn("tests", data["mode"])
        self.assertIn("line 6", data["tutor"]["text"])
        self.assertIsNotNone(data["failing_block"])  # highlighted (no kick: not an error status)
        attempt = Attempt.objects.get()
        self.assertEqual(diagnose(attempt).error_type, ErrorType.INVALID_PROGRAM)
        self.assertFalse(data["progress"]["solved"])

    def test_adding_a_line_is_rejected(self):
        data = self.submit(FIX_CODE + "CT_OUTPUT_1.append(1)\n")
        self.assertEqual(data["mode"]["outcome"], "outside")
        self.assertIn("don't add or remove lines", data["tutor"]["text"])

    def test_wrong_fix_fails_with_a_hint_not_the_fix(self):
        data = self.submit(FIX_CODE.replace("* 2", "+ 3"))
        self.assertEqual(data["status"], "failed")
        self.assertEqual(data["mode"]["outcome"], "wrong")
        tests = data["mode"]["tests"]
        self.assertEqual([t["passed"] for t in tests], [False, False])
        self.assertEqual(tests[0]["actual"], [[4, 5, 6]])
        text = data["tutor"]["text"]
        self.assertIn("0 of 2 tests pass", text)
        self.assertIn(BUG_HINTS["operator"], text)
        self.assertNotIn("*", text)  # never the fix
        self.assertEqual(diagnose(Attempt.objects.get()).error_type, ErrorType.WRONG_OUTPUT)

    def test_unchanged_program(self):
        data = self.submit(blocks_code := "while len(CT_INPUT_1) > 0:\n    CT_OUTPUT_1.append(CT_INPUT_1.pop(0) + 2)\n")
        self.assertEqual(data["mode"]["outcome"], "unchanged", blocks_code)
        self.assertEqual(data["status"], "failed")

    def test_game_data_has_the_buggy_program_but_not_the_fix(self):
        response = self.client.get(reverse("levels:play", args=[self.level.pk]))
        mode = response.context["game_data"]["mode"]
        self.assertTrue(mode["ui"].endswith("js/game/modes/fix_bug.js"))
        self.assertEqual(mode["snippet"], self.config["buggy"])
        dumped = json.dumps(response.context["game_data"])
        self.assertNotIn("operator", dumped)
        self.assertNotIn('"fix"', dumped)


class FixBugSandboxTests(TestCase):
    """One run through the real sandbox: student fixes are never run in-process."""

    def test_valid_fix_in_the_sandbox(self):
        teacher = User.objects.create_user("teacher", password="pw", role=User.Role.TEACHER)
        level = Level(activity=Activity.objects.create(owner=teacher, title="A"), order=1, mode="fix_bug", mode_config=make_config())
        level.apply_spec(spec())
        level.save()
        result, program, tutor = level.get_mode().evaluate(level.mode_config, level.spec(), {"program": blocks(FIX_CODE)})
        self.assertEqual(result["status"], "passed")
        self.assertEqual(tutor["mood"], "happy")


@NO_SANDBOX
class FixBugEditorTests(TestCase):
    def test_teacher_saves_a_fix_bug_level(self):
        teacher = User.objects.create_user("alice", password="pw", role=User.Role.TEACHER)
        activity = Activity.objects.create(owner=teacher, title="Alice class")
        self.client.force_login(teacher)
        url = reverse("teach:level_create", args=[activity.pk])
        self.assertContains(self.client.get(url), 'value="fix_bug"')
        post = level_post(mode="fix_bug", **{f"mode-fix_bug-{k}": v for k, v in form_data().items()})
        response = self.client.post(url, post)
        self.assertEqual(response.status_code, 302, response.context and response.context["form"].errors)
        level = Level.objects.get()
        self.assertEqual((level.mode, level.mode_config["editable_lines"]), ("fix_bug", [2]))

        bad = level_post(mode="fix_bug", **{f"mode-fix_bug-{k}": v for k, v in form_data(fix_code=FIX_CODE.replace("* 2", "+ 3")).items()})
        response = self.client.post(url, bad)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "the fix doesn")
