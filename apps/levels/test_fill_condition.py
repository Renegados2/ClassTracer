"""fill_condition level mode: config, grading (correct / partly wrong / all wrong), feedback that
never reveals the condition, and the editor + game screen end to end."""

import copy
import json
from unittest import mock

from django.conf import settings
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import User
from apps.activities.models import Activity, Enrollment
from apps.activities.test_teach import level_post
from apps.analytics.models import Attempt
from apps.analytics.profiles import diagnose
from apps.help_ladder import services as ladder
from apps.tutor import ai_service
from contracts.diagnosis import Concept, ErrorType

from .models import Level
from .modes import get_mode
from .modes.fill_condition import condition_text, gaps
from .schema import validate_level

NO_SANDBOX = override_settings(ENGINE_SANDBOX={**settings.ENGINE_SANDBOX, "ENABLED": False})
MODE = get_mode("fill_condition")

LEVEL = {
    "name": "Positives",
    "inputs": {"CT_INPUT_1": [3, -1, 0, 5]},
    "expected_outputs": {"CT_OUTPUT_1": [3, 5]},
    "blocks": [{"type": t} for t in ("while", "if", "set", "variable", "has_input", "read", "write", "compare", "number")],
}
CODE = "while len(CT_INPUT_1) > 0:\n    x = CT_INPUT_1.pop(0)\n    if ...:\n        CT_OUTPUT_1.append(x)\n"
CHOICES = "x > 0* | x >= 0 | x < 0 | x == 0"
CASES = "-4, -2\n7"  # with the level's tapes: 3 cases
# Two gaps: count down while n > 0, writing only the even numbers.
CODE2 = "n = CT_INPUT_1.pop(0)\nwhile ...:\n    if ...:\n        CT_OUTPUT_1.append(n)\n    n = n - 1\n"
LEVEL2 = {
    "name": "Evens down",
    "inputs": {"CT_INPUT_1": [5]},
    "expected_outputs": {"CT_OUTPUT_1": [4, 2]},
    "blocks": [{"type": t} for t in ("while", "if", "set", "variable", "read", "write", "math", "compare", "number")],
}


def spec(level=LEVEL):
    return validate_level(copy.deepcopy(level), check_solution=False)


def config(slots=CHOICES, cases=CASES, code=CODE, level=LEVEL, prompt="Keep the positive numbers."):
    return MODE.config_from_form({"prompt": prompt, "snippet_code": code, "slots_text": slots, "cases_text": cases}, spec(level))


def choice(cfg, text, slot=0):
    """The payload index of a choice, found by its text (choices are sorted for display)."""
    return MODE.public_config(cfg, spec())["slots"][slot]["choices"].index(text)


def grade(cfg, conditions, level=LEVEL):
    result, program, tutor = MODE.evaluate(cfg, spec(level), {"conditions": conditions})
    return result, tutor


# --- grading -------------------------------------------------------------------------------


