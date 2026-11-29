"""The predict_output level mode (apps/levels/modes/predict_output.py)."""

from django.conf import settings
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import User
from apps.activities.models import Activity, Enrollment
from apps.activities.test_teach import level_post
from apps.analytics.models import Attempt
from apps.analytics.profiles import diagnose
from apps.help_ladder import services as ladder
from apps.engine import blocks as B
from apps.engine.pycode import from_python
from contracts.diagnosis import Concept, ErrorType, error_type_for

from .models import Level
from .modes import get_mode
from .modes.predict_output import COMPREHENSION_ERROR, concept_for, normalize_value, split_values
from .schema import validate_level

NO_SANDBOX = override_settings(ENGINE_SANDBOX={**settings.ENGINE_SANDBOX, "ENABLED": False})

RUNNING_TOTAL = (
    "total = 0\n"
    "while len(CT_INPUT_1) > 0:\n"
    "    x = CT_INPUT_1.pop(0)\n"
    "    total = total + x\n"
    "    CT_OUTPUT_1.append(total)\n"
)  # on [3, 1, 4] writes 3, 4, 8

LEVEL = {
    "name": "Predict",
    "inputs": {"CT_INPUT_1": [3, 1, 4]},
    "expected_outputs": {"CT_OUTPUT_1": [0]},  # not the snippet's output: the game screen shows it
    "blocks": [{"type": t} for t in B.BLOCKS],
}


def spec():
    return validate_level(LEVEL, check_solution=False)


def program(code):
    return from_python(code, n_inputs=1, n_outputs=1)[0]


def config(code=RUNNING_TOTAL, **extra):
    return {"snippet": program(code), "answer_type": "final", **extra}


MODE = get_mode("predict_output")


def check(cfg, **data):
    return MODE.check(cfg, spec(), data)


class NormalizeTests(SimpleTestCase):
    def test_values(self):
        self.assertEqual(normalize_value("  Hello   World "), "hello world")
        self.assertEqual(normalize_value('"Hi"'), "hi")
        self.assertEqual(normalize_value(True), "true")
        self.assertEqual(normalize_value(4), "4")
        self.assertNotEqual(normalize_value(4.0), normalize_value(4))  # types still matter

    def test_list_formats(self):
        for text in ("3, 4, 8", "[3,4,8]", "(3, 4, 8)", " 3  4\t8 ", "3 ,4 , 8"):
            with self.subTest(text=text):
                self.assertEqual(split_values(text), ["3", "4", "8"])
        self.assertEqual(split_values('"a, b", c'), ["a, b", "c"])
        self.assertEqual(split_values("[]"), [])
        self.assertEqual(split_values(""), [])


class FinalAnswerTests(SimpleTestCase):
    def test_exact_match(self):
        outcome = check(config(), answer=["3, 4, 8"])
        self.assertEqual(outcome.name, "correct")

    def test_normalized_match(self):
        for answer in (["[3,4,8]"], ["  3 4   8 "], "3, 4, 8"):
            with self.subTest(answer=answer):
                self.assertEqual(check(config(), answer=answer).name, "correct")
        text = config('CT_OUTPUT_1.append("Hello World")\n')
        self.assertEqual(check(text, answer=["'hello   WORLD'"]).name, "correct")

    def test_wrong_value_reports_the_step_and_concept(self):
        outcome = check(config(), answer=["3, 5, 8"])
        self.assertEqual(outcome.name, "misread")
        self.assertEqual(outcome.details["step"], 2)
        self.assertEqual(outcome.details["where"], "value 2 of CT_OUTPUT_1")
        self.assertEqual(outcome.details["concept"], Concept.LOOP)
        self.assertEqual(outcome.details["error_type"], "comprehension_error")
        self.assertNotIn("4", outcome.message)  # the expected value is never shown

    def test_missing_and_extra_values(self):
        self.assertEqual(check(config(), answer=["3, 4"]).details["step"], 3)
        self.assertEqual(check(config(), answer=["3, 4, 8, 12"]).details["step"], 4)

    def test_blank(self):
        self.assertEqual(check(config(), answer=["  "]).name, "blank")
        self.assertEqual(check(config()).name, "blank")

    def test_expected_comes_from_the_engine_on_the_configured_inputs(self):
        cfg = config(inputs=[[10, 20]])
        self.assertEqual(check(cfg, answer=["10, 30"]).name, "correct")
        self.assertEqual(check(cfg, answer=["3, 4, 8"]).name, "misread")


