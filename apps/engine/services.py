"""Django-facing entry point to the engine (reads settings.ENGINE_SANDBOX)."""

from django.conf import settings

from . import interpreter
from .sandbox import run_sandboxed


def run_level(spec, program) -> dict:
    """Run a student's program against a LevelSpec. Returns the engine result dict."""
    config = settings.ENGINE_SANDBOX
    payload = {
        "program": program,
        "inputs": spec.inputs,
        "expected_outputs": spec.expected_outputs,
        "allowed": spec.allowed,
        "limits": {
            "max_steps": config["MAX_STEPS"],
            "max_output_items": config["MAX_OUTPUT_ITEMS"],
        },
    }
    if not config["ENABLED"]:
        return interpreter.run(**payload)
    return run_sandboxed(payload, timeout=config["TIMEOUT_SECONDS"], memory_mb=config["MEMORY_LIMIT_MB"])
