"""Level JSON schema: loader + validator.

The format is documented in docs/level-schema.md. Example::

    {
      "schema_version": 1,
      "name": "Double it",
      "inputs": {"CT_INPUT_1": [1, 2, 3]},
      "expected_outputs": {"CT_OUTPUT_1": [2, 4, 6]},
      "blocks": [
        {"type": "while", "label": "repeat while"},
        {"type": "write", "label": "write", "params": {"tape": {"options": [1]}}}
      ],
      "solution": [ ...block program... ]
    }

Every problem is reported at once, each with a JSON path, e.g.::

    Level 'Double it' is invalid:
      - inputs.CT_INPUT_3: tapes must be numbered consecutively from 1 (missing CT_INPUT_2)
      - blocks[1].params.tape.options[0]: tape 2 does not exist: this level has 1 CT_OUTPUT tape(s) (1..1)
"""

from __future__ import annotations

import difflib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from apps.engine import blocks as B
from apps.engine.interpreter import Status, run
from apps.engine.program import Issue, check_param_value, is_scalar, validate_program

SCHEMA_VERSION = 1
TOP_LEVEL_KEYS = {"schema_version", "name", "description", "inputs", "expected_outputs", "blocks", "solution"}
REQUIRED_KEYS = ("name", "expected_outputs", "blocks")
BLOCK_KEYS = {"type", "label", "params"}
CONSTRAINT_KEYS = {"options", "default"}
MAX_LABEL_LENGTH = 60
MAX_NAME_LENGTH = 200


class LevelSchemaError(ValueError):
    """Raised when level data does not match the schema. `.issues` lists every problem."""

    def __init__(self, issues: list[Issue], name: str | None = None):
        self.issues = issues
        self.name = name
        title = f"Level {name!r} is invalid" if name else "Level is invalid"
        super().__init__(title + ":\n" + "\n".join(f"  - {issue}" for issue in issues))


@dataclass(frozen=True)
class AllowedBlock:
    type: str
    label: str
    params: dict = field(default_factory=dict)  # name -> {"options"?: [...], "default"?: value}

    @property
    def spec(self) -> B.BlockSpec:
        return B.BLOCKS[self.type]

    def to_dict(self) -> dict:
        data = {"type": self.type, "label": self.label}
        if self.params:
            data["params"] = self.params
        return data


@dataclass(frozen=True)
class LevelSpec:
    name: str
    inputs: list[list]  # index 0 = CT_INPUT_1
    expected_outputs: list[list]  # index 0 = CT_OUTPUT_1
    blocks: list[AllowedBlock]
    description: str = ""
    solution: list | None = None

    @property
    def allowed(self) -> dict[str, dict]:
        """Shape the engine expects: {type: {"params": {...}}}."""
        return {block.type: {"params": block.params} for block in self.blocks}

    def to_dict(self) -> dict:
        data = {
            "schema_version": SCHEMA_VERSION,
            "name": self.name,
            "description": self.description,
            "inputs": {f"CT_INPUT_{i + 1}": tape for i, tape in enumerate(self.inputs)},
            "expected_outputs": {f"CT_OUTPUT_{i + 1}": tape for i, tape in enumerate(self.expected_outputs)},
            "blocks": [block.to_dict() for block in self.blocks],
        }
        if self.solution is not None:
            data["solution"] = self.solution
        return data


# --- loaders ----------------------------------------------------------------


def load_level_file(path: str | Path, *, check_solution: bool = True) -> LevelSpec:
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise LevelSchemaError([Issue("", f"cannot read {path}: {exc.strerror or exc}")]) from exc
    return load_level_json(text, check_solution=check_solution, source=str(path))


def load_level_json(text: str | bytes, *, check_solution: bool = True, source: str = "level JSON") -> LevelSpec:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise LevelSchemaError([Issue("", f"{source} is not valid JSON: {exc.msg} (line {exc.lineno}, column {exc.colno})")]) from exc
    return validate_level(data, check_solution=check_solution)


