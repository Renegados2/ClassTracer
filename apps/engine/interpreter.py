"""Step-counted interpreter for block programs.

`run()` executes a program (see `apps.engine.program`) against a level's input
tapes and compares what it wrote with the expected output tapes.

The interpreter walks a JSON tree and only ever calls the operations defined
here, so programs have no way to reach the filesystem, network or Python
builtins. `apps.engine.sandbox` additionally runs it in a separate, limited
process.

Pure Python: no Django imports.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from . import blocks as B
from .program import validate_program


class Status:
    PASSED = "passed"
    FAILED = "failed"  # ran fine, wrong output
    ERROR = "error"  # runtime error
    STEP_LIMIT = "step_limit"  # probably an infinite loop
    TIMEOUT = "timeout"  # wall-clock limit hit in the sandbox
    EMPTY_PROGRAM = "empty_program"
    INVALID_PROGRAM = "invalid_program"

    CHOICES = [
        (PASSED, "Passed"),
        (FAILED, "Wrong output"),
        (ERROR, "Runtime error"),
        (STEP_LIMIT, "Step limit exceeded"),
        (TIMEOUT, "Timed out"),
        (EMPTY_PROGRAM, "Empty program"),
        (INVALID_PROGRAM, "Invalid program"),
    ]


@dataclass(frozen=True)
class Limits:
    max_steps: int = 10_000
    max_output_items: int = B.MAX_TAPE_LENGTH
    max_trace: int = 2_000
    max_abs_int: int = 10**15

    @classmethod
    def from_dict(cls, data: dict | None) -> "Limits":
        return cls(**(data or {}))


class RuntimeFault(Exception):
    """A runtime error caused by the student's program."""

    def __init__(self, type_: str, message: str, block: str | None = None):
        super().__init__(message)
        self.type = type_
        self.message = message
        self.block = block


class _StepLimitReached(Exception):
    pass


def _kind(value) -> str:
    if isinstance(value, bool):
        return "true/false"
    if isinstance(value, (int, float)):
        return "number"
    return "text"


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _same_value(a, b) -> bool:
    return _kind(a) == _kind(b) and a == b


