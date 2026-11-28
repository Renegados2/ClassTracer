from django.test import SimpleTestCase

from apps.engine.interpreter import Limits, run

from .summaries import summarize


def num(v):
    return {"type": "number", "params": {"value": v}}


def write(value):
    return {"id": "w", "type": "write", "params": {"tape": 1}, "args": {"value": value}}


class SummaryTests(SimpleTestCase):
    def test_passed(self):
        summary = summarize(run([write(num(1))], [], [[1]]))
        self.assertEqual(summary["mood"], "happy")

    def test_wrong_value(self):
        summary = summarize(run([write(num(2))], [], [[1]]))
        self.assertEqual(summary["text"], "CT_OUTPUT_1, box 1: expected 1 but your program wrote 2.")

    def test_missing_values(self):
        summary = summarize(run([write(num(1))], [], [[1, 2]]))
        self.assertIn("missing 1 value", summary["text"])

    def test_runtime_error_is_short_and_named(self):
        program = [write({"type": "math", "params": {"op": "//"}, "args": {"left": num(1), "right": num(0)}})]
        summary = summarize(run(program, [], [[1]]))
        self.assertEqual(summary["mood"], "worried")
        self.assertTrue(summary["text"].startswith("ZeroDivisionError: "))
        self.assertLess(len(summary["text"]), 140)

    def test_infinite_loop(self):
        loop = {"type": "while", "args": {"condition": {"type": "compare", "params": {"op": "=="}, "args": {"left": num(1), "right": num(1)}}}, "body": []}
        summary = summarize(run([loop], [], [[1]], limits=Limits(max_steps=100)))
        self.assertIn("100 steps", summary["text"])

    def test_empty_and_invalid(self):
        self.assertIn("no blocks yet", summarize(run([], [], [[1]]))["text"])
        invalid = summarize(run([{"id": "w", "type": "write", "params": {"tape": 1}}], [], [[1]]))
        self.assertIn("isn't connected", invalid["text"])
