"""A small JSON-schema subset for Level.mode_config (no dependency, every problem reported at once).

Supported keywords:

- ``type``: "object", "string", "integer", "number", "boolean", "array", or "program" (a block
  program: a list, checked structurally by the mode against the level's allowed blocks)
- objects: ``properties``, ``required``, ``additionalProperties`` (only ``False`` is meaningful)
- strings: ``minLength``, ``maxLength``, ``enum``
- numbers: ``minimum``, ``maximum``
- arrays: ``items``, ``maxItems``

Example::

    {"type": "object", "additionalProperties": False, "required": ["answer"],
     "properties": {"answer": {"type": "string", "minLength": 1, "maxLength": 200}}}
"""

from __future__ import annotations

from apps.engine.program import Issue

_TYPES = {
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
    "array": (list,),
    "program": (list,),
    "object": (dict,),
}


def _join(path: str, key: str) -> str:
    return f"{path}.{key}" if path else key


def validate_config(schema: dict, value, path: str = "") -> list[Issue]:
    """Every way `value` breaks `schema`, as Issues with JSON paths (empty list = valid)."""
    issues: list[Issue] = []
    expected = schema.get("type")
    if expected:
        kinds = _TYPES[expected]
        # bool is an int in Python; only "boolean" accepts it.
        if not isinstance(value, kinds) or (isinstance(value, bool) and expected != "boolean"):
            return [Issue(path, f"must be of type {expected}")]

    if expected == "object":
        properties = schema.get("properties", {})
        for key in schema.get("required", ()):
            if key not in value:
                issues.append(Issue(_join(path, key), "is required"))
        for key, item in value.items():
            if key in properties:
                issues.extend(validate_config(properties[key], item, _join(path, key)))
            elif schema.get("additionalProperties", True) is False:
                issues.append(Issue(_join(path, key), "is not a known setting for this mode"))
    elif expected == "string":
        if "minLength" in schema and len(value.strip()) < schema["minLength"]:
            issues.append(Issue(path, "must not be empty" if schema["minLength"] == 1 else f"needs at least {schema['minLength']} characters"))
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            issues.append(Issue(path, f"must be at most {schema['maxLength']} characters"))
        if "enum" in schema and value not in schema["enum"]:
            issues.append(Issue(path, f"must be one of {', '.join(map(repr, schema['enum']))}"))
    elif expected in ("integer", "number"):
        if "minimum" in schema and value < schema["minimum"]:
            issues.append(Issue(path, f"must be at least {schema['minimum']}"))
        if "maximum" in schema and value > schema["maximum"]:
            issues.append(Issue(path, f"must be at most {schema['maximum']}"))
    elif expected == "array":
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            issues.append(Issue(path, f"must have at most {schema['maxItems']} items"))
        if "items" in schema:
            for i, item in enumerate(value):
                issues.extend(validate_config(schema["items"], item, f"{path}[{i}]"))
    return issues
