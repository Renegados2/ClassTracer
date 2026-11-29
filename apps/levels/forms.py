"""Teacher-facing level editor form.

Tapes are typed one per line; allowed blocks are a checkbox table; the solution
is written in Python and converted to blocks. Saving is refused unless the
solution produces the expected outputs (via apps.levels.schema).
"""

from __future__ import annotations

import ast
import re

from django import forms
from django.core.exceptions import ValidationError

from apps.engine import blocks as B
from apps.engine.pycode import PythonConversionError, _literal, from_python, program_to_python

from .modes import DEFAULT, editor_modes, get_mode, is_registered
from .schema import LevelSchemaError, LevelSpec, validate_level

TAPE_PREFIX_RE = re.compile(r"^\s*CT_(?:INPUT|OUTPUT)_\d+\s*[:=]\s*")
DEFAULT_BLOCKS = {"while", "if", "set", "variable", "has_input", "read", "write", "math", "compare", "number"}


def parse_tapes(text: str, prefix: str) -> dict[str, list]:
    """'1, 2, 3' / '[1, "a", True]' / 'CT_INPUT_1 = [1, 2]' per line -> {"CT_INPUT_1": [...]}."""
    tapes: dict[str, list] = {}
    errors = []
    lines = [line for line in text.splitlines() if line.strip() and not line.strip().startswith("#")]
    for number, line in enumerate(lines, start=1):
        body = TAPE_PREFIX_RE.sub("", line).strip()
        try:
            tapes[f"{prefix}_{number}"] = _parse_values(body)
        except ValueError as exc:
            errors.append(f"{prefix}_{number}: {exc}")
    if errors:
        raise ValidationError(errors)
    return tapes


def _parse_values(body: str) -> list:
    if body.startswith("["):
        try:
            values = ast.literal_eval(body)
        except (ValueError, SyntaxError):
            raise ValueError("couldn't read this list; write values separated by commas, e.g. 1, 2, \"a\"") from None
        if not isinstance(values, list):
            raise ValueError("expected a list of values")
        return values
    if not body:
        return []
    values = []
    for token in (t.strip() for t in body.split(",")):
        if not token:
            raise ValueError("empty value between commas")
        try:
            value = ast.literal_eval(token)
        except (ValueError, SyntaxError):
            value = token  # bare word -> text
        values.append(value)
    return values


def format_tapes(tapes: dict) -> str:
    return "\n".join(", ".join(_literal(v) for v in values) or "[]" for values in tapes.values())


