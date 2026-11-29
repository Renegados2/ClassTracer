"""Level modes: what the student is asked to do on a level. See base.py."""

from . import default, dummy  # noqa: F401  (registers the modes)
from . import fix_bug  # noqa: F401  (fix_bug mode)
from .base import Mode, Outcome, engine_result
from .registry import DEFAULT, MODE_NAMES, all_modes, editor_modes, get_mode, is_registered, register

__all__ = [
    "DEFAULT",
    "MODE_NAMES",
    "Mode",
    "Outcome",
    "all_modes",
    "editor_modes",
    "engine_result",
    "get_mode",
    "is_registered",
    "register",
]
