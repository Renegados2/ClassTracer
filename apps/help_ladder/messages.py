"""DUM-E's handwritten error messages: one per ErrorType, in ca/es/en (`locale/<lang>.json`).

Templates may use only {tape}, {step} and {block}. They are filled by plain substitution
(never str.format), here and in `static/js/help/ladder.js`, so both render the same text.
"""

from __future__ import annotations

import json
import re
from functools import cache
from pathlib import Path

from django.utils.translation import get_language

from apps.engine.blocks import catalog_as_dict
from contracts.diagnosis import ErrorType

LANGUAGES = ("ca", "es", "en")
DEFAULT_LANGUAGE = "en"
PLACEHOLDERS = frozenset({"tape", "step", "block"})
LOCALE_DIR = Path(__file__).resolve().parent / "locale"

_FIELD = re.compile(r"\{(\w+)\}")
_TAPE = re.compile(r"\bCT_(?:INPUT|OUTPUT)_\d+\b")


@cache
def catalog(lang: str) -> dict:
    """The whole locale file: {"lang", "ui": {...}, "errors": {ErrorType value: template}}."""
    return json.loads((LOCALE_DIR / f"{lang}.json").read_text(encoding="utf-8"))


def language(code: str | None = None) -> str:
    """Map a language code ("es-es", "ca", None = Django's current one) to ca/es/en."""
    code = (code or get_language() or "").lower().replace("_", "-").split("-")[0]
    return code if code in LANGUAGES else DEFAULT_LANGUAGE


def fill(template: str, values: dict[str, str]) -> str:
    return _FIELD.sub(lambda m: values.get(m.group(1), m.group(0)), template)


def render(error_type: ErrorType | str, lang: str, *, tape: str = "", step: int = 0, block: str = "") -> str:
    """DUM-E's sentence for an error. `block` is the block's label ("write"), not its id."""
    data = catalog(language(lang))
    ui = data["ui"]
    values = {
        "tape": tape or ui["tape_fallback"],
        "step": str(step),
        "block": fill(ui["block_name"], {"label": block}) if block else ui["block_fallback"],
    }
    return fill(data["errors"][ErrorType(error_type).value], values)


# --- placeholder values from a stored Attempt -------------------------------------------


def _find(node, block_id):
    if isinstance(node, list):
        for item in node:
            found = _find(item, block_id)
            if found:
                return found
    elif isinstance(node, dict):
        if node.get("id") == block_id and "type" in node:
            return node
        for value in node.values():
            if isinstance(value, (list, dict)):
                found = _find(value, block_id)
                if found:
                    return found
    return None


def block_type(program, block_id) -> str | None:
    node = _find(program, block_id) if block_id else None
    return node.get("type") if node else None


def context_for(attempt, spec=None) -> dict:
    """{tape, step, block} for `render`, from an Attempt (and the level spec, for labels)."""
    error = attempt.error or {}
    tape = ""
    if attempt.result == "failed" and spec is not None:
        for i, expected in enumerate(spec.expected_outputs):
            actual = attempt.output[i] if i < len(attempt.output or []) else []
            if actual != expected:
                tape = f"CT_OUTPUT_{i + 1}"
                break
    else:
        match = _TAPE.search(str(error.get("message", "")))
        tape = match.group(0) if match else ""
    label = ""
    btype = block_type(attempt.program, error.get("block"))
    if btype:
        labels = {b.type: b.label for b in spec.blocks} if spec is not None else {}
        label = labels.get(btype) or catalog_as_dict().get(btype, {}).get("label", btype)
    return {"tape": tape, "step": attempt.steps, "block": label}