def validate_level(data, *, check_solution: bool = True) -> LevelSpec:
    """Validate already-parsed level data and return a LevelSpec (or raise LevelSchemaError)."""
    issues: list[Issue] = []
    if not isinstance(data, dict):
        raise LevelSchemaError([Issue("", "a level must be a JSON object")])
    name = data.get("name") if isinstance(data.get("name"), str) else None

    for key in sorted(set(data) - TOP_LEVEL_KEYS):
        issues.append(Issue(key, f"unknown field{_did_you_mean(key, TOP_LEVEL_KEYS)}"))
    for key in REQUIRED_KEYS:
        if key not in data:
            issues.append(Issue(key, "this field is required"))

    version = data.get("schema_version", SCHEMA_VERSION)
    if version != SCHEMA_VERSION:
        issues.append(Issue("schema_version", f"unsupported version {version!r}; this loader reads version {SCHEMA_VERSION}"))

    if "name" in data:
        if not isinstance(data["name"], str) or not data["name"].strip():
            issues.append(Issue("name", "must be a non-empty string"))
        elif len(data["name"]) > MAX_NAME_LENGTH:
            issues.append(Issue("name", f"must be at most {MAX_NAME_LENGTH} characters"))
    description = data.get("description", "")
    if not isinstance(description, str):
        issues.append(Issue("description", "must be a string"))
        description = ""

    inputs = _validate_tapes(data.get("inputs", {}), "inputs", "CT_INPUT", issues, required=False)
    outputs = _validate_tapes(data.get("expected_outputs"), "expected_outputs", "CT_OUTPUT", issues, required="expected_outputs" in data)

    allowed_blocks: list[AllowedBlock] = []
    if "blocks" in data:
        allowed_blocks = _validate_blocks(data["blocks"], len(inputs), len(outputs), issues)

    solution = data.get("solution")
    if solution is not None and not issues:
        allowed = {block.type: {"params": block.params} for block in allowed_blocks}
        program_issues = validate_program(solution, n_inputs=len(inputs), n_outputs=len(outputs), allowed=allowed, root="solution")
        issues.extend(program_issues)
        if not program_issues and check_solution:
            _check_solution(solution, inputs, outputs, allowed, issues)

    if issues:
        raise LevelSchemaError(issues, name)
    return LevelSpec(
        name=data["name"].strip(),
        description=description,
        inputs=inputs,
        expected_outputs=outputs,
        blocks=allowed_blocks,
        solution=solution,
    )


# --- helpers ----------------------------------------------------------------


def _did_you_mean(word: str, options) -> str:
    match = difflib.get_close_matches(word, sorted(options), n=1)
    return f"; did you mean '{match[0]}'?" if match else ""


def _validate_tapes(value, path: str, prefix: str, issues: list[Issue], *, required: bool) -> list[list]:
    if value is None:
        return []
    if not isinstance(value, dict):
        issues.append(Issue(path, f"must be an object like {{\"{prefix}_1\": [1, 2, 3]}}"))
        return []
    if required and not value:
        issues.append(Issue(path, f"needs at least one tape ({prefix}_1)"))
    if len(value) > B.MAX_TAPES:
        issues.append(Issue(path, f"at most {B.MAX_TAPES} tapes are supported"))

    pattern = re.compile(rf"{prefix}_([1-9][0-9]*)")
    tapes: dict[int, list] = {}
    for key, tape in value.items():
        match = pattern.fullmatch(key)
        if not match:
            issues.append(Issue(f"{path}.{key}", f"tape names must look like {prefix}_1, {prefix}_2, ..."))
            continue
        tape_path = f"{path}.{key}"
        if not isinstance(tape, list):
            issues.append(Issue(tape_path, f"must be an array of values, got {type(tape).__name__}"))
            continue
        if len(tape) > B.MAX_TAPE_LENGTH:
            issues.append(Issue(tape_path, f"has {len(tape)} values; the limit is {B.MAX_TAPE_LENGTH}"))
        for i, item in enumerate(tape):
            if not is_scalar(item):
                issues.append(Issue(f"{tape_path}[{i}]", f"tape values must be numbers, text or true/false; got {json.dumps(item)}"))
            elif isinstance(item, str) and len(item) > B.MAX_TEXT_LENGTH:
                issues.append(Issue(f"{tape_path}[{i}]", f"text is limited to {B.MAX_TEXT_LENGTH} characters"))
        tapes[int(match.group(1))] = tape

    if tapes:
        missing = [n for n in range(1, max(tapes) + 1) if n not in tapes]
        if missing:
            names = ", ".join(f"{prefix}_{n}" for n in missing)
            issues.append(Issue(f"{path}.{prefix}_{max(tapes)}", f"tapes must be numbered consecutively from 1 (missing {names})"))
            return []
    return [tapes[n] for n in sorted(tapes)]