class GradingTests(SimpleTestCase):
    def setUp(self):
        self.cfg = config()

    def test_correct(self):
        result, tutor = grade(self.cfg, [{"choice": choice(self.cfg, "x > 0")}])
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["mode"]["outcome"], "correct")
        self.assertEqual((result["mode"]["passed"], result["mode"]["total"]), (3, 3))
        self.assertTrue(all(c["passed"] for c in result["mode"]["cases"]))
        self.assertEqual(tutor["mood"], "happy")

    def test_partially_wrong_names_the_failing_case(self):
        # x >= 0 also writes the 0 of case 1, but cases 2 and 3 have no zero.
        result, tutor = grade(self.cfg, [{"choice": choice(self.cfg, "x >= 0")}])
        mode = result["mode"]
        self.assertEqual((result["status"], mode["outcome"]), ("failed", "wrong_condition"))
        self.assertEqual((mode["passed"], mode["total"], mode["failing_case"]), (2, 3, 0))
        self.assertEqual([c["passed"] for c in mode["cases"]], [False, True, True])
        self.assertEqual(mode["cases"][0]["actual"], [[3, 0, 5]])
        self.assertIn("2 of 3", tutor["text"])
        self.assertIn("Case 1", tutor["text"])

    def test_all_wrong(self):
        result, tutor = grade(self.cfg, [{"choice": choice(self.cfg, "x < 0")}])
        mode = result["mode"]
        self.assertEqual(mode["outcome"], "wrong_condition")
        self.assertEqual((mode["passed"], mode["failing_case"]), (0, 0))
        self.assertEqual([c["passed"] for c in mode["cases"]], [False, False, False])
        self.assertIn("None of the 3", tutor["text"])

    def test_incomplete_or_bad_answers(self):
        for conditions in ([], [None], [{}], [{"choice": 99}], [{"choice": True}], [{"choice": "0"}], "x > 0"):
            with self.subTest(conditions=conditions):
                result, _, tutor = MODE.evaluate(self.cfg, spec(), {"conditions": conditions})
                self.assertEqual(result["mode"]["outcome"], "incomplete")
                self.assertEqual(result["mode"]["missing"], [0])
                self.assertEqual(result["status"], "invalid_program")
                self.assertIn("gap 1", tutor["text"])

    def test_wrong_condition_that_loops_forever_is_just_wrong(self):
        # n counts down from 5, so `n < 10` never becomes false: the step limit stops it.
        cfg = config(slots="n > 0* | n < 10", code=CODE2.replace("if ...:", "if (n % 2) == 0:"), cases="", level=LEVEL2)
        result, _ = grade(cfg, [{"choice": MODE.public_config(cfg, spec(LEVEL2))["slots"][0]["choices"].index("n < 10")}], LEVEL2)
        self.assertEqual(result["mode"]["outcome"], "wrong_condition")
        self.assertEqual(result["mode"]["cases"][0]["status"], "step_limit")


class BuilderTests(SimpleTestCase):
    SLOT = "build: x, y | >, >=, <, == | 0, 1 | x > 0"

    def setUp(self):
        self.cfg = config(slots=self.SLOT)
        self.pub = MODE.public_config(self.cfg, spec())["slots"][0]

    def build(self, variable, op, value):
        return {"variable": self.pub["variables"].index(variable), "op": self.pub["operators"].index(op), "value": self.pub["values"].index(value)}

    def test_public_pieces(self):
        self.assertEqual(self.pub, {"block": self.pub["block"], "kind": "builder", "variables": ["x", "y"], "operators": [">", ">=", "<", "=="], "values": ["0", "1"]})

    def test_correct_and_equivalent_conditions_pass(self):
        self.assertEqual(grade(self.cfg, [self.build("x", ">", "0")])[0]["mode"]["outcome"], "correct")
        # Graded by the cases, not by the text: x >= 1 is right for whole numbers too.
        self.assertEqual(grade(self.cfg, [self.build("x", ">=", "1")])[0]["mode"]["outcome"], "correct")

    def test_partially_wrong(self):
        mode = grade(self.cfg, [self.build("x", ">=", "0")])[0]["mode"]
        self.assertEqual((mode["outcome"], mode["passed"], mode["total"]), ("wrong_condition", 2, 3))

    def test_all_wrong_including_an_unset_variable(self):
        mode = grade(self.cfg, [self.build("x", "<", "0")])[0]["mode"]
        self.assertEqual((mode["outcome"], mode["passed"]), ("wrong_condition", 0))
        mode = grade(self.cfg, [self.build("y", ">", "0")])[0]["mode"]  # y never set: NameError in every case
        self.assertEqual((mode["passed"], mode["cases"][0]["error"]), (0, "NameError"))

    def test_half_built_is_incomplete(self):
        answer = self.build("x", ">", "0")
        del answer["value"]
        self.assertEqual(grade(self.cfg, [answer])[0]["mode"]["outcome"], "incomplete")


