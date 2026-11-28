"""Structural validation of a student's block program.

A program is a JSON list of statement nodes. Each node looks like::

    {
        "id": "b7",                      # optional, echoed back in traces/errors
        "type": "write",                 # a key of apps.engine.blocks.BLOCKS
        "params": {"tape": 1},           # literal values (tape index, var name, op...)
        "args": {"value": {...node...}}, # expression slots
        "body": [...], "else": [...]     # nested statement lists (control blocks)
    }

Pure Python: no Django imports.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from . import blocks as B

IDENTIFIER_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
NODE_KEYS = {"id", "type", "params", "args", "body", "else"}


@dataclass(frozen=True)
class Issue:
    path: str
    message: str
    block: str | None = None

    def __str__(self) -> str:
        return f"{self.path}: {self.message}" if self.path else self.message


def is_scalar(value) -> bool:
    """Values allowed on tapes: numbers, text and booleans (no null/lists/objects)."""
    if isinstance(value, bool) or isinstance(value, str):
        return True
    if isinstance(value, int):
        return True
    return isinstance(value, float) and math.isfinite(value)


def check_param_value(param: B.ParamSpec, value, n_inputs: int, n_outputs: int) -> str | None:
    """Return an error message if `value` is not valid for `param`, else None."""
    kind = param.kind
    if kind in (B.TAPE_IN, B.TAPE_OUT):
        count, prefix = (n_inputs, "CT_INPUT") if kind == B.TAPE_IN else (n_outputs, "CT_OUTPUT")
        if isinstance(value, bool) or not isinstance(value, int):
            return f"must be a tape number (1..{count}), got {value!r}"
        if not 1 <= value <= count:
            if count == 0:
                return f"tape {value} does not exist: this level has no {prefix} tapes"
            return f"tape {value} does not exist: this level has {count} {prefix} tape(s) (1..{count})"
        return None
    if kind == B.VAR:
        if not isinstance(value, str) or not IDENTIFIER_RE.fullmatch(value):
            return f"must be a variable name (letters, digits, _; not starting with a digit), got {value!r}"
        if len(value) > B.MAX_VAR_LENGTH:
            return f"variable names are limited to {B.MAX_VAR_LENGTH} characters"
        return None
    if kind == B.NUMBER:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            return f"must be a number, got {value!r}"
        return None
    if kind == B.TEXT:
        if not isinstance(value, str):
            return f"must be text, got {value!r}"
        if len(value) > B.MAX_TEXT_LENGTH:
            return f"text is limited to {B.MAX_TEXT_LENGTH} characters"
        return None
    if kind == B.OP:
        if value not in param.ops:
            return f"must be one of {', '.join(param.ops)}; got {value!r}"
        return None
    return f"unknown parameter kind {kind!r}"  # pragma: no cover - catalog bug


def validate_program(
    program,
    *,
    n_inputs: int,
    n_outputs: int,
    allowed: dict[str, dict] | None = None,
    root: str = "program",
) -> list[Issue]:
    """Return every structural problem in `program` (empty list = valid).

    `allowed` maps block type -> {"params": {name: {"options": [...], "default": ...}}}.
    None means every catalog block is allowed with no param restrictions.
    """
    issues: list[Issue] = []
    counter = {"nodes": 0}

    if not isinstance(program, list):
        return [Issue(root, "a program must be a list of blocks")]

    def walk_list(nodes, path: str, depth: int) -> None:
        if not isinstance(nodes, list):
            issues.append(Issue(path, "must be a list of blocks"))
            return
        for i, node in enumerate(nodes):
            walk(node, f"{path}[{i}]", B.STATEMENT, depth)

    def walk(node, path: str, expected_category: str, depth: int) -> None:
        counter["nodes"] += 1
        if counter["nodes"] == B.MAX_PROGRAM_NODES + 1:
            issues.append(Issue(root, f"program is too big (more than {B.MAX_PROGRAM_NODES} blocks)"))
        if counter["nodes"] > B.MAX_PROGRAM_NODES:
            return
        if depth > B.MAX_PROGRAM_DEPTH:
            issues.append(Issue(path, f"blocks are nested too deeply (max {B.MAX_PROGRAM_DEPTH})"))
            return
        if not isinstance(node, dict):
            issues.append(Issue(path, "must be a block object"))
            return

        block_id = node.get("id") if isinstance(node.get("id"), str) else None
        unknown = set(node) - NODE_KEYS
        if unknown:
            issues.append(Issue(path, f"unknown field(s): {', '.join(sorted(unknown))}", block_id))

        btype = node.get("type")
        spec = B.BLOCKS.get(btype) if isinstance(btype, str) else None
        if spec is None:
            issues.append(Issue(path, f"unknown block type {btype!r}", block_id))
            return
        if allowed is not None and btype not in allowed:
            issues.append(Issue(path, f"block '{btype}' is not available in this level", block_id))
            return
        if spec.category != expected_category:
            if expected_category == B.STATEMENT:
                message = f"block '{btype}' is a value block; put it inside another block's slot"
            else:
                message = f"block '{btype}' is a statement block and cannot go in a value slot"
            issues.append(Issue(path, message, block_id))
            return

        # params
        params = node.get("params", {})
        if not isinstance(params, dict):
            issues.append(Issue(f"{path}.params", "must be an object", block_id))
            params = {}
        for extra in sorted(set(params) - set(spec.param_names)):
            issues.append(Issue(f"{path}.params.{extra}", f"block '{btype}' has no parameter '{extra}'", block_id))
        constraints = (allowed or {}).get(btype, {}).get("params", {})
        for pspec in spec.params:
            ppath = f"{path}.params.{pspec.name}"
            if pspec.name not in params:
                issues.append(Issue(ppath, f"block '{btype}' needs a value for '{pspec.name}'", block_id))
                continue
            value = params[pspec.name]
            error = check_param_value(pspec, value, n_inputs, n_outputs)
            if error:
                issues.append(Issue(ppath, error, block_id))
                continue
            options = constraints.get(pspec.name, {}).get("options")
            if options is not None and value not in options:
                issues.append(Issue(ppath, f"{value!r} is not allowed here; this level allows {options}", block_id))

        # expression slots
        args = node.get("args", {})
        if not isinstance(args, dict):
            issues.append(Issue(f"{path}.args", "must be an object", block_id))
            args = {}
        for extra in sorted(set(args) - set(spec.args)):
            issues.append(Issue(f"{path}.args.{extra}", f"block '{btype}' has no slot '{extra}'", block_id))
        for slot in spec.args:
            child = args.get(slot)
            if child is None:
                issues.append(Issue(f"{path}.args.{slot}", f"the '{slot}' slot of block '{btype}' is empty", block_id))
            else:
                walk(child, f"{path}.args.{slot}", B.EXPRESSION, depth + 1)

        # nested bodies
        for body in ("body", "else"):
            if body in node and body not in spec.bodies:
                issues.append(Issue(f"{path}.{body}", f"block '{btype}' has no '{body}' section", block_id))
        for body in spec.bodies:
            if body not in node:
                if body not in spec.optional_bodies:
                    issues.append(Issue(f"{path}.{body}", f"block '{btype}' needs a '{body}' list (it may be empty)", block_id))
                continue
            walk_list(node[body], f"{path}.{body}", depth + 1)

    walk_list(program, root, 0)
    return issues


# --- workspace layout ---------------------------------------------------------
#
# The playing area is a free canvas. Only the stack hanging under the "start"
# anchor is the program (what the engine runs); every other stack is "loose":
# kept where the student left it, shown faded, and never run. The layout is
# saved with each attempt but is not part of the program::
#
#     {
#         "start": {"x": 24, "y": 24},                        # canvas position of the start anchor
#         "loose": [{"x": 300, "y": 80, "blocks": [...]}],    # unconnected stacks (or one value block)
#     }

MAX_LOOSE_STACKS = 200
MAX_COORDINATE = 100_000
LAYOUT_KEYS = {"start", "loose"}
LOOSE_KEYS = {"x", "y", "blocks"}


def _check_point(obj, path: str, issues: list[Issue]) -> None:
    for axis in ("x", "y"):
        value = obj.get(axis)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            issues.append(Issue(f"{path}.{axis}", "must be a number"))
        elif not 0 <= value <= MAX_COORDINATE:
            issues.append(Issue(f"{path}.{axis}", f"must be between 0 and {MAX_COORDINATE}"))


def validate_layout(layout) -> list[Issue]:
    """Return the shape problems of a workspace layout (empty list = valid).

    Loose blocks never run, so they may be unfinished (empty slots, any mix of
    blocks); this only checks that they are well-formed block trees of a bounded size.
    """
    if not isinstance(layout, dict):
        return [Issue("layout", "must be an object")]
    issues: list[Issue] = []
    for extra in sorted(set(layout) - LAYOUT_KEYS):
        issues.append(Issue(f"layout.{extra}", "unknown field"))
    if "start" in layout:
        if isinstance(layout["start"], dict):
            _check_point(layout["start"], "layout.start", issues)
        else:
            issues.append(Issue("layout.start", "must be an object with x and y"))

    loose = layout.get("loose", [])
    if not isinstance(loose, list):
        return issues + [Issue("layout.loose", "must be a list")]
    if len(loose) > MAX_LOOSE_STACKS:
        return issues + [Issue("layout.loose", f"too many loose stacks (max {MAX_LOOSE_STACKS})")]

    counter = {"nodes": 0}

    def walk(node, path: str, depth: int) -> None:
        counter["nodes"] += 1
        if counter["nodes"] > B.MAX_PROGRAM_NODES:
            if counter["nodes"] == B.MAX_PROGRAM_NODES + 1:
                issues.append(Issue("layout.loose", f"too many loose blocks (max {B.MAX_PROGRAM_NODES})"))
            return
        if depth > B.MAX_PROGRAM_DEPTH:
            issues.append(Issue(path, f"blocks are nested too deeply (max {B.MAX_PROGRAM_DEPTH})"))
            return
        if not isinstance(node, dict) or node.get("type") not in B.BLOCKS or set(node) - NODE_KEYS:
            issues.append(Issue(path, "must be a block object"))
            return
        if not isinstance(node.get("params", {}), dict):
            issues.append(Issue(f"{path}.params", "must be an object"))
        args = node.get("args", {})
        if not isinstance(args, dict):
            issues.append(Issue(f"{path}.args", "must be an object"))
        else:
            for slot, child in args.items():
                if child is not None:
                    walk(child, f"{path}.args.{slot}", depth + 1)
        for body in ("body", "else"):
            if body in node:
                if not isinstance(node[body], list):
                    issues.append(Issue(f"{path}.{body}", "must be a list of blocks"))
                    continue
                for i, child in enumerate(node[body]):
                    walk(child, f"{path}.{body}[{i}]", depth + 1)

    for i, stack in enumerate(loose):
        path = f"layout.loose[{i}]"
        if not isinstance(stack, dict) or set(stack) - LOOSE_KEYS:
            issues.append(Issue(path, "must be an object with x, y and blocks"))
            continue
        _check_point(stack, path, issues)
        blocks = stack.get("blocks")
        if not isinstance(blocks, list) or not blocks:
            issues.append(Issue(f"{path}.blocks", "must be a non-empty list of blocks"))
            continue
        for j, node in enumerate(blocks):
            walk(node, f"{path}.blocks[{j}]", 0)
    return issues
