import copy
import json
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import User
from apps.activities.models import Activity, Enrollment
from apps.analytics.models import Attempt

from .models import Level
from .schema import LevelSchemaError, load_level_file, load_level_json, validate_level

EXAMPLES = Path(settings.BASE_DIR) / "docs" / "examples" / "levels"

VALID = {
    "schema_version": 1,
    "name": "Double it",
    "inputs": {"CT_INPUT_1": [1, 2, 3]},
    "expected_outputs": {"CT_OUTPUT_1": [2, 4, 6]},
    "blocks": [
        {"type": "while", "label": "repeat while"},
        {"type": "has_input", "label": "input has values"},
        {"type": "read", "label": "read"},
        {"type": "write", "label": "write", "params": {"tape": {"options": [1]}}},
        {"type": "math", "label": "math", "params": {"op": {"options": ["*", "+"], "default": "*"}}},
        {"type": "number", "label": "number"},
    ],
    "solution": [
        {"type": "while", "args": {"condition": {"type": "has_input", "params": {"tape": 1}}}, "body": [
            {"type": "write", "params": {"tape": 1}, "args": {"value": {"type": "math", "params": {"op": "*"}, "args": {
                "left": {"type": "read", "params": {"tape": 1}},
                "right": {"type": "number", "params": {"value": 2}},
            }}}}
        ]}
    ],
}


def variant(**changes):
    data = copy.deepcopy(VALID)
    for key, value in changes.items():
        if value is None:
            data.pop(key, None)
        else:
            data[key] = value
    return data


class ValidLevelTests(SimpleTestCase):
    def test_valid_level_loads(self):
        spec = validate_level(VALID)
        self.assertEqual(spec.name, "Double it")
        self.assertEqual(spec.inputs, [[1, 2, 3]])
        self.assertEqual(spec.expected_outputs, [[2, 4, 6]])
        self.assertEqual([b.type for b in spec.blocks][:2], ["while", "has_input"])
        self.assertEqual(spec.allowed["math"], {"params": {"op": {"options": ["*", "+"], "default": "*"}}})

    def test_round_trip(self):
        spec = validate_level(VALID)
        self.assertEqual(validate_level(spec.to_dict()), spec)

    def test_minimal_level(self):
        spec = validate_level({
            "name": "Say 7",
            "expected_outputs": {"CT_OUTPUT_1": [7]},
            "blocks": [{"type": "write"}, {"type": "number"}],
        })
        self.assertEqual(spec.inputs, [])
        self.assertEqual(spec.blocks[0].label, "write to output")  # default label

    def test_example_files_are_valid(self):
        files = sorted(EXAMPLES.glob("*.json"))
        self.assertTrue(files)
        for path in files:
            with self.subTest(path=path.name):
                load_level_file(path)

    def test_load_from_json_text(self):
        self.assertEqual(load_level_json(json.dumps(VALID)).name, "Double it")


