"""The fix_bug level mode: config, the "only marked parts" rule, judging and logging."""

import copy

from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import User
from apps.activities.models import Activity, Enrollment
from apps.activities.test_teach import level_post
from apps.analytics.models import Attempt
from apps.analytics.profiles import diagnose
from apps.engine.pycode import from_python
from apps.help_ladder import services as ladder
from contracts.diagnosis import ErrorType

from .models import Level
from .modes import get_mode
from .modes.fix_bug import _editable_map, changed_outside
from .schema import validate_level
from .test_modes import NO_SANDBOX
from .tests import VALID

# Doubles the input, but the bug adds instead of multiplying (operator bug): 1, 2, 3 -> 3, 4, 5.
BUGGY_CODE = "while len(CT_INPUT_1) > 0:\n    CT_OUTPUT_1.append(CT_INPUT_1.pop(0) + 2)  # fix: value\n"
FIXED_CODE = "while len(CT_INPUT_1) > 0:\n    CT_OUTPUT_1.append(CT_INPUT_1.pop(0) * 2)\n"
WRONG_CODE = "while len(CT_INPUT_1) > 0:\n    CT_OUTPUT_1.append(CT_INPUT_1.pop(0) + 1)\n"
# Fixes the value but also writes it twice: a change outside the marked slot.
OUTSIDE_CODE = (
    "while len(CT_INPUT_1) > 0:\n"
    "    CT_OUTPUT_1.append(CT_INPUT_1.pop(0) * 2)\n"
    "    CT_OUTPUT_1.append(0)\n"
)
TESTS_TEXT = "5, 0 => 10, 0\n[] => []"
MODE = get_mode("fix_bug")


def spec():
    return validate_level(copy.deepcopy(VALID), check_solution=False)


def program(code):
    return from_python(code, n_inputs=1, n_outputs=1)[0]


def form_config(code=BUGGY_CODE, tests=TESTS_TEXT, bug_type="operator"):
    return MODE.config_from_form({"bug_type": bug_type, "snippet_code": code, "tests": tests}, spec())


class FixBugConfigTests(SimpleTestCase):
    def test_markers_become_editable_slots(self):
        config = form_config()
        write = config["snippet"][0]["body"][0]
        self.assertEqual(config["editable"], [{"block": write["id"], "slot": "value"}])
        self.assertEqual(config["tests"], [{"inputs": [[5, 0]], "expected": [[10, 0]]}, {"inputs": [[]], "expected": [[]]}])
        self.assertEqual(MODE.validate(config, spec()), [])

    def test_whole_line_marker(self):
        config = form_config(code=BUGGY_CODE.replace("# fix: value", "# fix"))
        self.assertEqual(list(config["editable"][0]), ["block"])  # no slot = the whole line
        self.assertEqual(MODE.validate(config, spec()), [])

    def test_editor_round_trip_puts_the_markers_back(self):
        initial = MODE.form_initial(form_config(), spec())
        self.assertIn("# fix: value", initial["snippet_code"])
        self.assertEqual(initial["tests"], "5, 0 => 10, 0\n[] => []")

    def test_rejects_configs_that_cannot_work(self):
        def messages(config):
            return " | ".join(str(issue) for issue in MODE.validate(config, spec()))

        no_marker = BUGGY_CODE.replace("  # fix: value", "")
        with self.assertRaises(Exception):
            form_config(code=no_marker)
        good = form_config()
        fixed = program(FIXED_CODE)
        already_fixed = {**good, "snippet": fixed, "editable": [{"block": fixed[0]["body"][0]["id"], "slot": "value"}]}
        self.assertIn("no bug to find", messages(already_fixed))
        self.assertIn("has no slot 'condition'", messages({**good, "editable": [{**good["editable"][0], "slot": "condition"}]}))
        self.assertIn("is not in the buggy program", messages({**good, "editable": [{"block": "nope"}]}))
        self.assertIn("needs 1 input tape(s)", messages({**good, "tests": [{"inputs": [], "expected": [[1]]}]}))
        self.assertIn("the level's solution fails test 2", messages({**good, "tests": [{"inputs": [[1]], "expected": [[3]]}]}))

    def test_public_config_shows_expected_vs_actual_never_the_fix(self):
        public = MODE.public_config(form_config(), spec())
        self.assertEqual(public["bug_label"], "Wrong operator")
        self.assertEqual(public["tests"][0], {"inputs": [[1, 2, 3]], "expected": [[2, 4, 6]], "actual": [[3, 4, 5]], "error": None})
        self.assertEqual([t["actual"] for t in public["tests"][1:]], [[[7, 2]], [[]]])
        self.assertEqual(public["editable"][0]["line"], 7)  # line 2 of the program, after the 5-line tape header
        self.assertNotIn("snippet", public)