class TwoGapTests(SimpleTestCase):
    def test_builder_answer_must_fit_the_pieces(self):
        with self.assertRaises(ValidationError) as caught:
            config(slots="n > 0* | n >= 0\nbuild: n | ==, != | 0 | n == 1", code=CODE2, cases="6", level=LEVEL2)
        self.assertIn("slots_text", caught.exception.message_dict)

    def test_blames_the_wrong_gap_only(self):
        cfg = config(slots="n > 0* | n >= 0 | n < 0\n(n % 2) == 0* | (n % 2) == 1", code=CODE2, cases="6\n1", level=LEVEL2)
        pub = MODE.public_config(cfg, spec(LEVEL2))["slots"]
        right_loop = {"choice": pub[0]["choices"].index("n > 0")}
        wrong_if = {"choice": pub[1]["choices"].index("(n % 2) == 1")}
        result, tutor = grade(cfg, [right_loop, wrong_if], LEVEL2)
        self.assertEqual(result["mode"]["gaps"], [1])
        self.assertIn("gap 2", tutor["text"])
        right_if = {"choice": pub[1]["choices"].index("(n % 2) == 0")}
        self.assertEqual(grade(cfg, [right_loop, right_if], LEVEL2)[0]["mode"]["outcome"], "correct")
        missing = grade(cfg, [right_loop], LEVEL2)[0]["mode"]
        self.assertEqual((missing["outcome"], missing["missing"]), ("incomplete", [1]))


# --- the config -----------------------------------------------------------------------------


class ConfigTests(SimpleTestCase):
    def test_valid_config_and_form_round_trip(self):
        cfg = config()
        self.assertEqual(MODE.validate(cfg, spec()), [])
        self.assertEqual(len(gaps(cfg["snippet"])), 1)
        self.assertEqual(cfg["cases"], [{"inputs": [[-4, -2]], "expected": [[]]}, {"inputs": [[7]], "expected": [[7]]}])
        initial = MODE.form_initial(cfg, spec())
        self.assertIn("if ...:", initial["snippet_code"])
        self.assertEqual(config(slots=initial["slots_text"], cases=initial["cases_text"], code=initial["snippet_code"]), cfg)
        builder = config(slots=BuilderTests.SLOT)
        initial = MODE.form_initial(builder, spec())
        self.assertEqual(config(slots=initial["slots_text"], code=initial["snippet_code"]), builder)

    def test_choices_are_shown_sorted_not_in_the_teachers_order(self):
        a = MODE.public_config(config(slots="x > 0* | x >= 0 | x < 0 | x == 0"), spec())
        b = MODE.public_config(config(slots="x == 0 | x < 0 | x >= 0 | x > 0*"), spec())
        self.assertEqual(a, b)

    def form_error(self, field, **kwargs):
        with self.assertRaises(ValidationError) as caught:
            config(**kwargs)
        self.assertIn(field, caught.exception.message_dict)
        return " ".join(caught.exception.message_dict[field])

    def test_form_errors(self):
        self.assertIn("...", self.form_error("snippet_code", code=CODE.replace("...", "x > 0")))
        self.assertIn("1 gap", self.form_error("slots_text", slots=CHOICES + "\nx > 1*"))
        self.assertIn("exactly one", self.form_error("slots_text", slots="x > 0 | x < 0"))
        self.assertIn("exactly one", self.form_error("slots_text", slots="x > 0* | x < 0*"))
        self.assertIn("same", self.form_error("slots_text", slots="x > 0* | x > 0"))
        self.assertIn("gap 1", self.form_error("slots_text", slots="x > 0* | print(x)"))
        self.assertIn("case 2", self.form_error("cases_text", cases="1 ; 2"))  # one input tape only
        self.assertIn("case 2", self.form_error("cases_text", cases='"a"'))  # TypeError with the right condition

    def test_a_wrong_choice_that_passes_every_case_is_refused(self):
        cfg = config(slots="x > 0* | x >= 1 | x < 0", cases="")  # x >= 1 is the same for whole numbers
        issues = [str(i) for i in MODE.validate(cfg, spec())]
        self.assertTrue(any("x >= 1" in i and "tells them apart" in i for i in issues), issues)

    def test_right_conditions_must_give_the_levels_output(self):
        level = {**LEVEL, "expected_outputs": {"CT_OUTPUT_1": [3]}}
        issues = [str(i) for i in MODE.validate(config(level=level), spec(level))]
        self.assertTrue(any("level's tapes" in i for i in issues), issues)

    def test_hand_edited_configs_are_checked(self):
        cfg = config()
        broken = copy.deepcopy(cfg)
        broken["slots"][0]["block"] = "nope"
        self.assertIn("gap", str(MODE.validate(broken, spec())[0]))
        broken = copy.deepcopy(cfg)
        broken["slots"][0]["answer"] = 9
        self.assertIn("answer", str(MODE.validate(broken, spec())[0]))
        broken = copy.deepcopy(cfg)
        broken["cases"][0]["inputs"] = [[1], [2]]
        self.assertIn("cases[0].inputs", str(MODE.validate(broken, spec())[0]))
        self.assertTrue(MODE.validate({"snippet": [], "slots": []}, spec()))


