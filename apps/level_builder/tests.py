import random
import sys
from contextlib import ExitStack, contextmanager
from unittest import mock

from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import User
from apps.activities.models import Activity
from apps.engine.pycode import PythonConversionError
from apps.levels.models import Level

from . import ai, services
from .ranges import INT, TEXT, InputRange

IN_PROCESS = {"ENABLED": False, "TIMEOUT_SECONDS": 2, "MEMORY_LIMIT_MB": 128, "MAX_STEPS": 10000, "MAX_OUTPUT_ITEMS": 1000}

DOUBLE = "while len(CT_INPUT_1) > 0:\n    CT_OUTPUT_1.append(CT_INPUT_1.pop(0) * 2)\n"
NOT_BLOCKS = "def double(x):\n    return x * 2\nfor v in CT_INPUT_1:\n    print(double(v))\n"


@contextmanager
def without_ai_service():
    """As if apps/tutor/ai_service.py didn't exist, even if another test imported it."""
    import apps.tutor

    with ExitStack() as stack:
        stack.enter_context(mock.patch.dict(sys.modules, {"apps.tutor.ai_service": None}))
        if hasattr(apps.tutor, "ai_service"):
            stack.enter_context(mock.patch.object(apps.tutor, "ai_service", None))
        yield


class FakeAI:
    """Stands in for ai_service.propose_level; returns the replies in order."""

    def __init__(self, *solutions, statement="Double every number.", inputs=None, extra=None):
        self.solutions = list(solutions)
        self.statement = statement
        self.inputs = inputs if inputs is not None else []
        self.extra = extra or {}
        self.prompts: list[str] = []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        solution = self.solutions[min(len(self.prompts), len(self.solutions)) - 1]
        return {"statement": self.statement, "solution_py": solution, "inputs": self.inputs, **self.extra}


class RangeTests(SimpleTestCase):
    def test_int_range_respects_bounds_and_length(self):
        values = InputRange(INT, -3, 4, 30).generate(random.Random(1))
        self.assertEqual(len(values), 30)
        self.assertTrue(all(type(v) is int and -3 <= v <= 4 for v in values))

    def test_text_range_bounds_letters(self):
        values = InputRange(TEXT, 2, 3, 10).generate(random.Random(1))
        self.assertTrue(all(isinstance(v, str) and 2 <= len(v) <= 3 and v.isalpha() for v in values))

    def test_same_seed_same_values(self):
        r = InputRange(INT, 0, 100, 8)
        self.assertEqual(r.generate(random.Random(7)), r.generate(random.Random(7)))

    def test_problems(self):
        self.assertTrue(InputRange(INT, 5, 1, 3).problems())
        self.assertTrue(InputRange(INT, 0, 1, 999).problems())
        self.assertTrue(InputRange(TEXT, 0, 3, 3).problems())
        self.assertTrue(InputRange("float", 0, 1, 1).problems())
        self.assertEqual(InputRange().problems(), [])

    def test_infer_ranges_from_ai_inputs(self):
        self.assertEqual(ai.infer_ranges([[3, 1, 2]]), [InputRange(INT, 1, 3, 3)])
        self.assertEqual(ai.infer_ranges([["ab", "c"]]), [InputRange(TEXT, 1, 2, 2)])
        self.assertIsNone(ai.infer_ranges([[1, "a"]]))
        self.assertIsNone(ai.infer_ranges("nope"))


class BlockExtractionTests(SimpleTestCase):
    def test_while_read_write_math(self):
        self.assertEqual(services.derive_blocks(DOUBLE, 1), ["write", "while", "number", "math", "read", "has_input"])

    def test_nested_bodies_and_else_are_walked(self):
        source = (
            "total = 0\n"
            "for _ in range(3):\n"
            "    x = CT_INPUT_1.pop(0)\n"
            "    if x > 0 and not (x == 5):\n"
            "        total += x\n"
            "    else:\n"
            "        CT_OUTPUT_2.append(\"skip\")\n"
            "CT_OUTPUT_1.append(total)\n"
        )
        self.assertEqual(
            services.derive_blocks(source, 1),
            ["set", "write", "if", "repeat", "number", "text", "variable", "math", "compare", "logic", "not", "read"],
        )
        self.assertEqual(services.count_output_tapes(source), 2)

    def test_unused_blocks_are_not_enabled(self):
        blocks = services.derive_blocks("CT_OUTPUT_1.append(7)\n", 0)
        self.assertEqual(blocks, ["write", "number"])

    def test_non_convertible_raises(self):
        with self.assertRaises(PythonConversionError):
            services.derive_blocks(NOT_BLOCKS, 1)

    def test_solution_without_output_is_rejected(self):
        with self.assertRaises(PythonConversionError):
            services.convert_solution("x = CT_INPUT_1.pop(0)\n", 1)

    def test_reading_a_tape_without_a_range_is_rejected(self):
        with self.assertRaises(PythonConversionError):
            services.convert_solution("CT_OUTPUT_1.append(CT_INPUT_2.pop(0))\n", 1)