class StepTableTests(SimpleTestCase):
    def steps(self, *track):
        return config(answer_type="steps", track=list(track))

    def test_exact_table(self):
        table = [["0"], ["3"], ["4"], ["8"]]
        self.assertEqual(check(self.steps("total"), table=table).name, "correct")

    def test_normalized_table_and_trailing_empty_rows(self):
        table = [[" 0 "], ["3"], ["4 "], ["8"], [""], [""]]
        self.assertEqual(check(self.steps("total"), table=table).name, "correct")
        # Two variables; a row may also be typed as one "x, total" string.
        table = [["", "0"], "3, 0", ["3", "3"], ["1", "3"], ["1", "4"], ["4", "4"], ["4", "8"]]
        self.assertEqual(check(self.steps("x", "total"), table=table).name, "correct")

    def test_wrong_step(self):
        outcome = check(self.steps("total"), table=[["0"], ["3"], ["5"], ["8"]])
        self.assertEqual(outcome.name, "misread")
        self.assertEqual(outcome.details["step"], 3)
        self.assertEqual(outcome.details["where"], "step 3 of the table")
        self.assertEqual(outcome.details["concept"], Concept.LOOP)

    def test_missing_row(self):
        self.assertEqual(check(self.steps("total"), table=[["0"], ["3"], ["4"]]).details["step"], 4)

    def test_blank_table(self):
        self.assertEqual(check(self.steps("total"), table=[["", ""]]).name, "blank")


class ConceptTests(SimpleTestCase):
    def blame(self, code, block_type):
        snippet = program(code)
        block = next(b for b in _walk(snippet) if b["type"] == block_type)
        return concept_for(snippet, block["id"])

    def test_innermost_control_wins(self):
        code = "x = CT_INPUT_1.pop(0)\nif x > 2:\n    CT_OUTPUT_1.append(1)\nelse:\n    CT_OUTPUT_1.append(2)\n"
        self.assertEqual(self.blame(code, "write"), Concept.CONDITIONAL)
        self.assertEqual(self.blame(RUNNING_TOTAL, "write"), Concept.LOOP)

    def test_own_parts_outside_control(self):
        self.assertEqual(self.blame("CT_OUTPUT_1.append(7 // 2)\n", "write"), Concept.OPERATOR)
        self.assertEqual(self.blame("y = 5\nCT_OUTPUT_1.append(y)\n", "set"), Concept.VARIABLE)
        self.assertEqual(self.blame("CT_OUTPUT_1.append(5)\n", "write"), Concept.SEQUENCE)


def _walk(nodes):
    for node in nodes:
        yield node
        yield from _walk([c for c in node.get("args", {}).values() if isinstance(c, dict)])
        for body in B.BLOCKS[node["type"]].bodies:
            yield from _walk(node.get(body) or [])


class ConfigTests(SimpleTestCase):
    def test_valid(self):
        self.assertEqual(MODE.validate(config(), spec()), [])
        self.assertEqual(MODE.validate(config(answer_type="steps", track=["total"]), spec()), [])

    def test_expected_output_can_not_be_typed(self):
        issues = MODE.validate(config(expected=[[3, 4, 8]]), spec())
        self.assertEqual([i.path for i in issues], ["expected"])

    def test_snippet_must_run_cleanly(self):
        issues = MODE.validate(config("CT_OUTPUT_1.append(1 // 0)\n"), spec())
        self.assertIn("ZeroDivisionError", str(issues[0]))

    def test_level_tapes_must_not_reveal_the_answer(self):
        issues = MODE.validate(config("CT_OUTPUT_1.append(0)\n"), spec())
        self.assertIn("game screen", str(issues[0]))

    def test_step_table_needs_known_variables(self):
        self.assertEqual(MODE.validate(config(answer_type="steps"), spec())[0].path, "track")
        self.assertIn("never sets", str(MODE.validate(config(answer_type="steps", track=["nope"]), spec())[0]))

    def test_public_config_has_no_answer(self):
        public = MODE.public_config(config(prompt="What is written?"), spec())
        self.assertEqual(public, {"answer_type": "final", "outputs": ["CT_OUTPUT_1"], "prompt": "What is written?"})