class ChangedOutsideTests(SimpleTestCase):
    def setUp(self):
        self.config = form_config()
        self.editable = _editable_map(self.config)

    def check(self, code):
        return changed_outside(self.config["snippet"], program(code), self.editable)

    def test_changes_inside_the_slot_are_allowed_whatever_the_ids(self):
        self.assertIsNone(self.check(FIXED_CODE))  # from_python numbers ids afresh
        self.assertIsNone(self.check(WRONG_CODE))
        self.assertIsNone(self.check(BUGGY_CODE))

    def test_changes_elsewhere_are_found(self):
        loop = self.config["snippet"][0]["id"]
        self.assertEqual(self.check(OUTSIDE_CODE), loop)  # extra statement in the loop body
        self.assertIsNotNone(self.check("CT_OUTPUT_1.append(CT_INPUT_1.pop(0) * 2)\n"))  # loop removed
        self.assertIsNotNone(self.check(FIXED_CODE.replace("len(CT_INPUT_1) > 0", "1 == 1")))  # condition not marked


@NO_SANDBOX
class FixBugPlayTests(TestCase):
    def setUp(self):
        teacher = User.objects.create_user("teacher", password="pw", role=User.Role.TEACHER)
        self.student = User.objects.create_user("student", password="pw")
        activity = Activity.objects.create(owner=teacher, title="A")
        Enrollment.objects.create(student=self.student, activity=activity)
        self.level = Level(activity=activity, order=1, mode="fix_bug", mode_config=form_config())
        self.level.apply_spec(spec())
        self.level.full_clean()
        self.level.save()
        self.client.force_login(self.student)

    def submit(self, code):
        url = reverse("levels:run", args=[self.level.pk])
        return self.client.post(url, {"program": program(code)}, content_type="application/json").json()

    def test_valid_fix_passes_every_test(self):
        data = self.submit(FIXED_CODE)
        self.assertEqual(data["status"], "passed")
        self.assertEqual(data["mode"]["outcome"], "fixed")
        self.assertEqual([t["passed"] for t in data["mode"]["tests"]], [True, True, True])
        self.assertTrue(data["trace"])  # the real engine run of test 1, replayed on the belts
        self.assertTrue(data["progress"]["solved"])
        attempt = Attempt.objects.get()
        self.assertEqual(attempt.result, "passed")
        self.assertIsNone(diagnose(attempt).error_type)

    def test_edit_outside_the_marked_slot_is_rejected_without_running(self):
        data = self.submit(OUTSIDE_CODE)
        self.assertEqual(data["status"], "invalid_program")
        self.assertEqual(data["mode"], {"name": "fix_bug", "outcome": "edited_elsewhere", "tests": []})
        self.assertIn("Only the highlighted parts may change", data["tutor"]["text"])
        attempt = Attempt.objects.get()
        self.assertEqual(diagnose(attempt).error_type, ErrorType.INVALID_PROGRAM)
        self.assertFalse(data["progress"]["solved"])

    def test_wrong_fix_is_wrong_output_with_a_reasoning_hint(self):
        data = self.submit(WRONG_CODE)
        self.assertEqual(data["status"], "failed")
        self.assertEqual((data["mode"]["outcome"], data["mode"]["test"]), ("wrong_output", 1))
        text = data["tutor"]["text"]
        self.assertIn("work out by hand", text)  # how to reason about an operator bug...
        self.assertNotIn("*", text)  # ...never the fix
        attempt = Attempt.objects.get()
        self.assertEqual(diagnose(attempt).error_type, ErrorType.WRONG_OUTPUT)
        self.assertEqual(ladder.error_type_of(attempt), ErrorType.WRONG_OUTPUT)

    def test_failure_on_a_later_test_names_it(self):
        # Level tapes 1 -> 2. "+ 1" passes that, but test 2 (3 -> 6) catches it.
        level_spec = validate_level({**copy.deepcopy(VALID), "inputs": {"CT_INPUT_1": [1]}, "expected_outputs": {"CT_OUTPUT_1": [2]}})
        self.level.apply_spec(level_spec)
        self.level.mode_config = MODE.config_from_form({"bug_type": "operator", "snippet_code": BUGGY_CODE, "tests": "3 => 6"}, level_spec)
        self.level.full_clean()
        self.level.save()
        data = self.submit(WRONG_CODE)
        self.assertEqual(data["status"], "failed")
        self.assertEqual(data["mode"]["test"], 2)
        self.assertEqual([(t["test"], t["passed"]) for t in data["mode"]["tests"]], [(1, True), (2, False)])
        self.assertIn("test 2", data["tutor"]["text"])
        self.assertEqual(diagnose(Attempt.objects.get()).error_type, ErrorType.WRONG_OUTPUT)

    def test_game_data_has_tests_and_marks_not_the_fix(self):
        game = self.client.get(reverse("levels:play", args=[self.level.pk])).context["game_data"]
        self.assertTrue(game["mode"]["ui"].endswith("js/game/modes/fix_bug.js"))
        self.assertEqual(game["mode"]["snippet"], self.level.mode_config["snippet"])
        self.assertEqual(game["mode"]["config"]["tests"][0]["actual"], [[3, 4, 5]])


