"""Level modes framework (apps/levels/modes): registry, config schemas, the dummy mode end to end."""

import copy
import json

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
from apps.engine.program import Issue
from contracts.diagnosis import Concept, ErrorType, error_type_for
from contracts.models import ConceptStats

from .models import Level
from .modes import DEFAULT, MODE_NAMES, Mode, Outcome, all_modes, engine_result, get_mode, is_registered, register
from .modes.config_schema import validate_config
from .schema import validate_level
from .tests import VALID

SNIPPET = [{"id": "w1", "type": "write", "params": {"tape": 1}, "args": {"value": {"id": "n1", "type": "number", "params": {"value": 2}}}}]
DUMMY_CONFIG = {"prompt": "What does it write?", "answer": "Two", "case_sensitive": False, "snippet": SNIPPET}
NO_SANDBOX = override_settings(ENGINE_SANDBOX={**settings.ENGINE_SANDBOX, "ENABLED": False})


def spec():
    return validate_level(copy.deepcopy(VALID), check_solution=False)


class EngineResultTests(SimpleTestCase):
    """A mode's outcome becomes an engine-shaped result that classifies back to its ErrorType."""

    def test_every_error_type_round_trips_through_error_type_for(self):
        for error_type in ErrorType:
            with self.subTest(error_type=error_type):
                result = engine_result(error_type, spec(), message="m", failing_block="b1")
                self.assertEqual(error_type_for(result), error_type)
                self.assertFalse(result["success"])

    def test_solved_is_passed(self):
        result = engine_result(None, spec(), failing_block="b1")
        self.assertEqual(result["status"], "passed")
        self.assertIsNone(error_type_for(result))
        self.assertIsNone(result["failing_block"])

    def test_has_what_record_attempt_and_the_player_read(self):
        result = engine_result(ErrorType.WRONG_OUTPUT, spec())
        self.assertEqual(result["trace"], [])
        self.assertEqual([t["name"] for t in result["tapes"]["inputs"]], ["CT_INPUT_1"])
        out = result["tapes"]["outputs"][0]
        self.assertEqual((out["actual"], out["matches"]), ([], False))
        json.dumps(result)


class RegistryTests(SimpleTestCase):
    def test_every_mode_name_is_registered(self):
        for name in (DEFAULT, "dummy", "fill_condition", "fix_bug", "predict_output", "convert_construct"):
            self.assertIn(name, MODE_NAMES)
            self.assertTrue(is_registered(name))
            self.assertEqual(get_mode(name).name, name)
        self.assertEqual({m.name for m in all_modes()}, set(MODE_NAMES))
        with self.assertRaises(KeyError):
            get_mode("not_a_mode")

    def test_every_mode_is_complete(self):
        for mode in all_modes():
            with self.subTest(mode=mode.name):
                self.assertIn(mode.name, MODE_NAMES)
                self.assertTrue(mode.label)
                self.assertEqual(mode.config_schema.get("type"), "object")
                self.assertIn(None, mode.error_types.values(), "a mode needs an outcome that solves the level")
                for value in mode.error_types.values():
                    self.assertTrue(value is None or isinstance(value, ErrorType))
                if mode.ui:
                    path = settings.BASE_DIR / "static" / "js" / "game" / mode.ui
                    self.assertTrue(path.is_file(), f"missing UI component {path}")

    def test_register_refuses_unknown_and_duplicate_names(self):
        class Unknown(Mode):
            name, label = "nope", "Nope"

        class Duplicate(Mode):
            name, label = "dummy", "Again"

        with self.assertRaises(ValueError):
            register(Unknown)
        with self.assertRaises(ValueError):
            register(Duplicate)

    def test_unknown_outcome_is_a_bug(self):
        mode = get_mode("dummy")
        original = mode.check
        mode.check = lambda config, spec, data: Outcome("surprise")
        try:
            with self.assertRaises(ValueError):
                mode.evaluate(DUMMY_CONFIG, spec(), {})
        finally:
            mode.check = original


