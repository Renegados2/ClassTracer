"""What the teacher sees about a student when they open a help chat.

With AI enabled, the summary comes from `ai_service.summarize_for_teacher` (cut to MAX_LINES).
With AI disabled, or when the AI call fails or returns its own fallback, the teacher gets
deterministic stats instead: attempts, last error type and the concept the student is stuck on.
The AI never grades: every number here comes from the engine's results.
"""

from __future__ import annotations

import logging
from collections import Counter

from apps.analytics.models import Attempt, LevelProgress
from apps.tutor import ai_service
from contracts.ai import ProfileSummary
from contracts.diagnosis import BLOCK_CONCEPTS, Concept, error_type_for
from contracts.models import StudentProfile

log = logging.getLogger(__name__)

MAX_LINES = 3
MAX_LINE_CHARS = 200
RECENT_ATTEMPTS = 20  # failing attempts looked at to guess the stuck concept without a profile

# summarize_for_teacher's own fallback text: it means "no AI answer", so we show stats instead.
_AI_FALLBACK_SUMMARY = "No AI summary available. See the student's attempts."


def profile_summary(student, level) -> ProfileSummary | None:
    """The student's StudentProfile in the contract shape, or None if no profile exists yet."""
    profile = StudentProfile.objects.filter(student=student).first()
    if profile is None:
        return None
    concepts = {
        stats.concept: {"attempts": stats.attempts, "successes": stats.successes, "errors": dict(stats.error_counts or {})}
        for stats in profile.concepts.all()
    }
    level_stats = profile.levels.filter(level=level).first()
    return {
        "pseudonym": str(profile.pseudonym),
        "concepts": concepts,
        "level": (
            {"attempts": level_stats.attempts, "time_spent_ms": level_stats.time_spent_ms, "hints_used": level_stats.hints_used}
            if level_stats
            else None
        ),
    }


def _stuck_from_profile(profile: ProfileSummary | None) -> str | None:
    """The concept with the most errors (ties: fewest successes per attempt, then name)."""
    if not profile:
        return None
    scored = []
    for concept, stats in profile["concepts"].items():
        errors = sum(n for n in stats["errors"].values() if isinstance(n, int))
        if errors <= 0:
            continue
        rate = stats["successes"] / stats["attempts"] if stats["attempts"] else 0.0
        scored.append((-errors, rate, concept))
    return min(scored)[2] if scored else None


def _find_block_type(nodes, block_id: str) -> str | None:
    for node in nodes or []:
        if not isinstance(node, dict):
            continue
        if node.get("id") == block_id:
            return node.get("type")
        children = list((node.get("args") or {}).values()) if isinstance(node.get("args"), dict) else []
        found = _find_block_type(children + list(node.get("body") or []) + list(node.get("else") or []), block_id)
        if found:
            return found
    return None


def _stuck_from_attempts(student, level) -> str | None:
    """The concept of the blocks that failed most in the student's recent runs of this level."""
    counts: Counter[str] = Counter()
    failed = Attempt.objects.filter(student=student, level=level, error__isnull=False).order_by("-created_at")
    for attempt in failed[:RECENT_ATTEMPTS]:
        block_id = (attempt.error or {}).get("block")
        block_type = _find_block_type(attempt.program, block_id) if isinstance(block_id, str) else None
        for concept in BLOCK_CONCEPTS.get(block_type or "", ()):
            counts[concept.value] += 1
    if not counts:
        return None
    top = max(counts.values())
    return min(c for c, n in counts.items() if n == top)


def stats_for(student, level) -> dict:
    """Deterministic stats for the student on this level. No AI."""
    progress = LevelProgress.objects.filter(student=student, level=level).first()
    profile = profile_summary(student, level)
    attempts = progress.tries if progress else ((profile or {}).get("level") or {}).get("attempts", 0)
    last_error = None
    if progress and progress.last_result:
        kind = error_type_for({"status": progress.last_result, "error": {"type": progress.last_error_type}})
        last_error = kind.value if kind else None
    return {
        "attempts": attempts,
        "solved": bool(progress and progress.solved),
        "last_error_type": last_error,
        "stuck_concept": _stuck_from_profile(profile) or _stuck_from_attempts(student, level),
    }


def _lines(*texts: str) -> list[str]:
    lines = []
    for text in texts:
        for line in (text or "").splitlines():
            line = line.strip()
            if line:
                lines.append(line[:MAX_LINE_CHARS])
    return lines[:MAX_LINES]


def _ai_summary(student, level) -> dict | None:
    """The AI summary, or None when AI is off, fails, or has nothing to say."""
    if not ai_service.is_enabled():
        return None
    try:
        reply = ai_service.summarize_for_teacher(student.pk, level.pk)
    except Exception:  # any provider failure means "show the stats"
        log.exception("AI teacher summary failed")
        return None
    if not isinstance(reply, dict):
        return None
    summary = reply.get("summary") if isinstance(reply.get("summary"), str) else ""
    if not summary.strip() or summary.strip() == _AI_FALLBACK_SUMMARY:
        return None
    suggestion = reply.get("suggestion") if isinstance(reply.get("suggestion"), str) else ""
    lines = _lines(summary, suggestion)
    if not lines:
        return None
    stuck = reply.get("stuck_concept")
    return {"lines": lines, "stuck_concept": stuck if stuck in Concept._value2member_map_ else None}


def summary_for(help_request) -> dict:
    """The JSON the teacher's chat panel shows: {source: "ai"|"stats", lines, stats}."""
    student, level = help_request.student, help_request.level
    stats = stats_for(student, level)
    ai = _ai_summary(student, level)
    if ai:
        if ai["stuck_concept"]:
            stats["stuck_concept"] = ai["stuck_concept"]
        return {"source": "ai", "lines": ai["lines"], "stats": stats}
    return {"source": "stats", "lines": _stats_lines(stats), "stats": stats}


def _label(value: str | None) -> str:
    return value.replace("_", " ") if value else "none"


def _stats_lines(stats: dict) -> list[str]:
    tries = stats["attempts"]
    first = f"{tries} {'attempt' if tries == 1 else 'attempts'} on this level" + (" (solved)" if stats["solved"] else "")
    return [first, f"Last error: {_label(stats['last_error_type'])}", f"Stuck on: {_label(stats['stuck_concept'])}"]
