"""After a success: compare the run with the reference solution, then phrase it.

The comparison is deterministic. The wording goes through `ai_service.phrase_review` when AI
is enabled, else it is the template below. Neither ever shows the solution itself, only counts.
"""

from __future__ import annotations

from apps.tutor import ai_service

from .stars import Stars


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _line(what: str, mine: int, theirs: int | None) -> str:
    if theirs is None:
        return f"You used {_plural(mine, what)}."
    if mine < theirs:
        return f"You used {_plural(mine, what)}, fewer than the reference ({theirs}). Impressive!"
    if mine == theirs:
        return f"You used {_plural(mine, what)}, the same as the reference."
    return f"You used {_plural(mine, what)}; the reference uses {theirs}. Can you save {mine - theirs}?"


def comparison(stars: Stars) -> list[str]:
    return [_line("block", stars.blocks, stars.solution_blocks), _line("step", stars.steps, stars.solution_steps)]


def template_text(stars: Stars) -> str:
    head = f"{stars.count} of 3 stars!" if stars.count != 3 else "3 of 3 stars, perfect!"
    return " ".join([head, *comparison(stars)])


def build_review(stars: Stars, *, attempts: int = 0, time_spent_ms: int = 0, levels_solved: int = 0, levels_total: int = 0) -> dict:
    """{"stars", "comparison", "text", "source"}; source is "ai" or "template"."""
    lines = comparison(stars)
    if ai_service.is_enabled():
        stats = {"levels_solved": levels_solved, "levels_total": levels_total, "attempts": attempts, "time_spent_ms": time_spent_ms}
        text, source = ai_service.phrase_review(stats)["text"], "ai"
    else:
        text, source = template_text(stars), "template"
    return {"stars": stars.to_dict(), "comparison": lines, "text": text, "source": source}
