import json
import random
from unittest import mock

from django.conf import settings
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import User
from apps.activities.models import Activity, Enrollment
from apps.analytics.services import record_attempt
from apps.engine.interpreter import run
from apps.engine.pycode import from_python
from apps.levels.models import Level
from apps.levels.schema import validate_level
from apps.tutor import ai_service
from contracts.diagnosis import Concept

from . import services
from .generator import PracticeUnavailable, make_practice, solution_outputs
from .models import PracticeRound
from .ranges import CHOICE, INT, TEXT, TapeRange, infer_range, infer_ranges
from .review import build_review, template_text
from .stars import Reference, compute_stars, count_blocks, reference_for

NO_SANDBOX = override_settings(ENGINE_SANDBOX={**settings.ENGINE_SANDBOX, "ENABLED": False})

BLOCKS = [
    {"type": "while"}, {"type": "repeat"}, {"type": "has_input"}, {"type": "read"}, {"type": "write"},
    {"type": "math"}, {"type": "number"}, {"type": "set"}, {"type": "variable"},
]
SUM_PAIRS = "while len(CT_INPUT_1) > 0:\n    CT_OUTPUT_1.append(CT_INPUT_1.pop(0) + CT_INPUT_2.pop(0))\n"
DOUBLE = "while len(CT_INPUT_1) > 0:\n    CT_OUTPUT_1.append(CT_INPUT_1.pop(0) * 2)\n"


def program(code, n_inputs=1, n_outputs=1):
    return from_python(code, n_inputs=n_inputs, n_outputs=n_outputs)[0]


def level_data(code=SUM_PAIRS, inputs=None, **extra):
    inputs = inputs or {"CT_INPUT_1": [3, 10, -4, 7], "CT_INPUT_2": [1, 2, 3, 4]}
    solution = program(code, len(inputs))
    outputs = solution_outputs(solution, [inputs[k] for k in sorted(inputs)], 1)
    return {"name": "L", "inputs": inputs, "expected_outputs": {"CT_OUTPUT_1": outputs[0]}, "blocks": BLOCKS, "solution": solution, **extra}


class RangeTests(SimpleTestCase):
    def test_infers_ranges_from_the_teacher_tapes(self):
        self.assertEqual(infer_range([3, -4, 10]), TapeRange(INT, 3, -4, 10))
        text = infer_range(["ab", "c", "abc"])
        self.assertEqual((text.kind, text.length, text.min, text.max, text.choices), (TEXT, 3, 1, 3, ("a", "b", "c")))
        mixed = infer_range([True, 1, 1.5, True])
        self.assertEqual(mixed.kind, CHOICE)
        self.assertEqual([type(v) for v in mixed.choices], [bool, int, float])

    def test_generated_values_stay_in_range_and_keep_length(self):
        rng = random.Random(7)
        for tape in ([3, -4, 10, 0, 7], ["ab", "c", "abc"], [True, False, True], [1.5, 2.5], [1, "x", True], []):
            r = infer_range(tape)
            for _ in range(50):
                values = r.generate(rng)
                with self.subTest(tape=tape, values=values):
                    self.assertEqual(len(values), len(tape))
                    self.assertTrue(all(r.contains(v) for v in values))

    def test_contains_respects_types(self):
        ints = TapeRange(INT, 1, 0, 5)
        self.assertFalse(ints.contains(True))
        self.assertFalse(ints.contains(6))
        self.assertFalse(infer_range([1, 2.5]).contains(True))


