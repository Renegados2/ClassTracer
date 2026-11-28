"""Block program <-> Python source.

`to_python` is deterministic: the same program always produces the same text.
`from_python` accepts the subset of Python that maps one-to-one onto blocks
(exactly what `to_python` emits, plus a few conveniences such as `x += 1`,
`elif`, comments and blank lines) and raises PythonConversionError with a line
number for anything else.

Round trip guarantees (see apps/engine/test_pycode.py):
    from_python(to_python(p)) == p      (ignoring block ids)
    to_python(from_python(code)) is a fixed point after one pass

The source is only parsed with `ast`, never compiled or executed.
Pure Python: no Django imports.
"""

from __future__ import annotations

import ast
import json
import math
import re
import warnings
from dataclasses import dataclass

from . import blocks as B
from .program import check_param_value

INDENT = "    "
MAX_SOURCE_CHARS = 20_000
TAPE_RE = re.compile(r"CT_(INPUT|OUTPUT)_([1-9][0-9]*)")

MATH_AST = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.FloorDiv: "//", ast.Mod: "%"}
COMPARE_AST = {ast.Eq: "==", ast.NotEq: "!=", ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">="}
LOGIC_AST = {ast.And: "and", ast.Or: "or"}

# Python shape of each block, shown in the palette while in code view.
SNIPPETS = {
    "set": "x = ...",
    "write": "CT_OUTPUT_1.append(...)",
    "if": "if ...:\n    pass\nelse:\n    pass",
    "while": "while ...:\n    pass",
    "repeat": "for _ in range(...):\n    pass",
    "number": "0",
    "text": '""',
    "variable": "x",
    "math": "(... + ...)",
    "compare": "(... == ...)",
    "logic": "(... and ...)",
    "not": "(not ...)",
    "read": "CT_INPUT_1.pop(0)",
    "has_input": "len(CT_INPUT_1) > 0",
}


# ---------------------------------------------------------------------------
# Blocks -> Python
# ---------------------------------------------------------------------------


def _literal(value) -> str:
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)  # always a valid Python literal
    if isinstance(value, float):
        return repr(value)
    return str(value)


def _expr(node) -> str:
    """Composite expressions are always parenthesised, so nesting is unambiguous."""
    if node is None:
        return "..."  # empty slot
    params, args = node.get("params", {}), node.get("args", {})
    btype = node["type"]
    if btype in ("number", "text"):
        return _literal(params["value"])
    if btype == "variable":
        return params["var"]
    if btype == "read":
        return f"CT_INPUT_{params['tape']}.pop(0)"
    if btype == "has_input":
        return f"(len(CT_INPUT_{params['tape']}) > 0)"
    if btype == "not":
        return f"(not {_expr(args.get('value'))})"
    if btype in ("math", "compare", "logic"):
        return f"({_expr(args.get('left'))} {params['op']} {_expr(args.get('right'))})"
    raise ValueError(f"unknown value block {btype!r}")


def _top(text: str) -> str:
    """Drop one pair of outer parentheses for statement-level expressions."""
    if text.startswith("(") and text.endswith(")"):
        depth = 0
        for i, ch in enumerate(text):
            depth += ch == "("
            depth -= ch == ")"
            if depth == 0 and i < len(text) - 1:
                return text  # the outer pair closes early: "(a) + (b)"
        return text[1:-1]
    return text


def _mark(node, line: int, lines: dict) -> None:
    if node is None:
        return
    if node.get("id"):
        lines[node["id"]] = line
    for child in node.get("args", {}).values():
        _mark(child, line, lines)


def _block(nodes, depth: int, out: list[str], lines: dict) -> None:
    if not nodes:
        out.append(INDENT * depth + "pass")
        return
    for node in nodes:
        _statement(node, depth, out, lines)


def _statement(node, depth: int, out: list[str], lines: dict) -> None:
    pad = INDENT * depth
    params, args = node.get("params", {}), node.get("args", {})
    _mark(node, len(out) + 1, lines)
    btype = node["type"]
    if btype == "set":
        out.append(f"{pad}{params['var']} = {_top(_expr(args.get('value')))}")
    elif btype == "write":
        out.append(f"{pad}CT_OUTPUT_{params['tape']}.append({_top(_expr(args.get('value')))})")
    elif btype == "if":
        out.append(f"{pad}if {_top(_expr(args.get('condition')))}:")
        _block(node.get("body", []), depth + 1, out, lines)
        if node.get("else"):
            out.append(f"{pad}else:")
            _block(node["else"], depth + 1, out, lines)
    elif btype == "while":
        out.append(f"{pad}while {_top(_expr(args.get('condition')))}:")
        _block(node.get("body", []), depth + 1, out, lines)
    elif btype == "repeat":
        out.append(f"{pad}for _ in range({_top(_expr(args.get('times')))}):")
        _block(node.get("body", []), depth + 1, out, lines)
    else:
        raise ValueError(f"unknown statement block {btype!r}")