# --- feedback never reveals the condition ----------------------------------------------------


class NoRevealTests(SimpleTestCase):
    def test_public_data_has_no_answer_and_the_gap_stays_empty(self):
        cfg = config()
        public = json.dumps({"config": MODE.public_config(cfg, spec()), "snippet": MODE.snippet(cfg, spec())})
        self.assertNotIn("answer", public)
        self.assertEqual(gaps(MODE.snippet(cfg, spec()))[0]["args"], {})  # the gap is empty

    def test_feedback_names_cases_and_gaps_never_conditions(self):
        cfg = config()
        texts = MODE.public_config(cfg, spec())["slots"][0]["choices"]
        for i in range(len(texts)):
            result, tutor = grade(cfg, [{"choice": i}])
            feedback = json.dumps([tutor, {k: v for k, v in result["mode"].items() if k != "cases"}, result["error"]])
            for text in texts:
                self.assertNotIn(text, feedback)
            self.assertNotIn("answer", json.dumps(result))


# --- end to end ------------------------------------------------------------------------------


@NO_SANDBOX
class PlayTests(TestCase):
    def setUp(self):
        teacher = User.objects.create_user("teacher", password="pw", role=User.Role.TEACHER)
        self.student = User.objects.create_user("student", password="pw")
        activity = Activity.objects.create(owner=teacher, title="A")
        Enrollment.objects.create(student=self.student, activity=activity)
        self.cfg = config()
        self.level = Level(activity=activity, order=1, mode="fill_condition", mode_config=self.cfg)
        self.level.apply_spec(spec())
        self.level.full_clean()
        self.level.save()
        self.client.force_login(self.student)

    def submit(self, text):
        url = reverse("levels:run", args=[self.level.pk])
        payload = {"program": [], "conditions": [{"choice": choice(self.cfg, text)}] if text else []}
        return self.client.post(url, payload, content_type="application/json").json()

    def test_game_data_has_pieces_and_cases_not_the_answer(self):
        page = self.client.get(reverse("levels:play", args=[self.level.pk]))
        self.assertEqual(page.status_code, 200)
        mode = page.context["game_data"]["mode"]
        self.assertTrue(mode["ui"].endswith("js/game/modes/fill_condition.js"))
        self.assertEqual(len(mode["config"]["cases"]), 3)
        self.assertNotIn('"answer"', json.dumps(page.context["game_data"]))

    def test_correct_solves_the_level(self):
        data = self.submit("x > 0")
        self.assertEqual((data["status"], data["mode"]["outcome"]), ("passed", "correct"))
        self.assertTrue(data["progress"]["solved"])
        attempt = Attempt.objects.get()
        self.assertEqual(attempt.program, self.cfg["snippet"])  # the gaps, not the answer
        self.assertIsNone(attempt.layout)

    def test_wrong_condition_is_logged_with_its_failing_case(self):
        data = self.submit("x >= 0")
        self.assertEqual((data["mode"]["outcome"], data["mode"]["failing_case"]), ("wrong_condition", 0))
        self.assertFalse(data["progress"]["solved"])
        attempt = Attempt.objects.get()
        # Until contracts.diagnosis has WRONG_CONDITION, a wrong condition is a WRONG_OUTPUT.
        self.assertEqual(diagnose(attempt).error_type, ErrorType.WRONG_OUTPUT)
        self.assertIn(Concept.CONDITIONAL, diagnose(attempt).concepts)
        self.assertEqual(ladder.error_type_of(attempt), ErrorType.WRONG_OUTPUT)

    def test_incomplete_is_unconnected_blocks(self):
        self.assertEqual(self.submit("")["mode"]["outcome"], "incomplete")
        self.assertEqual(diagnose(Attempt.objects.get()).error_type, ErrorType.UNCONNECTED_BLOCKS)

    @override_settings(AI_ENABLED=True)
    def test_ladder_hints_never_reveal_the_condition(self):
        texts = MODE.public_config(self.cfg, spec())["slots"][0]["choices"]
        for _ in range(ladder.hint_after()):
            self.submit("x >= 0")
            self.client.post(reverse("help_ladder:observe", args=[self.level.pk]))
        with mock.patch.object(ai_service, "get_hint", wraps=ai_service.get_hint) as ai:
            response = self.client.post(reverse("help_ladder:hint", args=[self.level.pk]))
        self.assertEqual(response.status_code, 200)
        hint = response.json()["hint"]["text"]
        for text in texts:
            self.assertNotIn(text, hint)
        diagnosis = ai.call_args.args[1]
        for text in texts:
            self.assertNotIn(text, json.dumps(diagnosis.to_dict()))