class ErrorTypeTests(SimpleTestCase):
    def test_misread_is_a_comprehension_error(self):
        result, logged, tutor = MODE.evaluate(config(), spec(), {"answer": ["1, 2, 3"]})
        self.assertEqual(error_type_for(result), COMPREHENSION_ERROR)
        self.assertEqual(COMPREHENSION_ERROR, getattr(ErrorType, "COMPREHENSION_ERROR", ErrorType.WRONG_OUTPUT))
        self.assertEqual(result["mode"]["concept"], "loop")
        self.assertEqual(logged, config()["snippet"])
        self.assertIn("loop", tutor["text"])  # a conceptual hint
        self.assertNotIn("8", tutor["text"])

    def test_correct_passes(self):
        result, _, _ = MODE.evaluate(config(), spec(), {"answer": ["3, 4, 8"]})
        self.assertIsNone(error_type_for(result))


@NO_SANDBOX
class PlayTests(TestCase):
    def setUp(self):
        teacher = User.objects.create_user("teacher", password="pw", role=User.Role.TEACHER)
        self.student = User.objects.create_user("student", password="pw")
        activity = Activity.objects.create(owner=teacher, title="A")
        Enrollment.objects.create(student=self.student, activity=activity)
        self.level = Level(activity=activity, order=1, mode="predict_output", mode_config=config(answer_type="steps", track=["total"]))
        self.level.apply_spec(spec())
        self.level.full_clean()
        self.level.save()
        self.client.force_login(self.student)

    def run_level(self, **data):
        url = reverse("levels:run", args=[self.level.pk])
        return self.client.post(url, {"program": [], **data}, content_type="application/json").json()

    def test_game_page_has_the_mode_but_not_the_answer(self):
        page = self.client.get(reverse("levels:play", args=[self.level.pk]))
        self.assertContains(page, "modes/predict_output.js")
        mode = page.context["game_data"]["mode"]
        self.assertEqual(mode["config"], {"answer_type": "steps", "outputs": ["CT_OUTPUT_1"], "track": ["total"]})

    def test_wrong_step_is_logged(self):
        data = self.run_level(table=[["0"], ["4"]])
        self.assertEqual((data["mode"]["outcome"], data["mode"]["step"]), ("misread", 2))
        self.assertFalse(data["success"])
        attempt = Attempt.objects.get()
        self.assertEqual(diagnose(attempt).error_type, COMPREHENSION_ERROR)
        self.assertEqual(ladder.error_type_of(attempt), COMPREHENSION_ERROR)
        self.assertNotIn("4", data["tutor"]["text"])  # the hint never gives the expected value

    def test_right_table_solves_the_level(self):
        data = self.run_level(table=[["0"], ["3"], ["4"], ["8"]])
        self.assertTrue(data["success"])
        self.assertTrue(data["progress"]["solved"])


@NO_SANDBOX
class EditorTests(TestCase):
    def setUp(self):
        teacher = User.objects.create_user("alice", password="pw", role=User.Role.TEACHER)
        self.activity = Activity.objects.create(owner=teacher, title="A")
        self.client.force_login(teacher)
        self.url = reverse("teach:level_create", args=[self.activity.pk])

    def post(self, **overrides):
        return self.client.post(self.url, level_post(**{
            "mode": "predict_output",
            "mode-predict_output-snippet_code": "while len(CT_INPUT_1) > 0:\n    CT_OUTPUT_1.append(CT_INPUT_1.pop(0) + 1)\n",
            "mode-predict_output-inputs": "5, 7",
            "mode-predict_output-answer_type": "final",
            **overrides,
        }))

    def test_saves_config_without_any_expected_answer(self):
        response = self.post()
        self.assertEqual(response.status_code, 302, response.context and response.context["form"].mode_forms["predict_output"].errors)
        level = Level.objects.get()
        self.assertEqual(level.mode, "predict_output")
        self.assertEqual(set(level.mode_config), {"snippet", "inputs", "answer_type"})
        self.assertEqual(level.mode_config["inputs"], [[5, 7]])
        edit = self.client.get(reverse("teach:level_edit", args=[level.pk]))
        self.assertContains(edit, "CT_INPUT_1.pop(0) + 1")

    def test_snippet_that_fails_is_refused(self):
        response = self.post(**{"mode-predict_output-snippet_code": "CT_OUTPUT_1.append(CT_INPUT_1.pop(0) // 0)\n"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("snippet_code", response.context["form"].mode_forms["predict_output"].errors)
        self.assertFalse(Level.objects.exists())