class ConfigSchemaTests(SimpleTestCase):
    SCHEMA = {
        "type": "object",
        "additionalProperties": False,
        "required": ["name"],
        "properties": {
            "name": {"type": "string", "minLength": 1, "maxLength": 5},
            "count": {"type": "integer", "minimum": 1, "maximum": 3},
            "flag": {"type": "boolean"},
            "tags": {"type": "array", "maxItems": 2, "items": {"type": "string", "enum": ["a", "b"]}},
        },
    }

    def messages(self, value):
        return [str(issue) for issue in validate_config(self.SCHEMA, value)]

    def test_valid(self):
        self.assertEqual(self.messages({"name": "ok", "count": 2, "flag": True, "tags": ["a"]}), [])

    def test_reports_every_problem_with_a_path(self):
        found = self.messages({"count": 9, "flag": 1, "tags": ["a", "c", "b"], "extra": 0})
        self.assertIn("name: is required", found)
        self.assertIn("count: must be at most 3", found)
        self.assertIn("flag: must be of type boolean", found)
        self.assertIn("tags: must have at most 2 items", found)
        self.assertIn("tags[1]: must be one of 'a', 'b'", found)
        self.assertIn("extra: is not a known setting for this mode", found)

    def test_strings_and_bools_are_strict(self):
        self.assertIn("name: must not be empty", self.messages({"name": "  "}))
        self.assertIn("name: must be at most 5 characters", self.messages({"name": "toolong"}))
        self.assertIn("count: must be of type integer", self.messages({"name": "x", "count": True}))
        self.assertEqual(self.messages([]), ["must be of type object"])


class ModeConfigTests(SimpleTestCase):
    def test_default_takes_no_settings(self):
        mode = get_mode(DEFAULT)
        self.assertEqual(mode.validate({}, spec()), [])
        self.assertTrue(mode.validate({"x": 1}, spec()))

    def test_dummy_schema_and_snippet_check(self):
        mode = get_mode("dummy")
        self.assertEqual(mode.validate(DUMMY_CONFIG, spec()), [])
        self.assertTrue(mode.validate({"prompt": "Q"}, spec()))  # no answer
        bad = {**DUMMY_CONFIG, "snippet": [{"id": "s", "type": "set", "params": {"name": "x"}, "args": {"value": {"type": "number", "params": {"value": 1}}}}]}
        issues = mode.validate(bad, spec())
        self.assertTrue(issues)
        self.assertTrue(all(isinstance(i, Issue) and i.path.startswith("snippet") for i in issues))

    def test_public_config_hides_the_answer(self):
        self.assertEqual(get_mode("dummy").public_config(DUMMY_CONFIG, spec()), {"prompt": "What does it write?"})


class LevelModelModeTests(TestCase):
    def setUp(self):
        teacher = User.objects.create_user("t", password="pw", role=User.Role.TEACHER)
        self.level = Level(activity=Activity.objects.create(owner=teacher, title="A"))
        self.level.apply_spec(spec())

    def test_defaults_to_the_default_mode(self):
        self.level.full_clean()
        self.assertEqual((self.level.mode, self.level.mode_config), (DEFAULT, {}))

    def test_planned_mode_is_refused(self):
        # Any mode in MODE_NAMES that is not registered yet (or, once all are, an unknown name).
        planned = [name for name in MODE_NAMES if not is_registered(name)]
        self.level.mode = planned[0] if planned else "not_a_mode"
        with self.assertRaises(ValidationError) as caught:
            self.level.full_clean()
        self.assertIn("mode", caught.exception.message_dict)

    def test_config_is_validated_by_the_mode(self):
        self.level.mode, self.level.mode_config = "dummy", {"prompt": "Q", "answer": ""}
        with self.assertRaises(ValidationError) as caught:
            self.level.full_clean()
        self.assertIn("mode_config", caught.exception.message_dict)
        self.level.mode_config = DUMMY_CONFIG
        self.level.full_clean()