@NO_SANDBOX
class EditorTests(TestCase):
    def setUp(self):
        teacher = User.objects.create_user("alice", password="pw", role=User.Role.TEACHER)
        self.activity = Activity.objects.create(owner=teacher, title="Alice class")
        self.client.force_login(teacher)

    def post(self, **overrides):
        data = level_post(
            name="Positives",
            inputs="3, -1, 0, 5",
            outputs="3, 5",
            solution_code=CODE.replace("...", "x > 0"),
            b_if="on", b_if_label="if",
            b_set="on", b_set_label="set",
            b_variable="on", b_variable_label="variable",
            b_compare="on", b_compare_label="compare",
            **{
                "mode": "fill_condition",
                "mode-fill_condition-prompt": "Keep the positive numbers.",
                "mode-fill_condition-snippet_code": CODE,
                "mode-fill_condition-slots_text": CHOICES,
                "mode-fill_condition-cases_text": CASES,
                **overrides,
            },
        )
        return self.client.post(reverse("teach:level_create", args=[self.activity.pk]), data)

    def test_teacher_creates_and_reopens_a_fill_condition_level(self):
        response = self.post()
        self.assertEqual(response.status_code, 302, response.context and (response.context["form"].errors, response.context["form"].mode_forms["fill_condition"].errors))
        level = Level.objects.get()
        self.assertEqual(level.mode, "fill_condition")
        self.assertEqual(len(level.mode_config["cases"]), 2)
        edit = self.client.get(reverse("teach:level_edit", args=[level.pk]))
        self.assertContains(edit, "if ...:")
        self.assertContains(edit, "x &gt; 0*")

    def test_bad_settings_block_saving(self):
        response = self.post(**{"mode-fill_condition-slots_text": "x > 0 | x < 0"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("slots_text", response.context["form"].mode_forms["fill_condition"].errors)
        self.assertFalse(Level.objects.exists())


class ConditionTextTests(SimpleTestCase):
    def test_condition_text(self):
        cfg = config(slots="(x > 0) and (x < 10)* | x > 0", cases="12")
        self.assertIn("(x > 0) and (x < 10)", [condition_text(c) for c in cfg["slots"][0]["choices"]])
