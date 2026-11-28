"""DUM-E's short, student-friendly summaries of engine results.

Rule-based for now; a model-backed tutor can later wrap or replace
`summarize()` without changing its return shape.
"""

from __future__ import annotations

import json

from apps.engine.interpreter import Status

HAPPY, NEUTRAL, WORRIED = "happy", "neutral", "worried"


def _show(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def _wrong_output(result: dict) -> str:
    for tape in result["tapes"]["outputs"]:
        if tape["matches"]:
            continue
        i, actual, expected = tape["first_mismatch"], tape["actual"], tape["expected"]
        name = tape["name"]
        if i >= len(actual):
            missing = len(expected) - len(actual)
            return f"{name} is missing {missing} value(s). Next I expected {_show(expected[i])}."
        if i >= len(expected):
            return f"{name} got extra values: {_show(actual[i])} wasn't expected. Do you stop writing in time?"
        return f"{name}, box {i + 1}: expected {_show(expected[i])} but your program wrote {_show(actual[i])}."
    return "The output doesn't match yet."


ERROR_HINTS = {
    "EmptyInputError": "{message}. Check 'input has values' before you read.",
    "NameError": "You used a variable before setting it: {message}.",
    "ZeroDivisionError": "Division by zero! Make sure the right side of ÷ or mod is never 0.",
    "TypeError": "Those values don't mix: {message}.",
    "ValueError": "That value doesn't work here: {message}.",
    "OverflowError": "Whoa, {message}.",
    "OutputLimitError": "{message}. Is a loop writing forever?",
    "MemoryError": "Your program used too much memory.",
}


def summarize(result: dict) -> dict:
    """Return {"text": str, "mood": happy|neutral|worried} for a run result."""
    status = result["status"]
    error = result.get("error") or {}

    if status == Status.PASSED:
        return {"text": f"All outputs match. Great job! ({result['steps']} steps)", "mood": HAPPY}
    if status == Status.FAILED:
        return {"text": _wrong_output(result), "mood": NEUTRAL}
    if status == Status.EMPTY_PROGRAM:
        return {"text": "There are no blocks yet. Drag some from the palette into the play area!", "mood": NEUTRAL}
    if status == Status.INVALID_PROGRAM:
        message = error.get("message", "")
        detail = message.split(": ", 1)[-1] if ": " in message else message
        return {"text": f"Something isn't connected: {detail}.", "mood": WORRIED}
    if status == Status.STEP_LIMIT:
        return {"text": f"I stopped after {result['steps'] - 1:,} steps. Does your loop ever end?", "mood": WORRIED}
    if status == Status.TIMEOUT:
        return {"text": "That took too long, so I stopped it. Look for a loop that never ends.", "mood": WORRIED}

    error_type = error.get("type", "Error")
    text = ERROR_HINTS.get(error_type, "{message}.").format(message=error.get("message", "something went wrong"))
    return {"text": f"{error_type}: {text[:1].upper()}{text[1:]}", "mood": WORRIED}