class Machine:
    def __init__(self, inputs: list[list], n_outputs: int, limits: Limits):
        self.inputs = [list(tape) for tape in inputs]
        self.cursors = [0] * len(self.inputs)
        self.outputs: list[list] = [[] for _ in range(n_outputs)]
        self.vars: dict = {}
        self.steps = 0
        self.limits = limits
        self.trace: list[dict] = []
        self.trace_truncated = False
        self.current_block: str | None = None  # last block (with an id) that ran
        self.loops: list[str | None] = []  # ids of the loops currently running
        self.writers: list[list] = [[] for _ in range(n_outputs)]  # per output tape: id of the block that wrote each value

    # --- bookkeeping -------------------------------------------------------

    def tick(self, node: dict) -> None:
        if node.get("id"):
            self.current_block = node["id"]
        self.steps += 1
        if self.steps > self.limits.max_steps:
            raise _StepLimitReached

    def snapshot(self, node: dict) -> None:
        if len(self.trace) >= self.limits.max_trace:
            self.trace_truncated = True
            return
        self.trace.append(
            {
                "step": self.steps,
                "block": node.get("id"),
                "in": list(self.cursors),
                "out": [len(tape) for tape in self.outputs],
                "vars": dict(self.vars),
            }
        )

    def fault(self, type_: str, message: str, node: dict) -> RuntimeFault:
        # Value blocks may have no id; fall back to the enclosing block that ran last.
        return RuntimeFault(type_, message, node.get("id") or self.current_block)

    # --- statements --------------------------------------------------------

    def run_list(self, nodes: list) -> None:
        for node in nodes:
            self.execute(node)

    def execute(self, node: dict) -> None:
        self.tick(node)
        btype = node["type"]
        params = node.get("params", {})
        args = node.get("args", {})

        if btype == "set":
            self.vars[params["var"]] = self.evaluate(args["value"])
            self.snapshot(node)
        elif btype == "write":
            value = self.evaluate(args["value"])
            tape = self.outputs[params["tape"] - 1]
            if len(tape) >= self.limits.max_output_items:
                raise self.fault(
                    "OutputLimitError",
                    f"CT_OUTPUT_{params['tape']} is full ({self.limits.max_output_items} values)",
                    node,
                )
            tape.append(value)
            self.writers[params["tape"] - 1].append(node.get("id"))
            self.snapshot(node)
        elif btype == "if":
            condition = bool(self.evaluate(args["condition"]))
            self.snapshot(node)
            self.run_list(node.get("body", []) if condition else node.get("else", []))
        elif btype == "while":
            self.loops.append(node.get("id"))
            while True:
                condition = bool(self.evaluate(args["condition"]))
                self.snapshot(node)
                if not condition:
                    break
                self.run_list(node.get("body", []))
            self.loops.pop()
        elif btype == "repeat":
            times = self.evaluate(args["times"])
            if not isinstance(times, int) or isinstance(times, bool):
                raise self.fault("TypeError", f"repeat needs a whole number, got {_kind(times)} {times!r}", node)
            if times < 0:
                raise self.fault("ValueError", f"can't repeat a negative number of times ({times})", node)
            self.snapshot(node)
            self.loops.append(node.get("id"))
            for _ in range(times):
                self.tick(node)
                self.run_list(node.get("body", []))
            self.loops.pop()
        else:  # pragma: no cover - validate_program rejects unknown types
            raise self.fault("InvalidProgram", f"unknown statement {btype!r}", node)

    # --- expressions -------------------------------------------------------

    def evaluate(self, node: dict):
        self.tick(node)
        btype = node["type"]
        params = node.get("params", {})
        args = node.get("args", {})

        if btype in ("number", "text"):
            return params["value"]
        if btype == "variable":
            name = params["var"]
            if name not in self.vars:
                raise self.fault("NameError", f"variable '{name}' has no value yet; set it first", node)
            return self.vars[name]
        if btype == "read":
            index = params["tape"] - 1
            tape, cursor = self.inputs[index], self.cursors[index]
            if cursor >= len(tape):
                raise self.fault("EmptyInputError", f"CT_INPUT_{index + 1} is empty: there are no more values to read", node)
            self.cursors[index] += 1
            return tape[cursor]
        if btype == "has_input":
            index = params["tape"] - 1
            return self.cursors[index] < len(self.inputs[index])
        if btype == "not":
            return not self.evaluate(args["value"])
        if btype == "logic":
            left = self.evaluate(args["left"])
            if params["op"] == "and":
                return left and self.evaluate(args["right"])
            return left or self.evaluate(args["right"])
        if btype == "compare":
            return self._compare(params["op"], self.evaluate(args["left"]), self.evaluate(args["right"]), node)
        if btype == "math":
            return self._math(params["op"], self.evaluate(args["left"]), self.evaluate(args["right"]), node)
        raise self.fault("InvalidProgram", f"unknown value block {btype!r}", node)  # pragma: no cover

    def _compare(self, op: str, left, right, node: dict) -> bool:
        if op == "==":
            return _same_value(left, right)
        if op == "!=":
            return not _same_value(left, right)
        comparable = (_is_number(left) and _is_number(right)) or (isinstance(left, str) and isinstance(right, str))
        if not comparable:
            raise self.fault("TypeError", f"can't compare {_kind(left)} with {_kind(right)} using {op}", node)
        return {"<": left < right, "<=": left <= right, ">": left > right, ">=": left >= right}[op]

    def _math(self, op: str, left, right, node: dict):
        if op == "+" and isinstance(left, str) and isinstance(right, str):
            result = left + right
            if len(result) > B.MAX_TEXT_LENGTH:
                raise self.fault("ValueError", f"text is too long (limit {B.MAX_TEXT_LENGTH} characters)", node)
            return result
        if not (_is_number(left) and _is_number(right)):
            raise self.fault("TypeError", f"can't use {op} with {_kind(left)} and {_kind(right)}", node)
        if op in ("//", "%") and right == 0:
            raise self.fault("ZeroDivisionError", "can't divide by zero", node)
        result = {
            "+": lambda: left + right,
            "-": lambda: left - right,
            "*": lambda: left * right,
            "//": lambda: left // right,
            "%": lambda: left % right,
        }[op]()
        if isinstance(result, float) and not math.isfinite(result):
            raise self.fault("OverflowError", "the number got too large", node)
        if isinstance(result, int) and abs(result) > self.limits.max_abs_int:
            raise self.fault("OverflowError", f"the number got too large (limit is {self.limits.max_abs_int:,})", node)
        return result