def to_python(program: list, inputs: list[list], n_outputs: int) -> tuple[str, dict[str, int]]:
    """Return (source, lines) where lines maps block id -> 1-based line number."""
    out = ["# Tapes (set by the level)"]
    for i, tape in enumerate(inputs):
        out.append(f"CT_INPUT_{i + 1} = [{', '.join(_literal(v) for v in tape)}]")
    for i in range(n_outputs):
        out.append(f"CT_OUTPUT_{i + 1} = []")
    out += ["", "# Your program"]
    lines: dict[str, int] = {}
    if program:
        _block(program, 0, out, lines)
    else:
        out.append("pass")
    return "\n".join(out) + "\n", lines


def program_to_python(program: list) -> str:
    """Just the program (no tape header), e.g. for a teacher's solution editor."""
    out: list[str] = []
    if program:
        _block(program, 0, out, {})
    return "\n".join(out) + ("\n" if out else "")


# ---------------------------------------------------------------------------
# Python -> blocks
# ---------------------------------------------------------------------------


@dataclass
class PythonConversionError(Exception):
    message: str
    line: int | None = None

    def __str__(self) -> str:
        return f"line {self.line}: {self.message}" if self.line else self.message


def _source(node: ast.AST) -> str:
    text = ast.unparse(node).splitlines()[0]
    return text if len(text) <= 50 else text[:47] + "..."


