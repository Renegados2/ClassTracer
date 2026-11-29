"""ai_service with the OpenAI HTTP API mocked (urlopen). No test reaches the network."""

import io
import json
import urllib.error
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings

from contracts.diagnosis import Concept, Diagnosis, ErrorType

from . import ai_service
from .ai_service import FALLBACK_HINTS, safety_filter
from .schemas import SCHEMAS, validate

URLOPEN = "apps.tutor.openai_client.urllib.request.urlopen"
LOOP = Diagnosis(ErrorType.INFINITE_LOOP, "loop1", 200, (Concept.LOOP,))
PROFILE = {"pseudonym": "7f8c0c5e-0000-4000-8000-000000000001", "concepts": {}, "level": None}

AI_ON = override_settings(
    AI_ENABLED=True, OPENAI_API_KEY="test-key", AI_MODEL_FAST="fast-model", AI_MODEL_SMART="smart-model",
    AI_TIMEOUT=2.0, AI_RATE_LIMIT=10, AI_PRICES=["fast-model=1.0/2.0"],
)


def api_reply(content, prompt_tokens=100, completion_tokens=20):
    """A fake HTTP response carrying `content` (a dict is JSON-encoded, a str is sent as is)."""
    text = content if isinstance(content, str) else json.dumps(content)
    body = {"choices": [{"message": {"role": "assistant", "content": text}}],
            "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens}}
    response = mock.MagicMock()
    response.__enter__.return_value.read.return_value = json.dumps(body).encode()
    return response


def sent_body(urlopen):
    request = urlopen.call_args.args[0]
    return request, json.loads(request.data)


@AI_ON
class AIServiceTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def tearDown(self):
        cache.clear()

    def test_valid_reply(self):
        hint = "Your loop keeps going. What should change each time so it can stop?"
        with mock.patch(URLOPEN, return_value=api_reply({"text": hint})) as urlopen, self.assertLogs("apps.tutor", "INFO") as logs:
            self.assertEqual(ai_service.get_hint(101, LOOP, PROFILE), {"text": hint})

        request, body = sent_body(urlopen)
        self.assertEqual(request.full_url, "https://api.openai.com/v1/chat/completions")
        self.assertEqual(request.get_header("Authorization"), "Bearer test-key")
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 2.0)
        self.assertEqual(body["model"], "fast-model")
        self.assertEqual(body["response_format"]["json_schema"], {"name": "hint", "strict": True, "schema": SCHEMAS["hint"]})
        self.assertIn("DUM-E", body["messages"][0]["content"])  # prompts/hint.v1.txt
        self.assertNotIn(PROFILE["pseudonym"], json.dumps(body))  # no identifier leaves the server
        # cost log: 100 * 1.0 + 20 * 2.0 per 1M tokens
        self.assertIn("task=hint model=fast-model prompt=hint.v1 outcome=ok", logs.output[0])
        self.assertIn("tokens_in=100 tokens_out=20 cost_usd=0.000140", logs.output[0])

    def test_models_per_task(self):
        replies = {
            "teacher_summary": {"summary": "Loops cause most errors.", "stuck_concept": "loop", "suggestion": "Trace a loop on paper together."},
            "review": {"text": "Nice session! You solved two levels."},
            "propose_level": {"statement": "Copy every number.", "solution_py": "while len(CT_INPUT_1) > 0:\n    CT_OUTPUT_1.append(CT_INPUT_1.pop(0))", "inputs": [[1, 2, 3]]},
        }
        with mock.patch.object(ai_service, "_profile_for", return_value=None), self.assertLogs("apps.tutor", "INFO"):
            with mock.patch(URLOPEN, return_value=api_reply(replies["teacher_summary"])) as urlopen:
                self.assertEqual(ai_service.summarize_for_teacher(1, 101), replies["teacher_summary"])
            self.assertEqual(sent_body(urlopen)[1]["model"], "fast-model")
            with mock.patch(URLOPEN, return_value=api_reply(replies["review"])) as urlopen:
                self.assertEqual(ai_service.phrase_review({"levels_solved": 2}), {"text": replies["review"]["text"]})
            self.assertEqual(sent_body(urlopen)[1]["model"], "fast-model")
            with mock.patch(URLOPEN, return_value=api_reply(replies["propose_level"])) as urlopen:
                self.assertEqual(ai_service.propose_level("Copy the tape"), replies["propose_level"])
            self.assertEqual(sent_body(urlopen)[1]["model"], "smart-model")

    def test_invalid_json_falls_back(self):
        for content in ["not json {", json.dumps({"text": 3}), json.dumps({"text": "ok", "extra": 1}), json.dumps([])]:
            with self.subTest(content=content), mock.patch(URLOPEN, return_value=api_reply(content)), self.assertLogs("apps.tutor", "INFO"):
                self.assertEqual(ai_service.get_hint(102, LOOP, PROFILE)["text"], FALLBACK_HINTS[ErrorType.INFINITE_LOOP])
        with mock.patch(URLOPEN, return_value=api_reply("{oops")), self.assertLogs("apps.tutor", "INFO") as logs:
            self.assertEqual(ai_service.propose_level("Copy"), {"statement": "Copy", "solution_py": "", "inputs": []})
        self.assertIn("outcome=invalid_json", logs.output[0])
        self.assertIn("tokens_in=100", logs.output[0])  # tokens are logged even when the reply is unusable

    def test_timeout_and_http_errors_fall_back(self):
        errors = [
            TimeoutError("read timed out"),
            urllib.error.URLError(TimeoutError("timed out")),
            urllib.error.URLError("no route"),
            urllib.error.HTTPError("u", 429, "Too Many Requests", {}, io.BytesIO(b'{"error": "rate"}')),
        ]
        for error, kind in zip(errors, ["timeout", "timeout", "network", "http_429"]):
            with self.subTest(kind=kind), mock.patch(URLOPEN, side_effect=error), self.assertLogs("apps.tutor", "INFO") as logs:
                self.assertEqual(ai_service.get_hint(103, LOOP, PROFILE)["text"], FALLBACK_HINTS[ErrorType.INFINITE_LOOP])
                self.assertEqual(ai_service.summarize_for_teacher(1, 103)["stuck_concept"], None)
            self.assertIn(f"outcome={kind}", logs.output[0])

    def test_filter_rejection_falls_back(self):
        rejected = [
            "Use `while` here.",
            "Try x = x + 1 inside the loop.",
            "Use repeat, read, write.",
            "First read -> math -> write and you are done.",
            "Put 'read' then 'math' then 'write' under start.",
            " ".join(["word"] * 41),
        ]
        for text in rejected:
            with self.subTest(text=text), mock.patch(URLOPEN, return_value=api_reply({"text": text})), self.assertLogs("apps.tutor", "INFO"):
                self.assertEqual(ai_service.get_hint(104, LOOP, PROFILE)["text"], FALLBACK_HINTS[ErrorType.INFINITE_LOOP])
        # Nothing rejected was cached: the next good reply is used.
        with mock.patch(URLOPEN, return_value=api_reply({"text": "What changes each time around?"})), self.assertLogs("apps.tutor", "INFO"):
            self.assertEqual(ai_service.get_hint(104, LOOP, PROFILE)["text"], "What changes each time around?")

    def test_filter_rules(self):
        self.assertEqual(safety_filter(" ".join(["ok"] * 40), fallback="F", max_words=40), " ".join(["ok"] * 40))
        self.assertEqual(safety_filter(" ".join(["ok"] * 41), fallback="F", max_words=40), "F")
        self.assertEqual(safety_filter("Check if not every value was read.", fallback="F"), "Check if not every value was read.")
        self.assertEqual(safety_filter("You need read and write.", fallback="F"), "You need read and write.")
        self.assertEqual(safety_filter("You need read, math and write.", fallback="F"), "F")
        self.assertEqual(safety_filter("SET, READ, WRITE", fallback="F"), "F")

    def test_cache_hit(self):
        good = "What changes each time around the loop?"
        with mock.patch(URLOPEN, return_value=api_reply({"text": good})) as urlopen, self.assertLogs("apps.tutor", "INFO"):
            first = ai_service.get_hint(105, LOOP, PROFILE)
            second = ai_service.get_hint(105, Diagnosis(ErrorType.INFINITE_LOOP, "other", 9, (Concept.LOOP,)), None)
            self.assertEqual(urlopen.call_count, 1)
            # A different level, error type or concept is a different entry.
            ai_service.get_hint(106, LOOP, PROFILE)
            ai_service.get_hint(105, Diagnosis(ErrorType.TIMEOUT, "loop1", 9, (Concept.LOOP,)), PROFILE)
            ai_service.get_hint(105, Diagnosis(ErrorType.INFINITE_LOOP, "loop1", 9, (Concept.VARIABLE,)), PROFILE)
            self.assertEqual(urlopen.call_count, 4)
        self.assertEqual(first, second)

    def test_failures_are_not_cached(self):
        with mock.patch(URLOPEN, side_effect=TimeoutError()), self.assertLogs("apps.tutor", "INFO"):
            ai_service.get_hint(107, LOOP, PROFILE)
        with mock.patch(URLOPEN, return_value=api_reply({"text": "Is the condition ever false?"})), self.assertLogs("apps.tutor", "INFO"):
            self.assertEqual(ai_service.get_hint(107, LOOP, PROFILE)["text"], "Is the condition ever false?")

    @override_settings(AI_RATE_LIMIT=2)
    def test_rate_limit_per_student(self):
        other = {**PROFILE, "pseudonym": "another-student"}
        with mock.patch(URLOPEN, side_effect=TimeoutError()) as urlopen, self.assertLogs("apps.tutor", "INFO"):
            for _ in range(4):
                ai_service.get_hint(108, LOOP, PROFILE)
            self.assertEqual(urlopen.call_count, 2)
            ai_service.get_hint(108, LOOP, other)  # each student has their own budget
            self.assertEqual(urlopen.call_count, 3)

    def test_no_key_or_model_never_calls_the_api(self):
        for overrides in [{"OPENAI_API_KEY": ""}, {"AI_MODEL_FAST": ""}]:
            with self.subTest(**overrides), override_settings(**overrides), mock.patch(URLOPEN) as urlopen:
                self.assertEqual(ai_service.get_hint(109, LOOP, PROFILE)["text"], FALLBACK_HINTS[ErrorType.INFINITE_LOOP])
            urlopen.assert_not_called()

    def test_refusal_falls_back(self):
        body = {"choices": [{"message": {"content": None, "refusal": "no"}}], "usage": {}}
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps(body).encode()
        with mock.patch(URLOPEN, return_value=response), self.assertLogs("apps.tutor", "INFO") as logs:
            self.assertEqual(ai_service.phrase_review({})["text"], "No levels played yet. Ready when you are!")
        self.assertIn("outcome=refusal", logs.output[0])


