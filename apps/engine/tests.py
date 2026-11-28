from django.test import SimpleTestCase

from .interpreter import Limits, Status, run
from .program import validate_layout, validate_program
from .sandbox import probe_sandbox, run_sandboxed


# --- tiny program builders --------------------------------------------------
def num(v):
    return {"type": "number", "params": {"value": v}}


def read(t=1):
    return {"type": "read", "params": {"tape": t}}


def has_input(t=1):
    return {"type": "has_input", "params": {"tape": t}}


def var(name):
    return {"type": "variable", "params": {"var": name}}


def math(op, left, right):
    return {"type": "math", "params": {"op": op}, "args": {"left": left, "right": right}}


def compare(op, left, right):
    return {"type": "compare", "params": {"op": op}, "args": {"left": left, "right": right}}


def write(value, t=1, id="w"):
    return {"id": id, "type": "write", "params": {"tape": t}, "args": {"value": value}}


def set_(name, value, id="s"):
    return {"id": id, "type": "set", "params": {"var": name}, "args": {"value": value}}


def while_(condition, body, id="loop"):
    return {"id": id, "type": "while", "args": {"condition": condition}, "body": body}


DOUBLE = [while_(has_input(), [write(math("*", read(), num(2)))])]


class CorrectSolutionTests(SimpleTestCase):
    def test_doubles_every_input(self):
        result = run(DOUBLE, [[1, 2, 3]], [[2, 4, 6]])
        self.assertTrue(result["success"])
        self.assertEqual(result["status"], Status.PASSED)
        self.assertIsNone(result["error"])
        self.assertEqual(result["tapes"]["outputs"][0]["actual"], [2, 4, 6])
        self.assertEqual(result["tapes"]["inputs"][0]["consumed"], 3)
        self.assertGreater(result["steps"], 0)

    def test_trace_records_tape_state_per_block(self):
        result = run(DOUBLE, [[1, 2]], [[2, 4]])
        writes = [t for t in result["trace"] if t["block"] == "w"]
        self.assertEqual([t["out"] for t in writes], [[1], [2]])
        self.assertEqual([t["in"] for t in writes], [[1], [2]])

    def test_multiple_input_and_output_tapes(self):
        n = var("n")
        program = [
            while_(has_input(1), [
                set_("n", math("+", read(1), read(2))),
                {"id": "if", "type": "if", "args": {"condition": compare(">", n, num(5))},
                 "body": [write(n, t=1, id="big")], "else": [write(n, t=2, id="small")]},
            ])
        ]
        result = run(program, [[1, 5, 7], [2, 5, 3]], [[10, 10], [3]])
        self.assertTrue(result["success"], result)
        self.assertEqual(result["variables"], {"n": 10})

    def test_repeat_block(self):
        program = [{"type": "repeat", "args": {"times": num(3)}, "body": [write(num(7))]}]
        self.assertTrue(run(program, [], [[7, 7, 7]])["success"])


class WrongOutputTests(SimpleTestCase):
    def test_wrong_value_is_reported_with_position(self):
        program = [while_(has_input(), [write(math("+", read(), num(2)))])]  # + instead of *
        result = run(program, [[1, 2, 3]], [[2, 4, 6]])
        self.assertFalse(result["success"])
        self.assertEqual(result["status"], Status.FAILED)
        self.assertIsNone(result["error"])
        tape = result["tapes"]["outputs"][0]
        self.assertEqual(tape["actual"], [3, 4, 5])
        self.assertFalse(tape["matches"])
        self.assertEqual(tape["first_mismatch"], 0)

    def test_too_few_values(self):
        result = run([write(read())], [[1, 2]], [[1, 2]])
        self.assertEqual(result["status"], Status.FAILED)
        self.assertEqual(result["tapes"]["outputs"][0]["first_mismatch"], 1)

    def test_types_matter(self):
        program = [write({"type": "text", "params": {"value": "2"}})]
        self.assertEqual(run(program, [], [[2]])["status"], Status.FAILED)