class ProposeTests(SimpleTestCase):
    def test_valid_proposal(self):
        fake = FakeAI(DOUBLE, extra={"expected_outputs": {"CT_OUTPUT_1": [999]}})
        result = services.propose("Double each number", [InputRange(INT, 0, 9, 4)], proposer=fake)
        self.assertTrue(result.ok)
        self.assertEqual(result.attempts, 1)
        self.assertEqual(len(fake.prompts), 1)
        self.assertIn("Double each number", fake.prompts[0])
        self.assertIn("CT_INPUT_1: 4 whole numbers from 0 to 9", fake.prompts[0])
        self.assertEqual(result.proposal.solution_py, DOUBLE)
        self.assertEqual(result.proposal.name, "Double every number")
        self.assertEqual(result.ranges, [InputRange(INT, 0, 9, 4)])

    def test_non_convertible_is_retried_once_then_discarded(self):
        fake = FakeAI(NOT_BLOCKS)
        result = services.propose("Double each number", [InputRange()], proposer=fake)
        self.assertFalse(result.ok)
        self.assertIsNone(result.proposal)
        self.assertEqual(len(fake.prompts), 2)
        self.assertEqual(len(result.rejected), 2)
        self.assertNotIn("rejected", fake.prompts[0])
        self.assertIn("rejected", fake.prompts[1])
        self.assertIn("functions (`def`) have no block", fake.prompts[1])

    def test_retry_can_succeed(self):
        fake = FakeAI(NOT_BLOCKS, DOUBLE)
        result = services.propose("Double each number", [InputRange()], proposer=fake)
        self.assertTrue(result.ok)
        self.assertEqual(result.attempts, 2)

    def test_empty_solution_counts_as_invalid(self):
        fake = FakeAI("", "")
        self.assertFalse(services.propose("x", [InputRange()], proposer=fake).ok)
        self.assertEqual(len(fake.prompts), 2)

    def test_ai_inputs_suggest_ranges_when_teacher_gave_none(self):
        fake = FakeAI(DOUBLE, inputs=[[1, 5, 3]])
        result = services.propose("Double each number", [], proposer=fake)
        self.assertTrue(result.ok)
        self.assertEqual(result.ranges, [InputRange(INT, 1, 5, 3)])

    def test_provider_error_becomes_ai_failed(self):
        def broken(prompt):
            raise RuntimeError("provider down")

        with self.assertLogs("apps.level_builder.ai", "ERROR"), self.assertRaises(ai.AIFailed):
            services.propose("x", [InputRange()], proposer=broken)

    def test_missing_ai_service_is_unavailable(self):
        with without_ai_service(), self.assertRaises(ai.AIUnavailable):
            services.propose("x", [InputRange()])

    @override_settings(AI_ENABLED=False)
    def test_ai_switched_off_is_unavailable(self):
        fake_service = mock.Mock(is_enabled=lambda: False)
        with mock.patch.dict(sys.modules, {"apps.tutor.ai_service": fake_service}), self.assertRaises(ai.AIUnavailable):
            services.propose("x", [InputRange()])
        fake_service.propose_level.assert_not_called()

    @override_settings(AI_ENABLED=False)
    def test_real_service_with_ai_off_is_unavailable(self):
        with self.assertRaises(ai.AIUnavailable):
            services.propose("x", [InputRange()])