@NO_SANDBOX
class FixBugEditorTests(TestCase):
    def setUp(self):
        teacher = User.objects.create_user("alice", password="pw", role=User.Role.TEACHER)
        self.activity = Activity.objects.create(owner=teacher, title="Alice class")
        self.client.force_login(teacher)

    def test_teacher_creates_a_fix_bug_level(self):
        url = reverse("teach:level_create", args=[self.activity.pk])
        post = level_post(**{"mode": "fix_bug", "mode-fix_bug-bug_type": "operator", "mode-fix_bug-snippet_code": BUGGY_CODE, "mode-fix_bug-tests": TESTS_TEXT})
        self.assertContains(self.client.get(url), 'value="fix_bug"')  # not a demo mode: always offered
        response = self.client.post(url, post)
        self.assertEqual(response.status_code, 302, response.context and response.context["form"].mode_forms["fix_bug"].errors)
        level = Level.objects.get()
        self.assertEqual((level.mode, level.mode_config["bug_type"]), ("fix_bug", "operator"))
        self.assertContains(self.client.get(reverse("teach:level_edit", args=[level.pk])), "# fix: value")

    def test_missing_marker_is_a_form_error(self):
        url = reverse("teach:level_create", args=[self.activity.pk])
        post = level_post(**{"mode": "fix_bug", "mode-fix_bug-bug_type": "operator", "mode-fix_bug-snippet_code": FIXED_CODE})
        response = self.client.post(url, post)
        self.assertEqual(response.status_code, 200)
        self.assertIn("snippet_code", response.context["form"].mode_forms["fix_bug"].errors)
        self.assertFalse(Level.objects.exists())