def _first_mismatch(actual: list, expected: list) -> int | None:
    for i in range(max(len(actual), len(expected))):
        if i >= len(actual) or i >= len(expected) or not _same_value(actual[i], expected[i]):
            return i
    return None


def _failing_block(status: str, machine: Machine, expected: list[list], error: dict | None) -> str | None:
    """Id of the block to blame: the error's block, or for wrong output the `write`
    that produced the first wrong value (or the last write to a tape that is missing values)."""
    if error:
        return error.get("block")
    if status != Status.FAILED:
        return None
    for i, exp in enumerate(expected):
        actual = machine.outputs[i] if i < len(machine.outputs) else []
        mismatch = _first_mismatch(actual, exp)
        if mismatch is None:
            continue
        writers = machine.writers[i] if i < len(machine.writers) else []
        if mismatch < len(writers):
            return writers[mismatch]
        return writers[-1] if writers else None
    return None


def _build_result(status: str, machine: Machine, inputs: list[list], expected: list[list], error: dict | None) -> dict:
    outputs = []
    for i, exp in enumerate(expected):
        actual = machine.outputs[i] if i < len(machine.outputs) else []
        mismatch = _first_mismatch(actual, exp)
        outputs.append(
            {
                "name": f"CT_OUTPUT_{i + 1}",
                "actual": actual,
                "expected": list(exp),
                "matches": mismatch is None,
                "first_mismatch": mismatch,
            }
        )
    return {
        "success": status == Status.PASSED,
        "status": status,
        "steps": machine.steps,
        "tapes": {
            "inputs": [
                {"name": f"CT_INPUT_{i + 1}", "values": list(tape), "consumed": machine.cursors[i]}
                for i, tape in enumerate(inputs)
            ],
            "outputs": outputs,
        },
        "variables": dict(machine.vars),
        "error": error,
        "failing_block": _failing_block(status, machine, expected, error),
        "trace": machine.trace,
        "trace_truncated": machine.trace_truncated,
    }


def run(
    program,
    inputs: list[list],
    expected_outputs: list[list],
    *,
    allowed: dict[str, dict] | None = None,
    limits: Limits | dict | None = None,
) -> dict:
    """Run `program` and return a JSON-serialisable result dict.

    Result keys: success, status (see Status), steps, tapes {inputs, outputs},
    variables, error ({type, message, block} or None), failing_block (id of the block
    to blame on error or wrong output, else None), trace, trace_truncated.
    """
    if not isinstance(limits, Limits):
        limits = Limits.from_dict(limits)
    machine = Machine(inputs, len(expected_outputs), limits)

    issues = validate_program(program, n_inputs=len(inputs), n_outputs=len(expected_outputs), allowed=allowed)
    if issues:
        first = issues[0]
        error = {
            "type": "InvalidProgram",
            "message": str(first),
            "block": first.block,
            "details": [str(issue) for issue in issues[:20]],
        }
        return _build_result(Status.INVALID_PROGRAM, machine, inputs, expected_outputs, error)

    if not program:
        error = {"type": "EmptyProgram", "message": "the program has no blocks", "block": None}
        return _build_result(Status.EMPTY_PROGRAM, machine, inputs, expected_outputs, error)

    try:
        machine.run_list(program)
    except _StepLimitReached:
        error = {
            "type": "StepLimitExceeded",
            "message": f"stopped after {limits.max_steps:,} steps; a loop may never end",
            # Point at the innermost running loop: that is what the student should look at.
            "block": next((i for i in reversed(machine.loops) if i), machine.current_block),
        }
        return _build_result(Status.STEP_LIMIT, machine, inputs, expected_outputs, error)
    except RuntimeFault as fault:
        error = {"type": fault.type, "message": fault.message, "block": fault.block}
        return _build_result(Status.ERROR, machine, inputs, expected_outputs, error)
    except MemoryError:
        error = {"type": "MemoryError", "message": "the program used too much memory", "block": machine.current_block}
        return _build_result(Status.ERROR, machine, inputs, expected_outputs, error)

    status = Status.PASSED if all(_first_mismatch(machine.outputs[i], exp) is None for i, exp in enumerate(expected_outputs)) else Status.FAILED
    return _build_result(status, machine, inputs, expected_outputs, None)


__all__ = ["Limits", "RuntimeFault", "Status", "run"]
