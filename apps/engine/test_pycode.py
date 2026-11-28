"""Round-trip tests: blocks -> Python -> blocks, for every block type."""

import copy

from django.test import SimpleTestCase

from . import blocks as B
from .pycode import PythonConversionError, from_python, to_python


def num(v):
    return {"type": "number", "params": {"value": v}, "args": {}}


def text(v):
    return {"type": "text", "params": {"value": v}, "args": {}}


def var(name):
    return {"type": "variable", "params": {"var": name}, "args": {}}


def read(t=1):
    return {"type": "read", "params": {"tape": t}, "args": {}}


def has_input(t=1):
    return {"type": "has_input", "params": {"tape": t}, "args": {}}


def op(kind, o, left, right):
    return {"type": kind, "params": {"op": o}, "args": {"left": left, "right": right}}


def not_(value):
    return {"type": "not", "params": {}, "args": {"value": value}}


def set_(name, value):
    return {"type": "set", "params": {"var": name}, "args": {"value": value}}


def write(value, t=1):
    return {"type": "write", "params": {"tape": t}, "args": {"value": value}}


def if_(cond, body, orelse=None):
    return {"type": "if", "params": {}, "args": {"condition": cond}, "body": body, "else": orelse or []}


def while_(cond, body):
    return {"type": "while", "params": {}, "args": {"condition": cond}, "body": body}


def repeat(times, body):
    return {"type": "repeat", "params": {}, "args": {"times": times}, "body": body}


# One program per block type (value blocks are wrapped in a write/set).
CASES = {
    "set": [set_("total", num(0))],
    "write": [write(num(7), t=2)],
    "if": [if_(compare := op("compare", ">", var("x"), num(3)), [write(var("x"))], [write(num(0), t=2)])],
    "while": [while_(has_input(), [write(read())])],
    "repeat": [repeat(num(3), [write(text("hi"))])],
    "number": [write(num(-2.5)), write(num(42)), write(num(-7)), write(num(1e20))],
    "text": [write(text('quote " and \\ and ñ')), write(text(""))],
    "variable": [set_("n_1", var("_tmp"))],
    "math": [write(op("math", o, read(), num(2))) for o in B.MATH_OPS]
    + [write(op("math", "-", op("math", "*", var("a"), var("b")), op("math", "//", var("c"), num(-1))))],
    "compare": [write(op("compare", o, var("a"), text("b"))) for o in B.COMPARE_OPS]
    + [write(op("compare", "==", op("compare", "<", var("a"), var("b")), var("c")))],
    "logic": [write(op("logic", o, has_input(1), has_input(2))) for o in B.LOGIC_OPS]
    + [write(op("logic", "and", op("logic", "or", var("a"), var("b")), var("c")))],
    "not": [write(not_(has_input())), write(op("compare", "==", not_(var("a")), var("b"))), write(not_(not_(var("a"))))],
    "read": [set_("x", read(2))],
    "has_input": [while_(has_input(2), [set_("x", read(2))]), write(op("compare", "==", has_input(), var("x")))],
}

INPUTS = [[1, 2.5, "a", True], [3]]
N_OUTPUTS = 2


def strip_ids(program):
    program = copy.deepcopy(program)

    def clean(node):
        node.pop("id", None)
        node.setdefault("params", {})
        node.setdefault("args", {})
        if node["type"] == "if":
            node.setdefault("else", [])
        for child in node["args"].values():
            clean(child)
        for key in ("body", "else"):
            for child in node.get(key, []):
                clean(child)

    for node in program:
        clean(node)
    return program


def roundtrip(program, **kwargs):
    code, _ = to_python(program, INPUTS, N_OUTPUTS)
    back, lines = from_python(code, n_inputs=len(INPUTS), n_outputs=N_OUTPUTS, **kwargs)
    return code, back, lines


class RoundTripTests(SimpleTestCase):
    def test_every_block_type_has_a_case(self):
        self.assertEqual(set(CASES), set(B.BLOCKS))

    def test_blocks_to_python_to_blocks(self):
        for btype, program in CASES.items():
            with self.subTest(block=btype):
                code, back, _ = roundtrip(program)
                self.assertEqual(strip_ids(back), strip_ids(program), code)

    def test_python_is_a_fixed_point(self):
        for btype, program in CASES.items():
            with self.subTest(block=btype):
                code, back, _ = roundtrip(program)
                self.assertEqual(to_python(back, INPUTS, N_OUTPUTS)[0], code)

    def test_generation_is_deterministic(self):
        program = CASES["if"] + CASES["while"]
        self.assertEqual(to_python(program, INPUTS, 2), to_python(copy.deepcopy(program), INPUTS, 2))

    def test_whole_program(self):
        program = [b for case in CASES.values() for b in case]
        _, back, _ = roundtrip(program)
        self.assertEqual(strip_ids(back), strip_ids(program))

    def test_empty_program_and_empty_slots(self):
        half_math = {"type": "math", "params": {"op": "+"}, "args": {"right": num(1)}}  # left slot empty
        cases = (
            [],
            [{"type": "write", "params": {"tape": 1}, "args": {}}],
            [{"type": "if", "params": {}, "args": {}, "body": [], "else": []}],
            [set_("x", half_math)],
        )
        for program in cases:
            with self.subTest(program=program):
                _, back, _ = roundtrip(program)
                self.assertEqual(strip_ids(back), strip_ids(program))

    def test_generated_code_looks_like_python(self):
        code, _ = to_python(CASES["while"] + CASES["if"], [[1, 2]], 2)
        self.assertEqual(
            code,
            "# Tapes (set by the level)\n"
            "CT_INPUT_1 = [1, 2]\n"
            "CT_OUTPUT_1 = []\n"
            "CT_OUTPUT_2 = []\n"
            "\n"
            "# Your program\n"
            "while len(CT_INPUT_1) > 0:\n"
            "    CT_OUTPUT_1.append(CT_INPUT_1.pop(0))\n"
            "if x > 3:\n"
            "    CT_OUTPUT_1.append(x)\n"
            "else:\n"
            "    CT_OUTPUT_2.append(0)\n",
        )

    def test_line_map_points_at_statements(self):
        program = [{"id": "w", **while_(has_input(), [{"id": "in", **write({"id": "r", **read()})}])}]
        code, lines = to_python(program, [[1]], 1)
        code_lines = code.splitlines()
        self.assertTrue(code_lines[lines["w"] - 1].startswith("while"))
        self.assertEqual(lines["in"], lines["r"])
        self.assertIn("append", code_lines[lines["in"] - 1])


