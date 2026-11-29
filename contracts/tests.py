import inspect
import json
import re
import uuid
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, TestCase, override_settings

from apps.engine import interpreter, sandbox
from apps.engine.blocks import BLOCKS
from apps.engine.interpreter import Limits, Status, run
from apps.tutor import ai_service
from apps.tutor.ai_service import FALLBACK_HINTS, GENERIC_HINT, safety_filter

from .diagnosis import BLOCK_CONCEPTS, ENGINE_ERRORS, Concept, Diagnosis, ErrorType, error_type_for
from .models import ConceptStats, LevelStats, StudentProfile


def num(v):
    return {"type": "number", "params": {"value": v}}


def write(value, id="w"):
    return {"id": id, "type": "write", "params": {"tape": 1}, "args": {"value": value}}


def math(op, left, right):
    return {"type": "math", "params": {"op": op}, "args": {"left": left, "right": right}}


class ContractTests(SimpleTestCase):
    def test_agreed_members_exist(self):
        for name in ["EMPTY_PROGRAM", "INFINITE_LOOP", "EMPTY_TAPE", "WRONG_OUTPUT", "RUNTIME_ERROR", "UNCONNECTED_BLOCKS"]:
            self.assertIn(name, ErrorType.__members__)
        self.assertEqual([c.name for c in Concept], ["SEQUENCE", "LOOP", "CONDITIONAL", "OPERATOR", "VARIABLE"])

    def test_every_block_type_has_concepts(self):
        types = set(BLOCKS) if isinstance(BLOCKS, dict) else {b.type for b in BLOCKS}
        self.assertEqual(types, set(BLOCK_CONCEPTS))
        self.assertTrue(all(BLOCK_CONCEPTS.values()))

    def test_every_engine_error_name_is_mapped(self):
        # Error names the engine raises (interpreter faults + sandbox failures).
        source = inspect.getsource(interpreter) + inspect.getsource(sandbox)
        names = set(re.findall(r'"([A-Z][A-Za-z]*(?:Error|Exceeded|Program))"', source))
        self.assertTrue(names)
        self.assertEqual(names - set(ENGINE_ERRORS), set())

    def test_error_type_for_real_runs(self):
        quick = Limits(max_steps=200)
        cases = [
            (run([write(num(1))], [], [[1]]), None),
            (run([write(num(2))], [], [[1]]), ErrorType.WRONG_OUTPUT),
            (run([], [], [[1]]), ErrorType.EMPTY_PROGRAM),
            (run([write(math("//", num(1), num(0)))], [], [[1]]), ErrorType.DIVISION_BY_ZERO),
            (run([write({"type": "read", "params": {"tape": 1}})], [[]], [[1]]), ErrorType.EMPTY_TAPE),
            (run([{"id": "w", "type": "write", "params": {"tape": 1}, "args": {}}], [], [[1]]), ErrorType.UNCONNECTED_BLOCKS),
            (run([{"id": "l", "type": "while", "args": {"condition": {"type": "compare", "params": {"op": "=="}, "args": {"left": num(1), "right": num(1)}}}, "body": []}], [], [[1]], limits=quick), ErrorType.INFINITE_LOOP),
        ]
        for result, expected in cases:
            with self.subTest(status=result["status"], error=result["error"]):
                self.assertEqual(error_type_for(result), expected)

    def test_error_type_for_edge_cases(self):
        empty = {"status": Status.EMPTY_PROGRAM, "error": {"type": "EmptyProgram"}}
        self.assertEqual(error_type_for(empty, {"start": {}, "loose": [{"blocks": []}]}), ErrorType.UNCONNECTED_BLOCKS)
        self.assertEqual(error_type_for({"status": Status.TIMEOUT, "error": {"type": "TimeoutError"}}), ErrorType.TIMEOUT)
        self.assertEqual(error_type_for({"status": Status.ERROR, "error": {"type": "SomethingNew"}}), ErrorType.RUNTIME_ERROR)
        self.assertEqual(error_type_for({"status": Status.INVALID_PROGRAM, "error": {"type": "InvalidProgram", "message": "block 'x' is not available"}}), ErrorType.INVALID_PROGRAM)

    def test_diagnosis_round_trips_through_json(self):
        d = Diagnosis(ErrorType.EMPTY_TAPE, "w1", 7, (Concept.LOOP, Concept.SEQUENCE), {"tape": 1})
        data = json.loads(json.dumps(d.to_dict()))
        self.assertEqual(data["error_type"], "empty_tape")
        self.assertEqual(Diagnosis.from_dict(data), d)
        self.assertEqual(Diagnosis.from_dict(Diagnosis(None).to_dict()), Diagnosis(None))