class InfiniteLoopTests(SimpleTestCase):
    def test_step_limit_stops_a_loop_that_never_ends(self):
        program = [while_(compare("==", num(1), num(1)), [], id="forever")]
        result = run(program, [], [[1]], limits=Limits(max_steps=500))
        self.assertFalse(result["success"])
        self.assertEqual(result["status"], Status.STEP_LIMIT)
        self.assertEqual(result["error"]["type"], "StepLimitExceeded")
        self.assertEqual(result["steps"], 501)

    def test_loop_that_forgets_to_read_hits_the_limit(self):
        program = [while_(has_input(), [write(num(0))])]
        result = run(program, [[1]], [[1]], limits={"max_steps": 200, "max_output_items": 10_000})
        self.assertEqual(result["status"], Status.STEP_LIMIT)
        self.assertEqual(result["error"]["block"], "loop")

    def test_trace_is_capped(self):
        program = [while_(compare("==", num(1), num(1)), [])]
        result = run(program, [], [[1]], limits=Limits(max_steps=5000, max_trace=50))
        self.assertEqual(len(result["trace"]), 50)
        self.assertTrue(result["trace_truncated"])


class RuntimeErrorTests(SimpleTestCase):
    def assertRuntimeError(self, program, error_type, inputs=None, block=None):
        result = run(program, inputs or [], [[1]])
        self.assertFalse(result["success"])
        self.assertEqual(result["status"], Status.ERROR, result["error"])
        self.assertEqual(result["error"]["type"], error_type)
        self.assertTrue(result["error"]["message"])
        if block:
            self.assertEqual(result["error"]["block"], block)
        return result

    def test_division_by_zero(self):
        self.assertRuntimeError([write(math("//", num(1), num(0)), id="div")], "ZeroDivisionError", block="div")

    def test_reading_an_empty_tape(self):
        result = self.assertRuntimeError([write(read()), write(read(), id="w2")], "EmptyInputError", inputs=[[5]])
        self.assertEqual(result["tapes"]["outputs"][0]["actual"], [5])  # state at the time of the error
        self.assertIn("CT_INPUT_1", result["error"]["message"])

    def test_variable_used_before_set(self):
        self.assertRuntimeError([write(var("x"))], "NameError")

    def test_text_plus_number(self):
        program = [write(math("+", {"type": "text", "params": {"value": "a"}}, num(1)))]
        self.assertRuntimeError(program, "TypeError")

    def test_number_too_large(self):
        program = [set_("x", num(10)), while_(compare("<", num(0), num(1)), [set_("x", math("*", var("x"), var("x")), id="sq")])]
        self.assertRuntimeError(program, "OverflowError", block="sq")


class ProgramValidationTests(SimpleTestCase):
    def test_empty_program(self):
        result = run([], [[1]], [[1]])
        self.assertEqual(result["status"], Status.EMPTY_PROGRAM)
        self.assertEqual(result["error"]["type"], "EmptyProgram")

    def test_empty_slot_is_reported(self):
        program = [{"id": "w", "type": "write", "params": {"tape": 1}, "args": {}}]
        result = run(program, [], [[1]])
        self.assertEqual(result["status"], Status.INVALID_PROGRAM)
        self.assertIn("'value' slot of block 'write' is empty", result["error"]["message"])
        self.assertEqual(result["error"]["block"], "w")

    def test_block_not_allowed_in_level(self):
        allowed = {"write": {"params": {}}, "number": {"params": {}}}
        issues = validate_program([write(read())], n_inputs=1, n_outputs=1, allowed=allowed)
        self.assertEqual(len(issues), 1)
        self.assertIn("block 'read' is not available in this level", issues[0].message)

    def test_param_options_are_enforced(self):
        allowed = {"write": {"params": {}}, "math": {"params": {"op": {"options": ["+"]}}}, "number": {"params": {}}}
        issues = validate_program([write(math("*", num(1), num(2)))], n_inputs=0, n_outputs=1, allowed=allowed)
        self.assertIn("'*' is not allowed here", issues[0].message)

    def test_tape_out_of_range(self):
        issues = validate_program([write(num(1), t=2)], n_inputs=0, n_outputs=1)
        self.assertIn("tape 2 does not exist", issues[0].message)

    def test_value_block_on_its_own(self):
        issues = validate_program([num(1)], n_inputs=0, n_outputs=1)
        self.assertIn("is a value block", issues[0].message)

    def test_garbage_is_rejected_cleanly(self):
        for program in (None, "print('hi')", [1], [{"type": "__import__"}], [{"type": "write", "params": []}]):
            with self.subTest(program=program):
                self.assertEqual(run(program, [], [[1]])["status"], Status.INVALID_PROGRAM)