@override_settings(ENGINE_SANDBOX=IN_PROCESS)
class EvaluateTests(SimpleTestCase):
    def test_outputs_come_from_the_engine(self):
        draft = services.evaluate(DOUBLE, [InputRange(INT, 0, 9, 5)], seed=3)
        self.assertTrue(draft.ok)
        self.assertEqual(len(draft.examples), 3)
        for example in draft.examples:
            self.assertEqual(example.outputs, [[v * 2 for v in example.inputs[0]]])

    def test_same_seed_same_examples(self):
        a = services.evaluate(DOUBLE, [InputRange()], seed=11)
        b = services.evaluate(DOUBLE, [InputRange()], seed=11)
        self.assertEqual([e.inputs for e in a.examples], [e.inputs for e in b.examples])

    def test_runtime_error_is_reported(self):
        source = "while len(CT_INPUT_1) > 0:\n    CT_OUTPUT_1.append(10 // CT_INPUT_1.pop(0))\n"
        draft = services.evaluate(source, [InputRange(INT, 0, 0, 2)], seed=1)
        self.assertFalse(draft.ok)
        self.assertEqual(draft.run_errors[0].error["type"], "ZeroDivisionError")

    def test_no_inputs_gives_one_example(self):
        draft = services.evaluate("CT_OUTPUT_1.append(42)\n", [], seed=1)
        self.assertEqual([(e.inputs, e.outputs) for e in draft.examples], [([], [[42]])])

    def test_conversion_error(self):
        draft = services.evaluate(NOT_BLOCKS, [InputRange()], seed=1)
        self.assertIsNotNone(draft.conversion_error)
        self.assertFalse(draft.ok)


@override_settings(ENGINE_SANDBOX=IN_PROCESS)
class BuilderViewTests(TestCase):
    def setUp(self):
        self.teacher = User.objects.create_user("t", password="pw", role=User.Role.TEACHER)
        self.activity = Activity.objects.create(owner=self.teacher, title="A")
        self.client.force_login(self.teacher)
        self.describe_url = reverse("level_builder:describe", args=[self.activity.pk])
        self.review_url = reverse("level_builder:review", args=[self.activity.pk])

    def review_data(self, **changes):
        data = {
            "name": "Double it",
            "description": "Double each number",
            "solution_py": DOUBLE,
            "seed": "5",
            "in1_type": "int", "in1_min": "1", "in1_max": "9", "in1_length": "4",
            "action": "check",
        }
        data.update(changes)
        return data

    def test_describe_shows_examples_and_saves_nothing(self):
        fake = FakeAI(DOUBLE)
        with mock.patch.object(ai, "default_proposer", fake):
            response = self.client.post(self.describe_url, {
                "description": "Double each number", "in1_type": "int", "in1_min": "0", "in1_max": "9", "in1_length": "3",
            })
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "level_builder/review.html")
        self.assertEqual(len(response.context["draft"].examples), 3)
        self.assertContains(response, "used by the solution")
        self.assertFalse(Level.objects.exists())

    def test_discarded_proposal_shows_message(self):
        with mock.patch.object(ai, "default_proposer", FakeAI(NOT_BLOCKS)):
            response = self.client.post(self.describe_url, {"description": "x", "in1_type": "int"})
        self.assertTemplateUsed(response, "level_builder/describe.html")
        self.assertContains(response, "discarded")

    def test_ai_unavailable_keeps_manual_path(self):
        with without_ai_service():
            response = self.client.post(self.describe_url, {"description": "x", "in1_type": "int"})
        self.assertContains(response, "AI level drafts")
        self.assertContains(response, self.review_url)
        self.assertEqual(self.client.get(self.review_url).status_code, 200)

    def test_approve_requires_confirmation(self):
        response = self.client.post(self.review_url, self.review_data(action="approve"))
        self.assertContains(response, "Confirm that the examples")
        self.assertFalse(Level.objects.exists())

    def test_approve_creates_level_from_engine_outputs(self):
        data = self.review_data(action="approve", confirmed="on", distractors=["repeat", "if"])
        response = self.client.post(self.review_url, data)
        level = Level.objects.get()
        self.assertRedirects(response, reverse("teach:level_edit", args=[level.pk]))
        inputs = level.inputs["CT_INPUT_1"]
        self.assertEqual(len(inputs), 4)
        self.assertEqual(level.expected_outputs, {"CT_OUTPUT_1": [v * 2 for v in inputs]})
        types = [b["type"] for b in level.available_blocks]
        self.assertEqual(set(types), {"write", "while", "number", "math", "read", "has_input", "repeat", "if"})
        self.assertIsNotNone(level.solution)
        self.assertEqual(level.order, 1)

    def test_posted_outputs_are_ignored(self):
        data = self.review_data(action="approve", confirmed="on", outputs="999", expected_outputs="999")
        self.client.post(self.review_url, data)
        level = Level.objects.get()
        self.assertEqual(level.expected_outputs["CT_OUTPUT_1"], [v * 2 for v in level.inputs["CT_INPUT_1"]])

    def test_non_convertible_solution_blocks_approval(self):
        response = self.client.post(self.review_url, self.review_data(action="approve", confirmed="on", solution_py=NOT_BLOCKS))
        self.assertContains(response, "have no block")
        self.assertFalse(Level.objects.exists())

    def test_ranges_must_be_consecutive(self):
        data = self.review_data(in1_type="", in2_type="int")
        response = self.client.post(self.review_url, data)
        self.assertContains(response, "set CT_INPUT_1 first")

    def test_reroll_changes_seed(self):
        response = self.client.post(self.review_url, self.review_data(action="reroll"))
        self.assertNotEqual(response.context["form"].cleaned_data["seed"], 5)

    def test_other_teacher_gets_404(self):
        other = User.objects.create_user("o", password="pw", role=User.Role.TEACHER)
        self.client.force_login(other)
        self.assertEqual(self.client.get(self.describe_url).status_code, 404)
        self.assertEqual(self.client.post(self.review_url, self.review_data(action="approve", confirmed="on")).status_code, 404)
        self.assertFalse(Level.objects.exists())

    def test_student_is_turned_away(self):
        self.client.force_login(User.objects.create_user("s", password="pw"))
        self.assertEqual(self.client.get(self.describe_url).status_code, 302)