class _Converter:
    def __init__(self, n_inputs: int, n_outputs: int, allowed: dict | None, labels: dict | None):
        self.n_inputs = n_inputs
        self.n_outputs = n_outputs
        self.allowed = allowed
        self.labels = labels or {}
        self.count = 0
        self.lines: dict[str, int] = {}
        self.line = 1  # line of the statement being converted

    # --- helpers ------------------------------------------------------------

    def fail(self, message: str, node: ast.AST | None = None):
        raise PythonConversionError(message, getattr(node, "lineno", None) or self.line)

    def new(self, btype: str, node: ast.AST, **params) -> dict:
        if self.allowed is not None and btype not in self.allowed:
            label = self.labels.get(btype) or B.BLOCKS[btype].label
            self.fail(f"`{_source(node)}` needs the '{label}' block, which isn't available in this level", node)
        self.count += 1
        block = {"id": f"b{self.count}", "type": btype, "params": {}, "args": {}}
        self.lines[block["id"]] = self.line
        spec = B.BLOCKS[btype]
        for name, value in params.items():
            self.set_param(block, spec.param(name), value, node)
        return block

    def set_param(self, block: dict, param: B.ParamSpec, value, node: ast.AST) -> None:
        error = check_param_value(param, value, self.n_inputs, self.n_outputs)
        if error:
            self.fail(f"`{_source(node)}`: {param.name} {error}", node)
        options = ((self.allowed or {}).get(block["type"], {}).get("params", {}).get(param.name, {})).get("options")
        if options is not None and value not in options:
            shown = ", ".join(_literal(o) for o in options)
            self.fail(f"`{_source(node)}`: this level only allows {shown} here", node)
        block["params"][param.name] = value

    def tape(self, name_node: ast.AST, kind: str) -> int:
        if not isinstance(name_node, ast.Name):
            self.fail(f"expected a tape name like CT_{kind}_1, got `{_source(name_node)}`", name_node)
        match = TAPE_RE.fullmatch(name_node.id)
        if not match or match.group(1) != kind:
            self.fail(f"expected a tape name like CT_{kind}_1, got `{name_node.id}`", name_node)
        return int(match.group(2))

    def var_name(self, name: str, node: ast.AST) -> str:
        if TAPE_RE.fullmatch(name):
            self.fail(f"{name} is a tape set by the level; you can't assign to it", node)
        return name

    # --- statements ---------------------------------------------------------

    def body(self, statements: list[ast.stmt]) -> list[dict]:
        result = []
        for stmt in statements:
            block = self.statement(stmt)
            if block is not None:
                result.append(block)
        return result

    def statement(self, stmt: ast.stmt) -> dict | None:
        self.line = stmt.lineno
        if isinstance(stmt, ast.Pass) or (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and stmt.value.value is Ellipsis):
            return None
        if isinstance(stmt, ast.Assign):
            if len(stmt.targets) != 1 or not isinstance(stmt.targets[0], ast.Name):
                self.fail("only simple assignments like `x = 5` can become blocks", stmt)
            block = self.new("set", stmt, var=self.var_name(stmt.targets[0].id, stmt))
            block["args"]["value"] = self.expr(stmt.value)
            return _drop_empty(block)
        if isinstance(stmt, ast.AugAssign):
            if not isinstance(stmt.target, ast.Name) or type(stmt.op) not in MATH_AST:
                self.fail(f"`{_source(stmt)}` can't become blocks; write it as `x = x + 1`", stmt)
            name = self.var_name(stmt.target.id, stmt)
            block = self.new("set", stmt, var=name)
            math_block = self.new("math", stmt, op=MATH_AST[type(stmt.op)])
            math_block["args"] = {"left": self.new("variable", stmt, var=name), "right": self.expr(stmt.value)}
            block["args"]["value"] = _drop_empty(math_block)
            return block
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
            return self.call_statement(stmt.value)
        if isinstance(stmt, ast.If):
            block = self.new("if", stmt)
            block["args"]["condition"] = self.expr(stmt.test)
            block["body"] = self.body(stmt.body)
            block["else"] = self.body(stmt.orelse)
            return _drop_empty(block)
        if isinstance(stmt, ast.While):
            if stmt.orelse:
                self.fail("`while ... else` has no block", stmt)
            block = self.new("while", stmt)
            block["args"]["condition"] = self.expr(stmt.test)
            block["body"] = self.body(stmt.body)
            return _drop_empty(block)
        if isinstance(stmt, ast.For):
            return self.for_statement(stmt)
        hints = {
            ast.Break: "`break` has no block; end the loop with its condition instead",
            ast.Continue: "`continue` has no block; use an `if` inside the loop instead",
            ast.FunctionDef: "functions (`def`) have no block",
            ast.Return: "`return` has no block",
            ast.Import: "imports aren't available",
            ast.ImportFrom: "imports aren't available",
        }
        self.fail(hints.get(type(stmt), f"`{_source(stmt)}` can't be turned into blocks"), stmt)

    def call_statement(self, call: ast.Call) -> dict:
        func = call.func
        if isinstance(func, ast.Attribute) and func.attr == "append":
            tape = self.tape(func.value, "OUTPUT")
            if len(call.args) != 1 or call.keywords:
                self.fail("append takes exactly one value: `CT_OUTPUT_1.append(value)`", call)
            block = self.new("write", call, tape=tape)
            block["args"]["value"] = self.expr(call.args[0])
            return _drop_empty(block)
        if isinstance(func, ast.Name) and func.id == "print":
            self.fail("`print` has no block; write output with `CT_OUTPUT_1.append(value)`", call)
        if isinstance(func, ast.Attribute) and func.attr == "pop":
            self.fail("this reads a value and throws it away; store it instead: `x = CT_INPUT_1.pop(0)`", call)
        self.fail(f"`{_source(call)}` can't be turned into blocks", call)

    def for_statement(self, stmt: ast.For) -> dict:
        it = stmt.iter
        if not (isinstance(it, ast.Call) and isinstance(it.func, ast.Name) and it.func.id == "range" and len(it.args) == 1 and not it.keywords):
            self.fail("only `for _ in range(n):` loops can become blocks", stmt)
        if stmt.orelse:
            self.fail("`for ... else` has no block", stmt)
        if not isinstance(stmt.target, ast.Name):
            self.fail("only `for _ in range(n):` loops can become blocks", stmt)
        counter = stmt.target.id
        if counter != "_" and any(isinstance(n, ast.Name) and n.id == counter for s in stmt.body for n in ast.walk(s)):
            self.fail(f"the loop counter `{counter}` can't be used inside the loop; use `for _ in range(n):` and a variable you set yourself", stmt)
        block = self.new("repeat", stmt)
        block["args"]["times"] = self.expr(it.args[0])
        block["body"] = self.body(stmt.body)
        return _drop_empty(block)

    # --- expressions --------------------------------------------------------

    def expr(self, node: ast.expr) -> dict | None:
        if isinstance(node, ast.Constant):
            value = node.value
            if value is Ellipsis:
                return None  # empty slot
            if isinstance(value, bool):
                self.fail("True/False have no block; use a comparison such as `1 == 1`", node)
            if isinstance(value, (int, float)):
                if isinstance(value, float) and not math.isfinite(value):
                    self.fail("numbers must be finite", node)
                return self.new("number", node, value=value)
            if isinstance(value, str):
                return self.new("text", node, value=value)
            self.fail(f"`{_source(node)}` has no block", node)
        if isinstance(node, ast.UnaryOp):
            if isinstance(node.op, (ast.USub, ast.UAdd)) and isinstance(node.operand, ast.Constant) and type(node.operand.value) in (int, float):
                value = node.operand.value
                return self.new("number", node, value=-value if isinstance(node.op, ast.USub) else value)
            if isinstance(node.op, ast.Not):
                block = self.new("not", node)
                block["args"]["value"] = self.expr(node.operand)
                return _drop_empty(block)
            self.fail(f"`{_source(node)}` can't become blocks; use `0 - x` to negate a value", node)
        if isinstance(node, ast.Name):
            if TAPE_RE.fullmatch(node.id):
                self.fail(f"{node.id} is a whole tape; read one value with `{node.id}.pop(0)`", node)
            return self.new("variable", node, var=node.id)
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute) and func.attr == "pop":
                tape = self.tape(func.value, "INPUT")
                if len(node.args) != 1 or not (isinstance(node.args[0], ast.Constant) and node.args[0].value == 0) or node.keywords:
                    self.fail("read the next value with `.pop(0)` (from the front of the tape)", node)
                return self.new("read", node, tape=tape)
            if isinstance(func, ast.Name) and func.id == "len":
                self.fail("check for input with `len(CT_INPUT_1) > 0`", node)
            self.fail(f"`{_source(node)}` can't be turned into blocks", node)
        if isinstance(node, ast.Compare):
            if len(node.ops) != 1:
                self.fail("chained comparisons like `a < b < c` have no block; use `and`", node)
            left, op, right = node.left, node.ops[0], node.comparators[0]
            if (isinstance(left, ast.Call) and isinstance(left.func, ast.Name) and left.func.id == "len"
                    and isinstance(op, ast.Gt) and isinstance(right, ast.Constant) and right.value == 0 and not isinstance(right.value, bool)):
                if len(left.args) != 1:
                    self.fail("use `len(CT_INPUT_1) > 0`", node)
                return self.new("has_input", node, tape=self.tape(left.args[0], "INPUT"))
            if type(op) not in COMPARE_AST:
                self.fail(f"`{_source(node)}` has no block (only == != < <= > >=)", node)
            block = self.new("compare", node, op=COMPARE_AST[type(op)])
            block["args"] = {"left": self.expr(left), "right": self.expr(right)}
            return _drop_empty(block)
        if isinstance(node, ast.BinOp):
            if isinstance(node.op, ast.Div):
                self.fail("use `//` (whole-number division) instead of `/`", node)
            if type(node.op) not in MATH_AST:
                self.fail(f"`{_source(node)}` has no block (only + - * // %)", node)
            block = self.new("math", node, op=MATH_AST[type(node.op)])
            block["args"] = {"left": self.expr(node.left), "right": self.expr(node.right)}
            return _drop_empty(block)
        if isinstance(node, ast.BoolOp):
            op = LOGIC_AST[type(node.op)]
            result = self.expr(node.values[0])
            for value in node.values[1:]:  # a and b and c -> (a and b) and c
                block = self.new("logic", node, op=op)
                block["args"] = {"left": result, "right": self.expr(value)}
                result = _drop_empty(block)
            return result
        self.fail(f"`{_source(node)}` can't be turned into blocks", node)