class StudentProfileTests(TestCase):
    def test_fields_and_constraints(self):
        from apps.activities.models import Activity
        from apps.levels.models import Level

        User = get_user_model()
        student = User.objects.create_user("kid", password="x")
        profile = StudentProfile.objects.create(student=student)
        self.assertIsInstance(profile.pseudonym, uuid.UUID)
        self.assertNotEqual(profile.pseudonym, StudentProfile.objects.create(student=User.objects.create_user("kid2", password="x")).pseudonym)

        stats = ConceptStats.objects.create(profile=profile, concept=Concept.LOOP, attempts=3, successes=1, error_counts={ErrorType.INFINITE_LOOP: 2})
        stats.refresh_from_db()
        self.assertEqual(stats.error_counts, {"infinite_loop": 2})
        with transaction.atomic(), self.assertRaises(IntegrityError):
            ConceptStats.objects.create(profile=profile, concept=Concept.LOOP)

        teacher = User.objects.create_user("t", password="x", role="teacher")
        activity = Activity.objects.create(owner=teacher, title="A")
        level = Level.objects.filter(activity=activity).first() or Level.objects.create(
            activity=activity, name="L", order=1, inputs=[[1]], expected_outputs=[[1]], available_blocks=[{"type": "write"}]
        )
        LevelStats.objects.create(profile=profile, level=level, attempts=2, time_spent_ms=5000, hints_used=1)
        with transaction.atomic(), self.assertRaises(IntegrityError):
            LevelStats.objects.create(profile=profile, level=level)


SAMPLE_DIAGNOSIS = Diagnosis(ErrorType.INFINITE_LOOP, "loop1", 200, (Concept.LOOP,))


class AIServiceFallbackTests(SimpleTestCase):
    def assert_shape(self, reply, keys):
        self.assertEqual(set(reply), set(keys))

    @override_settings(AI_ENABLED=False)
    def test_disabled_returns_fallbacks_and_never_calls_the_model(self):
        with mock.patch.object(ai_service, "_ask_model") as ask:
            hint = ai_service.get_hint(1, SAMPLE_DIAGNOSIS, None)
            summary = ai_service.summarize_for_teacher(1, 1)
            proposal = ai_service.propose_level("  Double every number  ")
            review = ai_service.phrase_review({"levels_solved": 2, "levels_total": 4, "attempts": 9, "time_spent_ms": 300000})
        ask.assert_not_called()
        self.assertEqual(hint, {"text": FALLBACK_HINTS[ErrorType.INFINITE_LOOP]})
        self.assert_shape(summary, ["summary", "stuck_concept", "suggestion"])
        self.assertIsNone(summary["stuck_concept"])
        self.assertEqual(proposal, {"statement": "Double every number", "solution_py": "", "inputs": []})
        self.assertEqual(review["text"], "You solved 2 of 4 levels in 9 tries over about 5 minutes. Keep going!")

    @override_settings(AI_ENABLED=True)
    def test_enabled_stub_still_falls_back(self):
        self.assertEqual(ai_service.get_hint(1, SAMPLE_DIAGNOSIS, None)["text"], FALLBACK_HINTS[ErrorType.INFINITE_LOOP])
        self.assertEqual(ai_service.propose_level("x")["solution_py"], "")

    def test_every_error_type_has_a_safe_hint(self):
        for error_type in [None, *ErrorType]:
            with self.subTest(error_type=error_type):
                text = ai_service.get_hint(1, Diagnosis(error_type), None)["text"]
                self.assertTrue(text)
                self.assertEqual(safety_filter(text, fallback="REJECTED"), text)
        self.assertEqual(set(FALLBACK_HINTS) - {None}, set(ErrorType))
        self.assertTrue(GENERIC_HINT)

    @override_settings(AI_ENABLED=True)
    def test_model_replies_go_through_the_filter(self):
        bad = {"text": "Try this:\n```python\nwhile has_input(): write(read())\n```", "summary": "x = 1", "suggestion": "see https://example.com",
               "stuck_concept": "loop", "statement": "ok", "solution_py": "for v in CT_INPUT_1:\n    CT_OUTPUT_1.append(v)", "inputs": "nope"}
        with mock.patch.object(ai_service, "_ask_model", return_value=bad):
            self.assertEqual(ai_service.get_hint(1, SAMPLE_DIAGNOSIS, None)["text"], FALLBACK_HINTS[ErrorType.INFINITE_LOOP])
            summary = ai_service.summarize_for_teacher(1, 1)
            proposal = ai_service.propose_level("Copy the tape")
            review = ai_service.phrase_review({})
        self.assertNotIn("x = 1", summary["summary"])
        self.assertEqual(summary["suggestion"], "")
        self.assertEqual(summary["stuck_concept"], "loop")
        self.assertIn("CT_OUTPUT_1", proposal["solution_py"])  # code is allowed for teachers' level drafts
        self.assertEqual(proposal["inputs"], [])
        self.assertNotIn("```", review["text"])

    def test_safety_filter(self):
        for unsafe in [None, 42, "", "   ", "a" * 601, "use `x = 1`", "x = 1", "def f(): pass", "print(1)", "CT_OUTPUT_1.append(3)", "go to https://x.y"]:
            with self.subTest(unsafe=unsafe):
                self.assertEqual(safety_filter(unsafe, fallback="F"), "F")
        self.assertEqual(safety_filter("  Check the loop condition.\x07 ", fallback="F"), "Check the loop condition.")

    def test_review_fallback_handles_bad_stats(self):
        self.assertEqual(ai_service.phrase_review({})["text"], "No levels played yet. Ready when you are!")
        self.assertEqual(ai_service.phrase_review({"levels_solved": "lots", "attempts": True, "levels_total": -1})["text"], "No levels played yet. Ready when you are!")
        self.assertEqual(ai_service.phrase_review({"levels_solved": 1, "levels_total": 1, "attempts": 1})["text"], "You solved 1 of 1 levels in 1 try. Keep going!")
