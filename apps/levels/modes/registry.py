"""The mode registry: Level.mode name -> Mode instance."""

from __future__ import annotations

from django.conf import settings

from .base import Mode

DEFAULT = "default"

# Every name Level.mode may hold (the model's choices). Only registered ones can be used:
# the others are planned and not implemented yet.
MODE_NAMES = {
    "default": "Build the program (blocks)",
    "fill_condition": "Fill in the condition",
    "fix_bug": "Fix the bug",
    "predict_output": "Predict the output",
    "convert_construct": "Convert the construct",
    "dummy": "Dummy (framework demo)",
}

_REGISTRY: dict[str, Mode] = {}


def register(cls: type[Mode]) -> type[Mode]:
    """Class decorator: make a Mode available under its `name`."""
    if cls.name not in MODE_NAMES:
        raise ValueError(f"unknown mode name {cls.name!r}: add it to MODE_NAMES (and Level.mode choices)")
    if cls.name in _REGISTRY:
        raise ValueError(f"mode {cls.name!r} is already registered")
    _REGISTRY[cls.name] = cls()
    return cls


def get_mode(name: str) -> Mode:
    """The registered mode `name`. Raises KeyError for unknown or not-yet-implemented modes."""
    return _REGISTRY[name]


def is_registered(name: str) -> bool:
    return name in _REGISTRY


def all_modes() -> list[Mode]:
    return [_REGISTRY[name] for name in MODE_NAMES if name in _REGISTRY]


def editor_modes(current: str | None = None) -> list[Mode]:
    """Modes a teacher may pick: demo modes only with DEBUG on (or if the level already uses one)."""
    return [m for m in all_modes() if not m.demo or settings.DEBUG or m.name == current]
