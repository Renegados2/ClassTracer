"""JSON schemas for every AI reply, plus a small validator (pure Python, no dependencies).

The same schemas go to the provider as strict structured output, and every reply is checked
again here: a provider can still return something else, and a mocked one certainly can.
Supported keywords: type (str or list), properties, required, additionalProperties: false,
items, anyOf, enum. That is the subset OpenAI's strict mode accepts and the subset we use.
"""

from __future__ import annotations

from contracts.diagnosis import Concept


def _object(**properties) -> dict:
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


_STRING = {"type": "string"}

SCHEMAS: dict[str, dict] = {
    "hint": _object(text=_STRING),
    "teacher_summary": _object(
        summary=_STRING,
        stuck_concept={"type": ["string", "null"], "enum": [c.value for c in Concept] + [None]},
        suggestion=_STRING,
    ),
    "propose_level": _object(
        statement=_STRING,
        solution_py=_STRING,
        inputs={"type": "array", "items": {"type": "array", "items": {"anyOf": [{"type": "integer"}, {"type": "string"}]}}},
    ),
    "review": _object(text=_STRING),
}

_TYPES = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}


def validate(value: object, schema: dict, path: str = "$") -> list[str]:
    """Return a list of problems ("" paths, short messages). Empty means valid."""
    if "anyOf" in schema:
        if not any(not validate(value, option, path) for option in schema["anyOf"]):
            return [f"{path}: matches none of the allowed shapes"]
        return []

    types = schema.get("type")
    if types is not None:
        names = [types] if isinstance(types, str) else list(types)
        if not any(_TYPES[name](value) for name in names):
            return [f"{path}: expected {'/'.join(names)}"]

    if "enum" in schema and value not in schema["enum"]:
        return [f"{path}: not one of the allowed values"]

    problems: list[str] = []
    if isinstance(value, dict) and "properties" in schema:
        properties = schema["properties"]
        for key in schema.get("required", []):
            if key not in value:
                problems.append(f"{path}.{key}: missing")
        if schema.get("additionalProperties") is False:
            problems += [f"{path}.{key}: not allowed" for key in value if key not in properties]
        for key, sub in properties.items():
            if key in value:
                problems += validate(value[key], sub, f"{path}.{key}")
    if isinstance(value, list) and "items" in schema:
        for i, item in enumerate(value):
            problems += validate(item, schema["items"], f"{path}[{i}]")
    return problems