def _drop_empty(block: dict) -> dict:
    """Remove empty slots so they match blocks the UI hasn't filled yet."""
    block["args"] = {k: v for k, v in block["args"].items() if v is not None}
    return block


def _is_tape_declaration(stmt: ast.stmt) -> bool:
    return (
        isinstance(stmt, ast.Assign)
        and len(stmt.targets) == 1
        and isinstance(stmt.targets[0], ast.Name)
        and TAPE_RE.fullmatch(stmt.targets[0].id) is not None
    )


def from_python(
    source: str,
    *,
    n_inputs: int,
    n_outputs: int,
    allowed: dict | None = None,
    labels: dict | None = None,
) -> tuple[list, dict[str, int]]:
    """Parse `source` into a block program. Returns (program, lines).

    Raises PythonConversionError when the code uses Python that has no block,
    a block the level doesn't allow, or a parameter value the level forbids.
    Empty slots (`...`) are allowed: the program may still be unfinished.
    """
    if len(source) > MAX_SOURCE_CHARS:
        raise PythonConversionError(f"the code is too long (limit {MAX_SOURCE_CHARS:,} characters)")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(source, mode="exec")
    except SyntaxError as exc:
        raise PythonConversionError(f"invalid Python: {exc.msg}", exc.lineno) from None
    except (RecursionError, MemoryError, ValueError):
        raise PythonConversionError("the code is nested too deeply") from None

    statements = list(tree.body)
    while statements and _is_tape_declaration(statements[0]):  # the level's tape header
        statements.pop(0)

    converter = _Converter(n_inputs, n_outputs, allowed, labels)
    try:
        program = converter.body(statements)
    except RecursionError:
        raise PythonConversionError("the code is nested too deeply") from None
    if converter.count > B.MAX_PROGRAM_NODES:
        raise PythonConversionError(f"the program is too big (more than {B.MAX_PROGRAM_NODES} blocks)")
    return program, converter.lines