class InvalidLevelTests(SimpleTestCase):
    def assertInvalid(self, data, *fragments):
        with self.assertRaises(LevelSchemaError) as ctx:
            validate_level(data)
        text = str(ctx.exception)
        for fragment in fragments:
            self.assertIn(fragment, text)
        return ctx.exception

    def test_not_an_object(self):
        self.assertInvalid([1, 2], "a level must be a JSON object")

    def test_bad_json_text(self):
        with self.assertRaises(LevelSchemaError) as ctx:
            load_level_json('{"name": "x",}')
        self.assertIn("is not valid JSON", str(ctx.exception))
        self.assertIn("line 1", str(ctx.exception))

    def test_missing_required_fields(self):
        error = self.assertInvalid({"name": "x"}, "expected_outputs: this field is required", "blocks: this field is required")
        self.assertEqual(len(error.issues), 2)

    def test_typo_gets_a_suggestion(self):
        self.assertInvalid(variant(expected_output={"CT_OUTPUT_1": [1]}), "expected_output: unknown field; did you mean 'expected_outputs'?")

    def test_tape_names_must_be_numbered_from_one(self):
        self.assertInvalid(
            variant(inputs={"CT_INPUT_1": [1], "CT_INPUT_3": [2]}),
            "inputs.CT_INPUT_3: tapes must be numbered consecutively from 1 (missing CT_INPUT_2)",
        )

    def test_tape_name_format(self):
        self.assertInvalid(variant(inputs={"input1": [1]}), "inputs.input1: tape names must look like CT_INPUT_1")

    def test_tape_must_be_array_of_scalars(self):
        self.assertInvalid(variant(inputs={"CT_INPUT_1": "1,2,3"}), "inputs.CT_INPUT_1: must be an array of values")
        self.assertInvalid(variant(inputs={"CT_INPUT_1": [1, None, [2]]}), "inputs.CT_INPUT_1[1]: tape values must be numbers", "inputs.CT_INPUT_1[2]")

    def test_needs_an_output_tape(self):
        self.assertInvalid(variant(expected_outputs={}), "expected_outputs: needs at least one tape")

    def test_unknown_block_type(self):
        self.assertInvalid(variant(blocks=[{"type": "writ"}]), "blocks[0].type: unknown block type 'writ'; did you mean 'write'?")

    def test_duplicate_block(self):
        blocks = VALID["blocks"] + [{"type": "read", "label": "again"}]
        self.assertInvalid(variant(blocks=blocks), "block 'read' is already listed at blocks[2]")

    def test_unknown_param(self):
        blocks = [{"type": "write", "params": {"colour": {}}}, {"type": "number"}]
        self.assertInvalid(variant(blocks=blocks, solution=None), "blocks[0].params.colour: block 'write' has no parameter 'colour' (valid parameters: tape)")

    def test_param_option_out_of_range(self):
        blocks = [{"type": "write", "params": {"tape": {"options": [2]}}}, {"type": "number"}]
        self.assertInvalid(variant(blocks=blocks, solution=None), "blocks[0].params.tape.options[0]: tape 2 does not exist: this level has 1 CT_OUTPUT tape(s)")

    def test_default_must_be_an_option(self):
        blocks = [{"type": "write"}, {"type": "math", "params": {"op": {"options": ["+"], "default": "*"}}}, {"type": "number"}]
        self.assertInvalid(variant(blocks=blocks, solution=None), "blocks[1].params.op.default: '*' is not one of the options ['+']")

    def test_empty_label(self):
        self.assertInvalid(variant(blocks=[{"type": "write", "label": " "}, {"type": "number"}], solution=None), "blocks[0].label: must be a non-empty string")

    def test_write_required_when_there_are_outputs(self):
        self.assertInvalid(variant(blocks=[{"type": "while"}, {"type": "has_input"}], solution=None), "the 'write' block must be allowed")

    def test_value_blocks_required(self):
        self.assertInvalid(variant(blocks=[{"type": "write"}], solution=None), "write need value blocks")

    def test_solution_uses_disallowed_block(self):
        blocks = [b for b in VALID["blocks"] if b["type"] != "number"]
        self.assertInvalid(variant(blocks=blocks), "solution[0].body[0].args.value.args.right: block 'number' is not available in this level")

    def test_solution_must_solve_the_level(self):
        self.assertInvalid(
            variant(expected_outputs={"CT_OUTPUT_1": [2, 4, 7]}),
            "solution: the solution writes [2, 4, 6] to CT_OUTPUT_1, but expected_outputs says [2, 4, 7]",
        )

    def test_reports_every_problem_at_once(self):
        error = self.assertInvalid({"name": "", "inputs": [], "expected_outputs": {"CT_OUTPUT_1": [1]}, "blocks": []})
        self.assertEqual({issue.path for issue in error.issues}, {"name", "inputs", "blocks"})

    def test_unsupported_schema_version(self):
        self.assertInvalid(variant(schema_version=2), "schema_version: unsupported version 2")


class LevelModelTests(TestCase):
    def setUp(self):
        teacher = User.objects.create_user("t", password="pw", role=User.Role.TEACHER)
        self.activity = Activity.objects.create(owner=teacher, title="A")

    def test_clean_maps_schema_errors_to_fields(self):
        level = Level(activity=self.activity, name="L", inputs={"CT_INPUT_2": [1]}, expected_outputs={}, available_blocks=[])
        with self.assertRaises(ValidationError) as ctx:
            level.full_clean()
        self.assertEqual(set(ctx.exception.message_dict) >= {"inputs", "expected_outputs", "available_blocks"}, True)

    def test_apply_spec_round_trip(self):
        level = Level(activity=self.activity, order=1)
        level.apply_spec(validate_level(VALID))
        level.full_clean()
        level.save()
        self.assertEqual(level.spec(), validate_level(VALID))

    def test_one_test_per_activity(self):
        spec = validate_level(VALID)
        first = Level(activity=self.activity, is_test=True)
        first.apply_spec(spec)
        first.save()
        second = Level(activity=self.activity, is_test=True, order=2)
        second.apply_spec(spec)
        with self.assertRaises(ValidationError) as ctx:
            second.full_clean()
        self.assertIn("already has a Test", str(ctx.exception))