# --- modes: the AI gives a correct solution; the mode's exercise is built deterministically ---

POSITIVE_DOUBLES = "while len(CT_INPUT_1) > 0:\n    v = CT_INPUT_1.pop(0)\n    if v > 4:\n        CT_OUTPUT_1.append(v * 2)\n"
PLUS_ONE_REPEAT = "for _ in range(4):\n    CT_OUTPUT_1.append(CT_INPUT_1.pop(0) + 1)\n"


@override_settings(ENGINE_SANDBOX=IN_PROCESS)
class ModeBuildTests(SimpleTestCase):
    def preview(self, mode, source=POSITIVE_DOUBLES, seed=7):
        draft = services.evaluate(source, [InputRange(INT, 0, 9, 5)], seed)
        self.assertTrue(draft.ok)
        return draft, services.preview_mode(mode, "L", "", draft, [])

    def test_default_needs_no_config(self):
        _, preview = self.preview("default")
        self.assertTrue(preview.ok)
        self.assertEqual(preview.config, {})

    def test_predict_output_uses_another_examples_inputs(self):
        draft, preview = self.preview("predict_output")
        self.assertTrue(preview.ok, preview.error)
        self.assertEqual(preview.config["answer_type"], "final")
        self.assertIn(preview.config["inputs"], [ex.inputs for ex in draft.examples[1:]])
        self.assertEqual(preview.config["snippet"], draft.program)

    def test_fix_bug_injects_one_bug_that_fails_a_test(self):
        draft, preview = self.preview("fix_bug")
        self.assertTrue(preview.ok, preview.error)
        self.assertNotEqual(preview.config["snippet"], draft.program)
        self.assertEqual(len(preview.config["editable"]), 1)
        self.assertEqual(preview.config["bug_type"], "inverted_condition")
        self.assertIn("v <= 4", preview.snippet_py)

    def test_fix_bug_operator_on_a_program_without_conditions(self):
        _, preview = self.preview("fix_bug", PLUS_ONE_REPEAT)
        self.assertTrue(preview.ok, preview.error)
        self.assertIn(preview.config["bug_type"], ("operator", "loop_bound"))

    def test_fill_condition_keeps_only_choices_that_change_the_outputs(self):
        _, preview = self.preview("fill_condition")
        self.assertTrue(preview.ok, preview.error)
        self.assertIn("if ...:", preview.snippet_py)
        slot = preview.config["slots"][0]
        self.assertEqual(slot["kind"], "choices")
        self.assertGreaterEqual(len(slot["choices"]), 2)
        self.assertIn("right = v > 4", preview.notes[0])

    def test_fill_condition_needs_a_comparison(self):
        _, preview = self.preview("fill_condition", PLUS_ONE_REPEAT)
        self.assertFalse(preview.ok)
        self.assertIn("compares values", preview.error)

    def test_convert_construct_picks_the_other_loop_and_enables_its_block(self):
        _, preview = self.preview("convert_construct")
        self.assertTrue(preview.ok, preview.error)
        self.assertEqual((preview.config["source"], preview.config["target"]), ("while", "for"))
        self.assertEqual(preview.extra_blocks, ["repeat"])
        self.assertEqual(len(preview.config["test_cases"]), 2)
        _, back = self.preview("convert_construct", PLUS_ONE_REPEAT)
        self.assertEqual((back.config["source"], back.config["target"]), ("for", "while"))

    def test_unknown_mode_is_refused(self):
        _, preview = self.preview("dummy")
        self.assertFalse(preview.ok)

    def test_mode_hint_goes_into_the_prompt(self):
        fake = FakeAI(POSITIVE_DOUBLES)
        services.propose("Double big numbers", [InputRange()], proposer=fake, mode="convert_construct")
        self.assertIn("while", fake.prompts[0])
        plain = FakeAI(POSITIVE_DOUBLES)
        services.propose("Double big numbers", [InputRange()], proposer=plain)
        self.assertEqual(plain.prompts[0].count("Use a `while` loop"), 0)


