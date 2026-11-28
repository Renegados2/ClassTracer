"""Catalog of block types the engine understands.

This module is the single source of truth for block types. The level schema
(`apps.levels.schema`), the program validator (`apps.engine.program`), the
interpreter and the frontend palette all derive from it.

Pure Python: no Django imports (it is loaded inside the sandbox process).
"""

from __future__ import annotations

from dataclasses import dataclass, field

STATEMENT = "statement"
EXPRESSION = "expression"

# Param kinds: how a literal param value is validated / rendered.
TAPE_IN = "tape_in"  # 1-based index of an input tape
TAPE_OUT = "tape_out"  # 1-based index of an output tape
VAR = "var"  # variable name (identifier)
NUMBER = "number"  # finite int/float
TEXT = "text"  # short string
OP = "op"  # one of BlockSpec.ops

PARAM_KINDS = (TAPE_IN, TAPE_OUT, VAR, NUMBER, TEXT, OP)


@dataclass(frozen=True)
class ParamSpec:
    name: str
    kind: str
    ops: tuple[str, ...] = ()  # only for kind == OP


@dataclass(frozen=True)
class BlockSpec:
    type: str
    category: str  # STATEMENT or EXPRESSION
    label: str  # default palette label
    params: tuple[ParamSpec, ...] = ()
    args: tuple[str, ...] = ()  # expression slots
    bodies: tuple[str, ...] = ()  # nested statement lists
    optional_bodies: tuple[str, ...] = field(default=())  # bodies that may be omitted

    @property
    def param_names(self) -> tuple[str, ...]:
        return tuple(p.name for p in self.params)

    def param(self, name: str) -> ParamSpec | None:
        return next((p for p in self.params if p.name == name), None)


MATH_OPS = ("+", "-", "*", "//", "%")
COMPARE_OPS = ("==", "!=", "<", "<=", ">", ">=")
LOGIC_OPS = ("and", "or")

_SPECS = [
    # --- statements ---
    BlockSpec("set", STATEMENT, "set variable", (ParamSpec("var", VAR),), ("value",)),
    BlockSpec("write", STATEMENT, "write to output", (ParamSpec("tape", TAPE_OUT),), ("value",)),
    BlockSpec("if", STATEMENT, "if", (), ("condition",), ("body", "else"), ("else",)),
    BlockSpec("while", STATEMENT, "repeat while", (), ("condition",), ("body",)),
    BlockSpec("repeat", STATEMENT, "repeat times", (), ("times",), ("body",)),
    # --- expressions ---
    BlockSpec("number", EXPRESSION, "number", (ParamSpec("value", NUMBER),)),
    BlockSpec("text", EXPRESSION, "text", (ParamSpec("value", TEXT),)),
    BlockSpec("variable", EXPRESSION, "variable", (ParamSpec("var", VAR),)),
    BlockSpec("math", EXPRESSION, "math", (ParamSpec("op", OP, MATH_OPS),), ("left", "right")),
    BlockSpec("compare", EXPRESSION, "compare", (ParamSpec("op", OP, COMPARE_OPS),), ("left", "right")),
    BlockSpec("logic", EXPRESSION, "logic", (ParamSpec("op", OP, LOGIC_OPS),), ("left", "right")),
    BlockSpec("not", EXPRESSION, "not", (), ("value",)),
    BlockSpec("read", EXPRESSION, "read input", (ParamSpec("tape", TAPE_IN),)),
    BlockSpec("has_input", EXPRESSION, "input has values", (ParamSpec("tape", TAPE_IN),)),
]

BLOCKS: dict[str, BlockSpec] = {spec.type: spec for spec in _SPECS}

# Size limits shared by the schema validator and the engine.
MAX_TAPE_LENGTH = 1000
MAX_TAPES = 8
MAX_TEXT_LENGTH = 200
MAX_VAR_LENGTH = 30
MAX_PROGRAM_NODES = 500
MAX_PROGRAM_DEPTH = 40


def catalog_as_dict() -> dict:
    """JSON-friendly catalog, embedded in the game screen for the frontend."""
    return {
        spec.type: {
            "category": spec.category,
            "label": spec.label,
            "params": [{"name": p.name, "kind": p.kind, "ops": list(p.ops)} for p in spec.params],
            "args": list(spec.args),
            "bodies": list(spec.bodies),
            "optional_bodies": list(spec.optional_bodies),
        }
        for spec in _SPECS
    }