def _validate_blocks(value, n_inputs: int, n_outputs: int, issues: list[Issue]) -> list[AllowedBlock]:
    if not isinstance(value, list) or not value:
        issues.append(Issue("blocks", "must be a non-empty array of allowed blocks"))
        return []

    result: list[AllowedBlock] = []
    seen: dict[str, int] = {}
    for i, entry in enumerate(value):
        path = f"blocks[{i}]"
        if not isinstance(entry, dict):
            issues.append(Issue(path, 'must be an object like {"type": "write", "label": "write"}'))
            continue
        for key in sorted(set(entry) - BLOCK_KEYS):
            issues.append(Issue(f"{path}.{key}", f"unknown field{_did_you_mean(key, BLOCK_KEYS)}"))

        btype = entry.get("type")
        if "type" not in entry:
            issues.append(Issue(f"{path}.type", "this field is required"))
            continue
        spec = B.BLOCKS.get(btype) if isinstance(btype, str) else None
        if spec is None:
            hint = _did_you_mean(btype, B.BLOCKS) if isinstance(btype, str) else ""
            issues.append(Issue(f"{path}.type", f"unknown block type {btype!r}{hint}; known types: {', '.join(B.BLOCKS)}"))
            continue
        if btype in seen:
            issues.append(Issue(f"{path}.type", f"block '{btype}' is already listed at blocks[{seen[btype]}]"))
            continue
        seen[btype] = i

        label = entry.get("label", spec.label)
        if not isinstance(label, str) or not label.strip():
            issues.append(Issue(f"{path}.label", "must be a non-empty string"))
            label = spec.label
        elif len(label) > MAX_LABEL_LENGTH:
            issues.append(Issue(f"{path}.label", f"must be at most {MAX_LABEL_LENGTH} characters"))

        params = entry.get("params", {})
        if not isinstance(params, dict):
            issues.append(Issue(f"{path}.params", "must be an object mapping parameter names to constraints"))
            params = {}
        for pname, constraint in params.items():
            _validate_constraint(spec, pname, constraint, f"{path}.params.{pname}", n_inputs, n_outputs, issues)

        result.append(AllowedBlock(btype, label.strip() if isinstance(label, str) else spec.label, params))

    types = {block.type for block in result}
    if result and not any(B.BLOCKS[t].category == B.STATEMENT for t in types):
        issues.append(Issue("blocks", "at least one statement block (e.g. 'write') is needed to build a program"))
    if n_outputs and result and "write" not in types:
        issues.append(Issue("blocks", "the level has output tapes, so the 'write' block must be allowed"))
    needs_values = [t for t in types if B.BLOCKS[t].args]
    if needs_values and not any(B.BLOCKS[t].category == B.EXPRESSION for t in types):
        issues.append(Issue("blocks", f"{', '.join(sorted(needs_values))} need value blocks (e.g. 'read', 'number'), but none are allowed"))
    return result


def _validate_constraint(spec: B.BlockSpec, pname: str, constraint, path: str, n_in: int, n_out: int, issues: list[Issue]) -> None:
    param = spec.param(pname)
    if param is None:
        valid = ", ".join(spec.param_names) or "none"
        issues.append(Issue(path, f"block '{spec.type}' has no parameter '{pname}' (valid parameters: {valid})"))
        return
    if not isinstance(constraint, dict):
        issues.append(Issue(path, 'must be an object like {"options": [...], "default": ...}'))
        return
    for key in sorted(set(constraint) - CONSTRAINT_KEYS):
        issues.append(Issue(f"{path}.{key}", f"unknown field{_did_you_mean(key, CONSTRAINT_KEYS)}"))

    options = constraint.get("options")
    if options is not None:
        if not isinstance(options, list) or not options:
            issues.append(Issue(f"{path}.options", "must be a non-empty array"))
            options = None
        else:
            for j, option in enumerate(options):
                error = check_param_value(param, option, n_in, n_out)
                if error:
                    issues.append(Issue(f"{path}.options[{j}]", error))
            if len({json.dumps(o) for o in options}) != len(options):
                issues.append(Issue(f"{path}.options", "contains duplicates"))
    if "default" in constraint:
        default = constraint["default"]
        error = check_param_value(param, default, n_in, n_out)
        if error:
            issues.append(Issue(f"{path}.default", error))
        elif options is not None and default not in options:
            issues.append(Issue(f"{path}.default", f"{default!r} is not one of the options {options}"))


def _check_solution(solution: list, inputs: list[list], outputs: list[list], allowed: dict, issues: list[Issue]) -> None:
    result = run(solution, inputs, outputs, allowed=allowed)
    if result["status"] == Status.PASSED:
        return
    if result["error"]:
        issues.append(Issue("solution", f"the solution fails with {result['error']['type']}: {result['error']['message']}"))
        return
    for tape in result["tapes"]["outputs"]:
        if not tape["matches"]:
            issues.append(Issue("solution", f"the solution writes {tape['actual']} to {tape['name']}, but expected_outputs says {tape['expected']}"))