class HandWrittenPythonTests(SimpleTestCase):
    def convert(self, code, **kwargs):
        program, _ = from_python(code, n_inputs=2, n_outputs=2, **kwargs)
        return strip_ids(program)

    def test_conveniences(self):
        code = (
            "# my solution\n"
            "total = 0  # running sum\n"
            "while len(CT_INPUT_1) > 0:\n"
            "    total += CT_INPUT_1.pop(0)\n"
            "if total > 10:\n"
            "    CT_OUTPUT_1.append(total)\n"
            "elif total > 5:\n"
            "    CT_OUTPUT_2.append(total)\n"
            "for i in range(2):\n"
            "    pass\n"
        )
        program = self.convert(code)
        self.assertEqual(program[1]["body"][0], strip_ids([set_("total", op("math", "+", var("total"), read()))])[0])
        self.assertEqual(program[2]["else"][0]["type"], "if")  # elif -> nested if
        self.assertEqual(program[3]["type"], "repeat")

    def test_tape_header_is_ignored(self):
        self.assertEqual(self.convert("CT_INPUT_1 = [9, 9]\nCT_OUTPUT_1 = []\nx = 1\n"), strip_ids([set_("x", num(1))]))


class ConversionErrorTests(SimpleTestCase):
    def assertError(self, code, fragment, line=None, **kwargs):
        with self.assertRaises(PythonConversionError) as ctx:
            from_python(code, n_inputs=1, n_outputs=1, **kwargs)
        self.assertIn(fragment, ctx.exception.message)
        if line is not None:
            self.assertEqual(ctx.exception.line, line)
        return ctx.exception

    def test_syntax_error(self):
        self.assertError("x = 1\nwhile x >\n", "invalid Python", line=2)

    def test_unsupported_statements(self):
        self.assertError("print(1)", "`print` has no block")
        self.assertError("while 1 == 1:\n    break\n", "`break` has no block", line=2)
        self.assertError("def f():\n    pass\n", "functions")
        self.assertError("import os", "imports aren't available")
        self.assertError("x, y = 1, 2", "only simple assignments")

    def test_unsupported_expressions(self):
        self.assertError("x = 1 / 2", "use `//`")
        self.assertError("x = 2 ** 3", "has no block")
        self.assertError("while True:\n    pass", "True/False have no block")
        self.assertError("x = 1 < 2 < 3", "chained comparisons")
        self.assertError("x = CT_INPUT_1.pop()", "`.pop(0)`")
        self.assertError("x = [1, 2]", "can't be turned into blocks")
        self.assertError("x = -y", "`0 - x`")

    def test_tapes(self):
        self.assertError("CT_OUTPUT_2.append(1)", "tape 2 does not exist")
        self.assertError("x = 1\nCT_INPUT_1 = []", "is a tape set by the level")
        self.assertError("CT_INPUT_1.append(1)", "expected a tape name like CT_OUTPUT_1")
        self.assertError("x = CT_INPUT_1", "is a whole tape")
        self.assertError("CT_INPUT_1.pop(0)", "throws it away")

    def test_loop_counter_cannot_be_used(self):
        self.assertError("for i in range(3):\n    CT_OUTPUT_1.append(i)\n", "loop counter `i`")

    def test_block_not_available_in_level(self):
        allowed = {"write": {"params": {}}, "number": {"params": {}}}
        error = self.assertError("x = 1", "needs the 'set variable' block", line=1, allowed=allowed)
        self.assertIn("isn't available in this level", error.message)
        labels = {"while": "repeat while"}
        self.assertError("CT_OUTPUT_1.append(1)\nwhile 1 == 1:\n    pass", "'repeat while'", line=2, allowed=allowed, labels=labels)

    def test_param_option_not_allowed(self):
        allowed = {"write": {"params": {}}, "number": {"params": {}}, "math": {"params": {"op": {"options": ["+"]}}}}
        self.assertError("CT_OUTPUT_1.append(1 * 2)", 'only allows "+" here', allowed=allowed)

    def test_too_long(self):
        self.assertError("x = 1\n" * 5000, "too long")