@override_settings(ENGINE_SANDBOX={**settings.ENGINE_SANDBOX, "ENABLED": False})
class PlayViewTests(TestCase):
    def setUp(self):
        self.teacher = User.objects.create_user("teacher", password="pw", role=User.Role.TEACHER)
        self.other_teacher = User.objects.create_user("other", password="pw", role=User.Role.TEACHER)
        self.student = User.objects.create_user("student", password="pw")
        self.outsider = User.objects.create_user("outsider", password="pw")
        self.activity = Activity.objects.create(owner=self.teacher, title="A")
        Enrollment.objects.create(student=self.student, activity=self.activity)
        self.level = Level(activity=self.activity, order=1)
        self.level.apply_spec(validate_level(VALID))
        self.level.save()
        self.play_url = reverse("levels:play", args=[self.level.pk])
        self.run_url = reverse("levels:run", args=[self.level.pk])

    def post_program(self, program):
        return self.client.post(self.run_url, json.dumps({"program": program}), content_type="application/json")

    def test_enrolled_student_sees_the_game(self):
        self.client.force_login(self.student)
        response = self.client.get(self.play_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="game-data"')
        self.assertContains(response, "&lt;/&gt;")

    def test_others_get_404(self):
        for user in (self.outsider, self.other_teacher):
            self.client.force_login(user)
            self.assertEqual(self.client.get(self.play_url).status_code, 404)
            self.assertEqual(self.post_program([]).status_code, 404)

    def test_anonymous_is_redirected_to_login(self):
        self.assertRedirects(self.client.get(self.play_url), f"{reverse('accounts:login')}?next={self.play_url}")

    def test_run_records_attempt_and_returns_tutor_message(self):
        self.client.force_login(self.student)
        response = self.post_program(VALID["solution"])
        data = response.json()
        self.assertTrue(data["success"])
        self.assertEqual(data["tutor"]["mood"], "happy")
        attempt = Attempt.objects.get()
        self.assertEqual((attempt.student, attempt.level, attempt.result), (self.student, self.level, "passed"))
        self.assertEqual(attempt.output, [[2, 4, 6]])

    def test_runtime_error_is_summarized(self):
        self.client.force_login(self.student)
        program = [{"id": "w", "type": "write", "params": {"tape": 1}, "args": {"value": {"type": "read", "params": {"tape": 1}}}}] * 4
        data = self.post_program(program).json()
        self.assertEqual(data["error"]["type"], "EmptyInputError")
        self.assertIn("EmptyInputError", data["tutor"]["text"])
        self.assertEqual(Attempt.objects.get().error["type"], "EmptyInputError")

    def test_layout_is_saved_and_loose_blocks_do_not_run(self):
        self.client.force_login(self.student)
        loose_write = {"id": "x1", "type": "write", "params": {"tape": 1}, "args": {"value": {"type": "number", "params": {"value": 99}}}}
        layout = {"start": {"x": 20, "y": 30}, "loose": [{"x": 400, "y": 120, "blocks": [loose_write]}]}
        response = self.client.post(
            self.run_url, json.dumps({"program": VALID["solution"], "layout": layout}), content_type="application/json"
        )
        self.assertTrue(response.json()["success"])  # the loose write of 99 was ignored
        self.assertEqual(Attempt.objects.get().layout, layout)

    def test_unusable_layout_still_runs_but_is_not_stored(self):
        self.client.force_login(self.student)
        too_many = {"loose": [{"x": 0, "y": 0, "blocks": [{"type": "number", "params": {"value": 1}}]}] * 300}
        for layout in ({"loose": "no"}, too_many):
            response = self.client.post(
                self.run_url, json.dumps({"program": VALID["solution"], "layout": layout}), content_type="application/json"
            )
            self.assertTrue(response.json()["success"])
        self.assertEqual([a.layout for a in Attempt.objects.all()], [None, None])

    def test_wrong_output_names_the_failing_block(self):
        self.client.force_login(self.student)
        program = [{"id": "w7", "type": "write", "params": {"tape": 1}, "args": {"value": {"type": "number", "params": {"value": 5}}}}]
        data = self.post_program(program).json()
        self.assertEqual((data["status"], data["failing_block"]), ("failed", "w7"))

    def test_owner_preview_does_not_record_attempts(self):
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get(self.play_url).status_code, 200)
        self.assertEqual(self.post_program(VALID["solution"]).status_code, 200)
        self.assertFalse(Attempt.objects.exists())

    def test_bad_payload(self):
        self.client.force_login(self.student)
        response = self.client.post(self.run_url, "nope", content_type="application/json")
        self.assertEqual(response.status_code, 400)


class SandboxedRunViewTest(TestCase):
    """One end-to-end request through the real sandbox."""

    def test_run_through_sandbox(self):
        teacher = User.objects.create_user("teacher", password="pw", role=User.Role.TEACHER)
        student = User.objects.create_user("student", password="pw")
        activity = Activity.objects.create(owner=teacher, title="A")
        Enrollment.objects.create(student=student, activity=activity)
        level = Level(activity=activity, order=1)
        level.apply_spec(validate_level(VALID))
        level.save()
        self.client.force_login(student)
        response = self.client.post(
            reverse("levels:run", args=[level.pk]), json.dumps({"program": VALID["solution"]}), content_type="application/json"
        )
        self.assertTrue(response.json()["success"])