class LevelForm(forms.Form):
    name = forms.CharField(max_length=200)
    description = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 2}))
    inputs = forms.CharField(
        required=False,
        label="Input tapes",
        help_text="One tape per line: line 1 is CT_INPUT_1. Example: 1, 2, 3   or   \"a\", \"b\". Use [] for an empty tape.",
        widget=forms.Textarea(attrs={"rows": 3, "class": "mono", "spellcheck": "false"}),
    )
    outputs = forms.CharField(
        label="Expected output tapes",
        help_text="One tape per line: line 1 is CT_OUTPUT_1.",
        widget=forms.Textarea(attrs={"rows": 3, "class": "mono", "spellcheck": "false"}),
    )
    solution_code = forms.CharField(
        label="Solution (Python)",
        help_text="It must use only the allowed blocks and produce the expected outputs. Read with CT_INPUT_1.pop(0), write with CT_OUTPUT_1.append(x).",
        widget=forms.Textarea(attrs={"rows": 10, "class": "mono code-input", "spellcheck": "false"}),
    )

    mode = forms.ChoiceField(
        required=False,  # blank = default, so older clients that don't send it keep working
        label="Mode",
        help_text="What students do on this level. Each mode has its own settings below.",
    )

    def __init__(self, *args, level=None, **kwargs):
        self.level = level
        super().__init__(*args, **kwargs)
        self.mode_name = DEFAULT
        self.mode_config: dict = {}
        current = level.mode if level is not None else DEFAULT
        self.modes = editor_modes(current)
        self.fields["mode"].choices = [(m.name, m.label) for m in self.modes]
        self.fields["mode"].initial = current if is_registered(current) else DEFAULT
        # One config form per mode, each with its own prefix; the editor shows the selected one.
        self.mode_forms = {}
        for mode in self.modes:
            initial = {}
            if level is not None and level.mode == mode.name:
                try:
                    initial = mode.form_initial(level.mode_config, level.spec())
                except (LevelSchemaError, KeyError, TypeError, ValueError):
                    initial = {}
            self.mode_forms[mode.name] = mode.config_form(
                self.data if self.is_bound else None, prefix=f"mode-{mode.name}", initial=initial
            )
        self.block_rows = []
        for spec in B.BLOCKS.values():
            prefix = f"b_{spec.type}"
            row = {"spec": spec, "enabled": prefix, "label": f"{prefix}_label", "options": []}
            self.fields[prefix] = forms.BooleanField(required=False, initial=spec.type in DEFAULT_BLOCKS, label=spec.type)
            self.fields[row["label"]] = forms.CharField(required=False, max_length=60, initial=spec.label, label="Label")
            for param in spec.params:
                name = f"{prefix}_{param.name}"
                if param.kind == B.OP:
                    self.fields[name] = forms.MultipleChoiceField(
                        required=False,
                        choices=[(op, op) for op in param.ops],
                        widget=forms.CheckboxSelectMultiple,
                        label="Operators",
                        help_text="none ticked = all",
                    )
                elif param.kind == B.VAR:
                    self.fields[name] = forms.CharField(required=False, label="Variable names", help_text="comma-separated; blank = any")
                elif param.kind in (B.TAPE_IN, B.TAPE_OUT):
                    self.fields[name] = forms.CharField(required=False, label="Tapes", help_text="e.g. 1, 2; blank = all")
                else:
                    continue
                row["options"].append(name)
            self.block_rows.append(row)
        if level is not None and not self.is_bound:
            self._load(level)

    def _load(self, level) -> None:
        self.initial.update({
            "name": level.name,
            "description": level.description,
            "inputs": format_tapes(level.inputs),
            "outputs": format_tapes(level.expected_outputs),
            "solution_code": program_to_python(level.solution or []),
        })
        allowed = {b["type"]: b for b in level.available_blocks}
        for spec in B.BLOCKS.values():
            prefix = f"b_{spec.type}"
            entry = allowed.get(spec.type)
            self.initial[prefix] = entry is not None
            if entry is None:
                continue
            self.initial[f"{prefix}_label"] = entry.get("label", spec.label)
            for pname, constraint in entry.get("params", {}).items():
                options = constraint.get("options") or []
                key = f"{prefix}_{pname}"
                param = spec.param(pname)
                if param and param.kind == B.OP:
                    self.initial[key] = options
                elif param:
                    self.initial[key] = ", ".join(str(o) for o in options)

    # --- building the level --------------------------------------------------

    def mode_sections(self):
        """[(mode, its config form, selected?)] for the template."""
        selected = self["mode"].value() or DEFAULT
        return [(mode, self.mode_forms[mode.name], mode.name == selected) for mode in self.modes]

    def _clean_mode(self, spec: LevelSpec) -> None:
        name = self.cleaned_data.get("mode") or DEFAULT
        mode = get_mode(name)
        form = self.mode_forms[name]
        if not form.is_valid():
            self.add_error("mode", "Check this mode's settings.")
            return
        try:
            config = mode.config_from_form(form.cleaned_data, spec)
        except ValidationError as exc:
            for field, errors in exc.message_dict.items():
                form.add_error(field if field in form.fields else None, errors)
            self.add_error("mode", "Check this mode's settings.")
            return
        issues = mode.validate(config, spec)
        if issues:
            for issue in issues:
                form.add_error(None, str(issue))
            self.add_error("mode", "Check this mode's settings.")
            return
        self.mode_name, self.mode_config = name, config

    def bound_rows(self):
        return [
            {
                "spec": row["spec"],
                "enabled": self[row["enabled"]],
                "label": self[row["label"]],
                "options": [self[name] for name in row["options"]],
            }
            for row in self.block_rows
        ]

    def _blocks(self) -> list[dict]:
        result = []
        for row in self.block_rows:
            spec = row["spec"]
            if not self.cleaned_data.get(row["enabled"]):
                continue
            entry = {"type": spec.type, "label": (self.cleaned_data.get(row["label"]) or spec.label).strip()}
            params = {}
            for name in row["options"]:
                pname = name[len(f"b_{spec.type}_"):]
                param = spec.param(pname)
                value = self.cleaned_data.get(name)
                if param.kind == B.OP:
                    options = [op for op in param.ops if op in (value or [])]
                elif param.kind == B.VAR:
                    options = [v.strip() for v in (value or "").split(",") if v.strip()]
                else:
                    options = []
                    for token in (value or "").split(","):
                        token = token.strip()
                        if not token:
                            continue
                        if not token.isdigit():
                            self.add_error(name, f"“{token}” is not a tape number")
                            continue
                        options.append(int(token))
                if options:
                    params[pname] = {"options": options}
            if params:
                entry["params"] = params
            result.append(entry)
        return result

    def clean(self):
        data = super().clean()
        try:
            inputs = parse_tapes(data.get("inputs", ""), "CT_INPUT")
        except ValidationError as exc:
            self.add_error("inputs", exc)
            inputs = None
        try:
            outputs = parse_tapes(data.get("outputs", ""), "CT_OUTPUT")
        except ValidationError as exc:
            self.add_error("outputs", exc)
            outputs = None
        blocks = self._blocks()
        if inputs is None or outputs is None or self.errors:
            return data

        allowed = {b["type"]: {"params": b.get("params", {})} for b in blocks}
        try:
            solution, _ = from_python(
                data.get("solution_code", ""),
                n_inputs=len(inputs),
                n_outputs=len(outputs),
                allowed=allowed,
                labels={b["type"]: b["label"] for b in blocks},
            )
        except PythonConversionError as exc:
            self.add_error("solution_code", str(exc))
            solution = None

        level_data = {
            "name": data.get("name", ""),
            "description": data.get("description", ""),
            "inputs": inputs,
            "expected_outputs": outputs,
            "blocks": blocks,
        }
        if solution is not None:
            level_data["solution"] = solution
        try:
            self.spec: LevelSpec = validate_level(level_data, check_solution=True)
        except LevelSchemaError as exc:
            fields = {"name": "name", "description": "description", "inputs": "inputs", "expected_outputs": "outputs", "solution": "solution_code"}
            for issue in exc.issues:
                head = issue.path.split(".")[0].split("[")[0]
                field = fields.get(head)
                message = str(issue)
                if head == "solution":
                    message = issue.message  # paths into the block tree mean little to a teacher
                self.add_error(field, message)
        else:
            self._clean_mode(self.spec)
        return data