class SchemaTests(SimpleTestCase):
    def test_validator(self):
        summary = SCHEMAS["teacher_summary"]
        self.assertEqual(validate({"summary": "s", "stuck_concept": None, "suggestion": ""}, summary), [])
        self.assertTrue(validate({"summary": "s", "stuck_concept": "recursion", "suggestion": ""}, summary))
        self.assertTrue(validate({"summary": "s", "suggestion": ""}, summary))
        level = SCHEMAS["propose_level"]
        self.assertEqual(validate({"statement": "s", "solution_py": "", "inputs": [[1, "a"], []]}, level), [])
        self.assertTrue(validate({"statement": "s", "solution_py": "", "inputs": [[1.5]]}, level))
        self.assertTrue(validate({"statement": "s", "solution_py": "", "inputs": [[True]]}, level))

    def test_schemas_are_strict(self):
        def check(schema):
            if schema.get("type") == "object":
                self.assertIs(schema["additionalProperties"], False)
                self.assertEqual(set(schema["required"]), set(schema["properties"]))
            for sub in [*schema.get("properties", {}).values(), *([schema["items"]] if "items" in schema else []), *schema.get("anyOf", [])]:
                check(sub)

        self.assertEqual(set(SCHEMAS), set(ai_service.TASKS))
        for schema in SCHEMAS.values():
            check(schema)

    def test_prompt_files_exist(self):
        for _, stem, _ in ai_service.TASKS.values():
            self.assertTrue(ai_service._prompt(stem).strip())


@AI_ON
class TeacherSummaryProfileTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_sends_stats_without_identifiers(self):
        from contracts.models import ConceptStats, StudentProfile

        student = get_user_model().objects.create_user("zorbakid42", password="x", email="zorba@example.com")
        profile = StudentProfile.objects.create(student=student)
        ConceptStats.objects.create(profile=profile, concept=Concept.LOOP, attempts=5, successes=1, error_counts={"infinite_loop": 4})
        reply = {"summary": "Four of five loop runs never stopped.", "stuck_concept": "loop", "suggestion": "Ask what makes the loop end."}
        with mock.patch(URLOPEN, return_value=api_reply(reply)) as urlopen, self.assertLogs("apps.tutor", "INFO"):
            self.assertEqual(ai_service.summarize_for_teacher(student.id, 999), reply)
        sent = json.dumps(sent_body(urlopen)[1])
        self.assertIn('\\"infinite_loop\\": 4', sent)
        for private in [str(profile.pseudonym), "zorba@example.com", "zorbakid42"]:
            self.assertNotIn(private, sent)