@NO_SANDBOX
class DummyModePlayTests(TestCase):
    def setUp(self):
        teacher = User.objects.create_user("teacher", password="pw", role=User.Role.TEACHER)
        self.student = User.objects.create_user("student", password="pw")
        activity = Activity.objects.create(owner=teacher, title="A")
        Enrollment.objects.create(student=self.student, activity=activity)
        self.level = Level(activity=activity, order=1, mode="dummy", mode_config=DUMMY_CONFIG)
        self.level.apply_spec(spec())
        self.level.full_clean()
        self.level.save()
        self.client.force_login(self.student)

    def answer(self, text):
        url = reverse("levels:run", args=[self.level.pk])
        return self.client.post(url, {"program": [], "answer": text, "layout": {"start": {"x": 0, "y": 0}, "loose": []}}, content_type="application/json")

    def test_game_data_has_the_mode_but_not_the_answer(self):
        response = self.client.get(reverse("levels:play", args=[self.level.pk]))
        self.assertEqual(response.status_code, 200)
        mode = response.context["game_data"]["mode"]
        self.assertEqual(mode["name"], "dummy")
        self.assertTrue(mode["ui"].endswith("js/game/modes/dummy.js"))
        self.assertEqual(mode["snippet"], SNIPPET)
        self.assertNotIn('"answer"', json.dumps(response.context["game_data"]))
        self.assertContains(response, 'id="mode-panel"')

    def test_correct_answer_passes_and_is_logged(self):
        response = self.answer("  two ")
        data = response.json()
        self.assertEqual(data["status"], "passed")
        self.assertEqual(data["mode"], {"name": "dummy", "outcome": "correct", "answer": "two"})
        self.assertEqual(data["tutor"]["mood"], "happy")
        self.assertTrue(data["progress"]["solved"])
        attempt = Attempt.objects.get()
        self.assertEqual((attempt.result, attempt.program, attempt.layout), ("passed", SNIPPET, None))

    def test_wrong_answer_is_wrong_output_everywhere(self):
        data = self.answer("three").json()
        self.assertEqual(data["status"], "failed")
        self.assertNotIn("Two", data["tutor"]["text"])  # DUM-E never gives the answer
        attempt = Attempt.objects.get()
        self.assertEqual(diagnose(attempt).error_type, ErrorType.WRONG_OUTPUT)
        self.assertEqual(ladder.error_type_of(attempt), ErrorType.WRONG_OUTPUT)
        self.assertEqual(diagnose(attempt).concepts, (Concept.SEQUENCE,))  # from the snippet's blocks

    def test_blank_answer_is_empty_program(self):
        self.answer("   ")
        self.assertEqual(diagnose(Attempt.objects.get()).error_type, ErrorType.EMPTY_PROGRAM)

    def test_student_profile_is_updated(self):
        self.answer("nope")
        self.answer("two")
        stats = ConceptStats.objects.get(profile__student=self.student, concept=Concept.SEQUENCE)
        self.assertEqual((stats.attempts, stats.successes), (2, 1))
        self.assertEqual(stats.error_counts, {ErrorType.WRONG_OUTPUT.value: 1})

    def test_help_ladder_counts_mode_failures(self):
        session = self.client.session
        for _ in range(ladder.hint_after()):
            self.answer("nope")
            entry = ladder.observe(session, Attempt.objects.order_by("-pk").first())
        self.assertEqual(entry["counts"], {ErrorType.WRONG_OUTPUT.value: ladder.hint_after()})

    def test_broken_config_is_reported_not_played(self):
        Level.objects.filter(pk=self.level.pk).update(mode_config={"prompt": "Q"})
        self.assertEqual(self.client.get(reverse("levels:play", args=[self.level.pk])).status_code, 503)
        self.assertEqual(self.answer("two").status_code, 503)
        self.assertFalse(Attempt.objects.exists())