@override_settings(ENGINE_SANDBOX=IN_PROCESS)
class ModeBuilderViewTests(BuilderViewTests):
    def test_describe_passes_the_mode_to_the_review(self):
        with mock.patch.object(ai, "default_proposer", FakeAI(POSITIVE_DOUBLES)):
            response = self.client.post(self.describe_url, {
                "description": "Double the big ones", "mode": "fix_bug",
                "in1_type": "int", "in1_min": "0", "in1_max": "9", "in1_length": "5",
            })
        self.assertTemplateUsed(response, "level_builder/review.html")
        self.assertTrue(response.context["preview"].ok)
        self.assertContains(response, "One bug was put into the solution")
        self.assertFalse(Level.objects.exists())

    def test_approve_creates_a_mode_level(self):
        for mode in ("fix_bug", "fill_condition", "predict_output", "convert_construct"):
            with self.subTest(mode=mode):
                data = self.review_data(action="approve", confirmed="on", mode=mode, solution_py=POSITIVE_DOUBLES,
                                        in1_min="0", in1_max="9", in1_length="5", seed="7", name=f"L {mode}")
                response = self.client.post(self.review_url, data)
                level = Level.objects.get(name=f"L {mode}")
                self.assertRedirects(response, reverse("teach:level_edit", args=[level.pk]))
                self.assertEqual(level.mode, mode)
                self.assertEqual(level.get_mode().validate(level.mode_config, level.spec()), [])

    def test_mode_that_cant_be_built_blocks_approval(self):
        data = self.review_data(action="approve", confirmed="on", mode="fill_condition")  # DOUBLE has no if
        response = self.client.post(self.review_url, data)
        self.assertContains(response, "compares values")
        self.assertFalse(Level.objects.exists())


class DiscardMessageTests(BuilderViewTests):
    def test_discard_message_names_the_reason_and_the_limits(self):
        with mock.patch.object(ai, "default_proposer", FakeAI(NOT_BLOCKS)):
            response = self.client.post(self.describe_url, {"description": "x", "in1_type": "int"})
        self.assertContains(response, "Reason:")
        self.assertContains(response, "single letters of a text")

    def test_retry_feedback_explains_the_text_limits(self):
        fake = FakeAI("w = CT_INPUT_1.pop(0)\nCT_OUTPUT_1.append(w[0])\n", DOUBLE)
        result = services.propose("first letter", [InputRange(TEXT, 1, 5, 3)], proposer=fake)
        self.assertEqual(len(fake.prompts), 2)
        self.assertIn("no text[i]", fake.prompts[1])
        self.assertTrue(result.ok)