class GeneratorTests(SimpleTestCase):
    def spec(self, **kw):
        return validate_level(level_data(**kw), check_solution=True)

    def test_inputs_respect_ranges_and_outputs_match_the_solution(self):
        spec = self.spec()
        ranges = infer_ranges(spec.inputs)
        for seed in range(40):
            practice = make_practice(spec, seed)
            with self.subTest(seed=seed):
                self.assertNotEqual(practice.inputs, spec.inputs)
                for r, tape in zip(ranges, practice.inputs):
                    self.assertEqual(len(tape), r.length)
                    self.assertTrue(all(-4 <= v <= 10 if r is ranges[0] else 1 <= v <= 4 for v in tape))
                self.assertEqual(practice.expected_outputs, [[a + b for a, b in zip(*practice.inputs)]])
                # The teacher's solution passes the practice level.
                self.assertTrue(run(spec.solution, practice.inputs, practice.expected_outputs)["success"])

    def test_same_seed_same_round(self):
        self.assertEqual(make_practice(self.spec(), 5), make_practice(self.spec(), 5))

    def test_draws_that_break_the_solution_are_skipped(self):
        code = "while len(CT_INPUT_1) > 0:\n    CT_OUTPUT_1.append(12 // CT_INPUT_1.pop(0))\n"
        spec = self.spec(code=code, inputs={"CT_INPUT_1": [1, 3, 2]})
        zero_to_three = [TapeRange(INT, 3, 0, 3)]  # some draws divide by zero
        for seed in range(20):
            practice = make_practice(spec, seed, ranges=zero_to_three)
            self.assertNotIn(0, practice.inputs[0])
            self.assertEqual(practice.expected_outputs, [[12 // v for v in practice.inputs[0]]])

    def test_unavailable(self):
        data = level_data()
        del data["solution"]
        with self.assertRaises(PracticeUnavailable):
            make_practice(validate_level(data), 1)
        fixed = validate_level(level_data(DOUBLE, {"CT_INPUT_1": [5, 5]}), check_solution=True)
        with self.assertRaises(PracticeUnavailable):  # 5..5: no new inputs possible
            make_practice(fixed, 1)


class StarTests(SimpleTestCase):
    def setUp(self):
        self.inputs = [[1, 2, 3]]
        self.solution = program(DOUBLE)
        self.reference = reference_for(self.solution, self.inputs, 1)

    def result(self, prog):
        return run(prog, self.inputs, [[2, 4, 6]])

    def test_count_blocks(self):
        # while(compare(len... -> has_input)) + write(math(read, number)) = 6 blocks
        self.assertEqual(count_blocks(self.solution), 6)
        self.assertEqual(count_blocks([]), 0)
        nested = [{"type": "if", "args": {"condition": {"type": "has_input"}}, "body": [{"type": "write", "args": {}}], "else": [{"type": "write", "args": {}}]}]
        self.assertEqual(count_blocks(nested), 4)

    def test_reference_solution_gets_three_stars(self):
        stars = compute_stars(self.solution, self.result(self.solution), self.reference)
        self.assertEqual((stars.complete, stars.blocks_star, stars.steps_star, stars.count), (True, True, True, 3))
        self.assertEqual((stars.blocks, stars.solution_blocks, stars.steps), (6, 6, self.reference.steps))

    def test_longer_program_misses_blocks_and_steps(self):
        code = "x = 0\nwhile len(CT_INPUT_1) > 0:\n    x = CT_INPUT_1.pop(0)\n    CT_OUTPUT_1.append(x + x)\n"
        prog = program(code)
        stars = compute_stars(prog, self.result(prog), self.reference)
        self.assertTrue(stars.complete)
        self.assertFalse(stars.blocks_star)
        self.assertFalse(stars.steps_star)
        self.assertEqual(stars.count, 1)

    def test_fewer_blocks_more_steps(self):
        stars = compute_stars([{"type": "write"}], {"status": "passed", "steps": 99}, Reference(blocks=6, steps=10))
        self.assertEqual((stars.blocks_star, stars.steps_star, stars.count), (True, False, 2))

    def test_failed_run_earns_nothing(self):
        prog = program("CT_OUTPUT_1.append(2)\n")
        stars = compute_stars(prog, self.result(prog), self.reference)
        self.assertEqual(stars.count, 0)

    def test_without_reference_only_completion(self):
        stars = compute_stars(self.solution, self.result(self.solution), None)
        self.assertEqual((stars.count, stars.solution_blocks, stars.solution_steps), (1, None, None))
        self.assertIsNone(reference_for(None, self.inputs, 1))


class ReviewTests(SimpleTestCase):
    stars = compute_stars([{"type": "write"}] * 7, {"status": "passed", "steps": 12}, Reference(5, 12))

    @override_settings(AI_ENABLED=False)
    def test_template_without_ai(self):
        with mock.patch.object(ai_service, "phrase_review") as phrase:
            review = build_review(self.stars, attempts=3)
        phrase.assert_not_called()
        self.assertEqual(review["source"], "template")
        self.assertEqual(review["text"], template_text(self.stars))
        self.assertEqual(review["comparison"], [
            "You used 7 blocks; the reference uses 5. Can you save 2?",
            "You used 12 steps, the same as the reference.",
        ])
        self.assertEqual(review["stars"]["count"], 2)

    @override_settings(AI_ENABLED=True)
    def test_phrased_by_ai_service(self):
        with mock.patch.object(ai_service, "phrase_review", return_value={"text": "Nice work!"}) as phrase:
            review = build_review(self.stars, attempts=3, time_spent_ms=60000, levels_solved=1, levels_total=4)
        phrase.assert_called_once_with({"levels_solved": 1, "levels_total": 4, "attempts": 3, "time_spent_ms": 60000})
        self.assertEqual((review["text"], review["source"]), ("Nice work!", "ai"))
        self.assertEqual(len(review["comparison"]), 2)  # the deterministic comparison is always there

    def test_template_has_no_code(self):
        self.assertEqual(ai_service.safety_filter(template_text(self.stars), fallback="X"), template_text(self.stars))


@NO_SANDBOX
@override_settings(PRACTICE_OFFER_AFTER=3, AI_ENABLED=False)
class PracticeFlowTests(TestCase):
    def setUp(self):
        self.teacher = User.objects.create_user("t", password="pw", role=User.Role.TEACHER)
        self.student = User.objects.create_user("s", password="pw")
        self.activity = Activity.objects.create(owner=self.teacher, title="A")
        Enrollment.objects.create(activity=self.activity, student=self.student)
        self.level = Level(activity=self.activity, order=1)
        self.level.apply_spec(validate_level(level_data(), check_solution=True))
        self.level.save()
        self.client.force_login(self.student)

    def attempt(self, prog):
        spec = self.level.spec()
        record_attempt(student=self.student, level=self.level, program=prog, result=run(prog, spec.inputs, spec.expected_outputs))

    def post(self, url, data):
        return self.client.post(url, json.dumps(data), content_type="application/json")

    def test_offer_after_repeated_failures_on_one_concept(self):
        wrong = program("while len(CT_INPUT_1) > 0:\n    CT_OUTPUT_1.append(CT_INPUT_1.pop(0) - CT_INPUT_2.pop(0))\n", 2)
        url = reverse("practice:offer", args=[self.level.pk])
        for _ in range(2):
            self.attempt(wrong)
        self.assertFalse(self.client.get(url).json()["offer"])
        self.attempt(wrong)
        data = self.client.get(url).json()
        self.assertTrue(data["offer"])
        self.assertEqual(data["concept"], Concept.SEQUENCE)  # write + read: SEQUENCE ties OPERATOR, first wins
        self.assertEqual(data["failures"], 3)
        self.assertEqual(data["start_url"], reverse("practice:start", args=[self.level.pk]))

        self.attempt(self.level.spec().solution)  # a pass resets the count
        self.assertFalse(self.client.get(url).json()["offer"])

    def test_diagnosis_uses_the_error_block(self):
        prog = [{"id": "w", "type": "write", "params": {"tape": 1}, "args": {"value": {"type": "math", "params": {"op": "//"}, "args": {
            "left": {"type": "number", "params": {"value": 1}}, "right": {"type": "number", "params": {"value": 0}}}}}}]
        self.attempt(prog)
        diagnosis = services.diagnose_attempt(self.student.attempts.get())
        self.assertEqual(diagnosis.error_type, "division_by_zero")
        self.assertEqual(diagnosis.concepts, (Concept.SEQUENCE, Concept.OPERATOR))

    def test_round_flow_with_stars_and_review(self):
        response = self.post(reverse("practice:start", args=[self.level.pk]), {"concept": "operator"})
        self.assertEqual(response.status_code, 201)
        data = response.json()
        practice = PracticeRound.objects.get(pk=data["id"])
        self.assertEqual((practice.student, practice.concept), (self.student, "operator"))
        self.assertEqual(data["expected_outputs"], [[a + b for a, b in zip(*data["inputs"])]])

        bad = self.post(data["run_url"], {"program": []}).json()
        self.assertFalse(bad["success"])
        self.assertNotIn("stars", bad)

        good = self.post(data["run_url"], {"program": self.level.spec().solution}).json()
        self.assertTrue(good["success"])
        self.assertEqual(good["stars"]["count"], 3)
        self.assertEqual(good["review"]["source"], "template")
        self.assertEqual(good["round"], {"id": practice.pk, "runs": 2, "best_stars": 3, "solved": True})
        self.assertEqual(self.student.attempts.count(), 0)  # practice runs are not Attempts

    def test_level_review_after_success(self):
        url = reverse("practice:review", args=[self.level.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.attempt(self.level.spec().solution)
        data = self.client.get(url).json()
        self.assertEqual(data["stars"]["count"], 3)
        self.assertIn("the same as the reference", data["text"])

    def test_access_rules(self):
        practice = services.start_round(self.student, self.level, seed=1)
        other = User.objects.create_user("o", password="pw")
        self.client.force_login(other)  # not enrolled
        self.assertEqual(self.client.get(reverse("practice:offer", args=[self.level.pk])).status_code, 404)
        self.assertEqual(self.post(reverse("practice:start", args=[self.level.pk]), {}).status_code, 404)
        self.assertEqual(self.post(reverse("practice:run", args=[practice.pk]), {"program": []}).status_code, 404)

        locked = Level(activity=self.activity, order=2)
        locked.apply_spec(validate_level(level_data(), check_solution=True))
        locked.save()
        self.client.force_login(self.student)
        self.assertEqual(self.post(reverse("practice:start", args=[locked.pk]), {}).status_code, 403)

    def test_level_without_solution(self):
        self.level.solution = None
        self.level.save()
        self.assertEqual(self.post(reverse("practice:start", args=[self.level.pk]), {}).status_code, 422)