@NO_SANDBOX
class DefaultModeUnchangedTests(TestCase):
    def test_default_level_still_runs_the_program(self):
        teacher = User.objects.create_user("teacher", password="pw", role=User.Role.TEACHER)
        student = User.objects.create_user("student", password="pw")
        activity = Activity.objects.create(owner=teacher, title="A")
        Enrollment.objects.create(student=student, activity=activity)
        level = Level(activity=activity, order=1)
        level.apply_spec(spec())
        level.save()
        self.client.force_login(student)
        response = self.client.post(
            reverse("levels:run", args=[level.pk]), {"program": VALID["solution"], "answer": "ignored"}, content_type="application/json"
        )
        data = response.json()
        self.assertEqual(data["status"], "passed")
        self.assertNotIn("mode", data)
        self.assertEqual(Attempt.objects.get().program, VALID["solution"])
        play = self.client.get(reverse("levels:play", args=[level.pk]))
        self.assertEqual(play.context["game_data"]["mode"], {"name": "default", "label": get_mode(DEFAULT).label, "ui": None, "config": {}, "snippet": None})


@NO_SANDBOX
class EditorModeTests(TestCase):
    def setUp(self):
        self.teacher = User.objects.create_user("alice", password="pw", role=User.Role.TEACHER)
        self.activity = Activity.objects.create(owner=self.teacher, title="Alice class")
        self.client.force_login(self.teacher)
        self.url = reverse("teach:level_create", args=[self.activity.pk])

    def dummy_post(self, **overrides):
        return level_post(**{
            "mode": "dummy",
            "mode-dummy-prompt": "What is written?",
            "mode-dummy-answer": "2",
            "mode-dummy-snippet_code": "CT_OUTPUT_1.append(2)\n",
            **overrides,
        })

    def test_selector_lists_modes_and_hides_the_demo_without_debug(self):
        with override_settings(DEBUG=True):
            response = self.client.get(self.url)
        self.assertContains(response, 'value="dummy"')
        self.assertContains(response, 'data-mode="dummy"')
        self.assertContains(response, "js/teach/level_modes.js")
        self.assertNotContains(self.client.get(self.url), 'value="dummy"')

    def test_post_without_mode_saves_a_default_level(self):
        self.assertEqual(self.client.post(self.url, level_post()).status_code, 302)
        level = Level.objects.get()
        self.assertEqual((level.mode, level.mode_config), (DEFAULT, {}))

    @override_settings(DEBUG=True)
    def test_saves_the_mode_config_from_its_form(self):
        response = self.client.post(self.url, self.dummy_post())
        self.assertEqual(response.status_code, 302, response.context and response.context["form"].errors)
        level = Level.objects.get()
        self.assertEqual(level.mode, "dummy")
        self.assertEqual(level.mode_config["answer"], "2")
        self.assertEqual([b["type"] for b in level.mode_config["snippet"]], ["write"])
        # Editing loads the saved config back into the dummy form, the snippet as Python.
        edit = self.client.get(reverse("teach:level_edit", args=[level.pk]))
        self.assertContains(edit, "CT_OUTPUT_1.append(2)")

    @override_settings(DEBUG=True)
    def test_mode_form_errors_block_saving(self):
        response = self.client.post(self.url, self.dummy_post(**{"mode-dummy-answer": ""}))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].mode_forms["dummy"].errors)
        response = self.client.post(self.url, self.dummy_post(**{"mode-dummy-snippet_code": "x = 1\n"}))  # `set` not allowed
        self.assertEqual(response.status_code, 200)
        self.assertIn("snippet_code", response.context["form"].mode_forms["dummy"].errors)
        self.assertFalse(Level.objects.exists())

    def test_demo_mode_is_refused_without_debug(self):
        self.assertEqual(self.client.post(self.url, self.dummy_post()).status_code, 200)
        self.assertFalse(Level.objects.exists())