class FailingBlockTests(SimpleTestCase):
    """Every failed run names the block to blame (the game kicks it out)."""

    def test_passed_run_blames_nothing(self):
        self.assertIsNone(run(DOUBLE, [[1]], [[2]])["failing_block"])

    def test_runtime_error_blames_the_error_block(self):
        program = [write(read(), id="w1"), write(read(), id="w2")]
        result = run(program, [[1]], [[1, 1]])
        self.assertEqual(result["status"], Status.ERROR)
        self.assertEqual(result["failing_block"], "w2")
        self.assertEqual(result["failing_block"], result["error"]["block"])

    def test_wrong_value_blames_the_write_that_wrote_it(self):
        program = [write(num(1), id="ok"), write(num(9), id="bad"), write(num(3), id="late")]
        result = run(program, [[]], [[1, 2, 3]])
        self.assertEqual(result["status"], Status.FAILED)
        self.assertEqual(result["failing_block"], "bad")

    def test_missing_values_blame_the_last_write_to_that_tape(self):
        program = [write(num(1), t=1, id="a"), write(num(5), t=2, id="b")]
        result = run(program, [[]], [[1, 2], [5]])
        self.assertEqual(result["failing_block"], "a")

    def test_tape_never_written_blames_nothing(self):
        result = run([write(num(5), t=2, id="b")], [[]], [[1], [5]])
        self.assertEqual(result["status"], Status.FAILED)
        self.assertIsNone(result["failing_block"])

    def test_step_limit_blames_the_loop(self):
        forever = [while_(compare("==", num(1), num(1)), [set_("x", num(1))], id="loop")]
        result = run(forever, [[]], [[1]], limits=Limits(max_steps=50))
        self.assertEqual(result["failing_block"], "loop")


class LayoutValidationTests(SimpleTestCase):
    def test_valid_layout(self):
        layout = {
            "start": {"x": 24, "y": 24},
            # loose blocks may be unfinished: an empty slot is fine because they never run
            "loose": [{"x": 300, "y": 80.5, "blocks": [{"id": "b9", "type": "write", "params": {"tape": 1}, "args": {}}]},
                      {"x": 10, "y": 400, "blocks": [num(3)]}],
        }
        self.assertEqual(validate_layout(layout), [])
        self.assertEqual(validate_layout({}), [])

    def test_invalid_layouts(self):
        cases = [
            ([], "must be an object"),
            ({"start": {"x": -1, "y": 0}}, "between 0"),
            ({"start": {"x": "1", "y": 0}}, "must be a number"),
            ({"loose": [{"x": 0, "y": 0, "blocks": []}]}, "non-empty"),
            ({"loose": [{"x": 0, "y": 0, "blocks": [{"type": "nope"}]}]}, "block object"),
            ({"loose": [{"x": 0, "y": 0, "blocks": [num(1)], "z": 1}]}, "x, y and blocks"),
            ({"extra": 1}, "unknown field"),
            ({"loose": [{"x": 0, "y": 0, "blocks": [num(1)]}] * 600}, "too many loose stacks"),
            ({"loose": [{"x": 0, "y": 0, "blocks": [num(1)] * 600}]}, "too many loose blocks"),
        ]
        for layout, fragment in cases:
            with self.subTest(layout=str(layout)[:60]):
                issues = validate_layout(layout)
                self.assertTrue(issues)
                self.assertIn(fragment, str(issues[0]))


class SandboxTests(SimpleTestCase):
    def payload(self, program, inputs, expected, **limits):
        return {"program": program, "inputs": inputs, "expected_outputs": expected, "limits": limits or None}

    def test_correct_solution_in_sandbox(self):
        result = run_sandboxed(self.payload(DOUBLE, [[1, 2, 3]], [[2, 4, 6]]))
        self.assertTrue(result["success"])

    def test_runtime_error_in_sandbox(self):
        result = run_sandboxed(self.payload([write(math("%", num(1), num(0)))], [], [[1]]))
        self.assertEqual(result["error"]["type"], "ZeroDivisionError")

    def test_wall_clock_timeout(self):
        program = [while_(compare("==", num(1), num(1)), [])]
        result = run_sandboxed(self.payload(program, [], [[1]], max_steps=10**12), timeout=0.3)
        self.assertEqual(result["status"], Status.TIMEOUT)
        self.assertEqual(result["error"]["type"], "TimeoutError")

    def test_no_filesystem_network_or_subprocess(self):
        for probe in ("open", "socket", "subprocess"):
            with self.subTest(probe=probe):
                self.assertTrue(probe_sandbox(probe)["blocked"])

    def test_memory_limit(self):
        self.assertTrue(probe_sandbox("memory", memory_mb=128)["blocked"])
