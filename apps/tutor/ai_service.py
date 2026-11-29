"""The only door to the AI provider (OpenAI, through `openai_client`).

Rules (see CLAUDE.md):
- AI never grades. Correctness comes from the engine; a Diagnosis is built deterministically.
- Every AI reply goes through `safety_filter` before anyone sees it.
- With AI_ENABLED=False (the default), every function returns its deterministic fallback.
- No personal data leaves the server: only anonymous stats are sent. Not even the StudentProfile
  pseudonym goes to the provider; it is used here only as the rate-limit key.

Each public function returns the shape in `contracts.ai`. Any failure (no key, timeout, HTTP
error, invalid JSON, schema mismatch, filter rejection, rate limit) returns the same safe fallback.

Models: AI_MODEL_FAST for hints, teacher summaries and reviews; AI_MODEL_SMART for level proposals.
Prompts live in `prompts/<task>.<version>.txt`; the version is logged with every call.
"""

from __future__ import annotations

import functools
import json
import logging
import re
import time
from pathlib import Path

from django.conf import settings
from django.core.cache import cache

from apps.engine.blocks import BLOCKS
from contracts.ai import HintReply, LevelProposal, ProfileSummary, ReviewReply, ReviewStats, TeacherSummary
from contracts.diagnosis import Concept, Diagnosis, ErrorType

from .openai_client import AIError, OpenAIClient
from .schemas import SCHEMAS, validate

logger = logging.getLogger(__name__)

MAX_REPLY_CHARS = 600
MAX_HINT_WORDS = 40

# Hints that point at the problem without giving the solution or any code.
FALLBACK_HINTS: dict[ErrorType | None, str] = {
    None: "It works! Can you make it shorter?",
    ErrorType.EMPTY_PROGRAM: "Drag a block from the palette and snap it under ▶ start.",
    ErrorType.UNCONNECTED_BLOCKS: "Some blocks aren't connected. Only blocks snapped under ▶ start run, and every slot needs a value.",
    ErrorType.INFINITE_LOOP: "Your loop never stops. What changes each time around, so the condition becomes false?",
    ErrorType.EMPTY_TAPE: "You read more values than the input has. Check whether the input still has values before reading.",
    ErrorType.WRONG_OUTPUT: "Compare your output with the expected tape. Where is the first difference?",
    ErrorType.RUNTIME_ERROR: "Look at the highlighted block. What values does it get when the run stops?",
    ErrorType.DIVISION_BY_ZERO: "Something is divided by zero. Which value can be 0 there?",
    ErrorType.UNDEFINED_VARIABLE: "A variable is used before it gets a value. Where should it be set first?",
    ErrorType.TYPE_MISMATCH: "Those values don't mix. Are you combining a number with text?",
    ErrorType.BAD_VALUE: "That value doesn't fit there. Check what the block expects.",
    ErrorType.NUMBER_TOO_BIG: "A number grew too big. Does something keep multiplying?",
    ErrorType.OUTPUT_LIMIT: "Your program writes too many values. Is a loop writing forever?",
    ErrorType.MEMORY_LIMIT: "Your program used too much memory. Does a value keep growing?",
    ErrorType.TIMEOUT: "Your program took too long. Is a loop running forever?",
    ErrorType.INVALID_PROGRAM: "One of the blocks can't be used here. Read DUM-E's message and check the highlighted block.",
}
GENERIC_HINT = "Run your program step by step and watch the tapes."

# Anything that looks like code or a link is not allowed in replies to students.
_CODE = re.compile(
    r"```|`[^`]+`|\b(def|for|while|if|elif|else|import|return|print|lambda)\b.*[:(]|"
    r"\bCT_(INPUT|OUTPUT)_\d+\s*[\[.=]|[A-Za-z_]\w*\s*(=|\+=|-=)\s*\S|https?://",
)
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")

# Three or more block names in a row ("read, math, write", "repeat -> read -> write") spell out
# a solution. Two in a row ("if not") are ordinary English, so they pass.
_BLOCK_NAMES = sorted(BLOCKS if isinstance(BLOCKS, dict) else (b.type for b in BLOCKS), key=len, reverse=True)
_NAME = r"[\"'“‘\[(]?\b(?:" + "|".join(re.escape(n) for n in _BLOCK_NAMES) + r")\b[\"'”’\])]?"
_SEP = r"(?:\s*(?:,|;|->|→|=>|>|\||/|\+)\s*|\s+(?:and\s+then|then|and)\s+|\s+)"
_BLOCK_SEQUENCE = re.compile(rf"{_NAME}(?:{_SEP}{_NAME}){{2,}}", re.IGNORECASE)

# task -> (model setting, prompt file stem, max output tokens)
TASKS: dict[str, tuple[str, str, int]] = {
    "hint": ("AI_MODEL_FAST", "hint.v1", 200),
    "teacher_summary": ("AI_MODEL_FAST", "teacher_summary.v1", 300),
    "review": ("AI_MODEL_FAST", "review.v1", 200),
    "propose_level": ("AI_MODEL_SMART", "propose_level.v1", 1500),
}
PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"


def is_enabled() -> bool:
    return bool(getattr(settings, "AI_ENABLED", False))


def safety_filter(text: object, *, fallback: str, allow_code: bool = False, max_words: int | None = None) -> str:
    """Return `text` if it is safe to show, else `fallback`.

    Rejects non-strings, empty or over-long replies (more than MAX_REPLY_CHARS, or more than
    `max_words` words when given) and, unless allow_code, anything that looks like code, a link
    or a sequence of block names. Control characters are removed.
    """
    if not isinstance(text, str):
        return fallback
    cleaned = _CONTROL.sub("", text).strip()
    if not cleaned or len(cleaned) > MAX_REPLY_CHARS:
        return fallback
    if max_words is not None and len(cleaned.split()) > max_words:
        return fallback
    if not allow_code and (_CODE.search(cleaned) or _BLOCK_SEQUENCE.search(cleaned)):
        return fallback
    return cleaned


# --- provider plumbing -----------------------------------------------------------------


@functools.cache
def _prompt(stem: str) -> str:
    return (PROMPTS_DIR / f"{stem}.txt").read_text(encoding="utf-8")


def _client() -> OpenAIClient | None:
    key = getattr(settings, "OPENAI_API_KEY", "")
    return OpenAIClient(key, getattr(settings, "OPENAI_BASE_URL", "") or "https://api.openai.com/v1") if key else None


def _prices(model: str) -> tuple[float, float] | None:
    """USD per 1M (input, output) tokens from AI_PRICES entries like "gpt-x=0.15/0.60"."""
    for entry in getattr(settings, "AI_PRICES", []) or []:
        name, _, price = entry.partition("=")
        if name.strip() == model:
            try:
                tokens_in, tokens_out = price.split("/")
                return float(tokens_in), float(tokens_out)
            except ValueError:
                return None
    return None


def _log_call(task: str, model: str, prompt: str, outcome: str, started: float, tokens_in: int = 0, tokens_out: int = 0) -> None:
    prices = _prices(model)
    cost = (tokens_in * prices[0] + tokens_out * prices[1]) / 1_000_000 if prices else None
    logger.info(
        "ai_call task=%s model=%s prompt=%s outcome=%s ms=%d tokens_in=%d tokens_out=%d cost_usd=%s",
        task, model, prompt, outcome, (time.monotonic() - started) * 1000, tokens_in, tokens_out,
        f"{cost:.6f}" if cost is not None else "unknown",
    )


def _ask_model(task: str, payload: dict) -> dict | None:
    """Call the provider. Returns a reply that matches SCHEMAS[task], or None (= use the fallback)."""
    model_setting, prompt_stem, max_tokens = TASKS[task]
    model = getattr(settings, model_setting, "")
    client = _client()
    if client is None or not model:
        return None

    started = time.monotonic()
    try:
        completion = client.chat_json(
            model=model,
            system=_prompt(prompt_stem),
            user=json.dumps(payload, ensure_ascii=False, default=str),
            schema=SCHEMAS[task],
            name=task,
            timeout=float(getattr(settings, "AI_TIMEOUT", 10)),
            max_tokens=max_tokens,
        )
    except AIError as exc:
        _log_call(task, model, prompt_stem, exc.kind, started)
        return None

    try:
        reply = json.loads(completion.content)
    except ValueError:
        reply, outcome = None, "invalid_json"
    else:
        problems = validate(reply, SCHEMAS[task])
        outcome = "ok" if not problems else "schema_mismatch"
        if problems:
            logger.warning("ai_call task=%s reply does not match its schema: %s", task, "; ".join(problems[:5]))
            reply = None
    _log_call(task, model, prompt_stem, outcome, started, completion.input_tokens, completion.output_tokens)
    return reply


def _within_rate_limit(pseudonym: object) -> bool:
    """At most AI_RATE_LIMIT provider calls per student per minute. Calls without a student aren't limited."""
    limit = int(getattr(settings, "AI_RATE_LIMIT", 0) or 0)
    if not limit or not pseudonym:
        return True
    key = f"tutor:ai-rate:{pseudonym}:{int(time.time() // 60)}"
    cache.add(key, 0, timeout=90)
    try:
        count = cache.incr(key)
    except ValueError:  # evicted between add and incr
        cache.set(key, 1, timeout=90)
        count = 1
    if count > limit:
        logger.info("ai_call rate limited (limit=%d/min)", limit)
        return False
    return True


def _anonymous(profile: ProfileSummary | None) -> dict | None:
    """The stats without the pseudonym: the provider needs no identifier at all."""
    if not isinstance(profile, dict):
        return None
    return {key: value for key, value in profile.items() if key != "pseudonym"}


def _hint_cache_key(level_id: int, diagnosis: Diagnosis) -> str:
    error = diagnosis.error_type.value if diagnosis.error_type else "passed"
    concept = "+".join(sorted(c.value for c in diagnosis.concepts)) or "-"
    return f"tutor:hint:v1:{level_id}:{error}:{concept}"


def _profile_for(student_id: int, level_id: int) -> ProfileSummary | None:
    """Build a ProfileSummary from the StudentProfile. None if there is none (or no database)."""
    try:
        from contracts.models import LevelStats, StudentProfile

        profile = StudentProfile.objects.filter(student_id=student_id).first()
        if profile is None:
            return None
        concepts = {
            c.concept: {"attempts": c.attempts, "successes": c.successes, "errors": dict(c.error_counts or {})}
            for c in profile.concepts.all()
        }
        stats = LevelStats.objects.filter(profile=profile, level_id=level_id).first()
        level = {"attempts": stats.attempts, "time_spent_ms": stats.time_spent_ms, "hints_used": stats.hints_used} if stats else None
        return {"pseudonym": str(profile.pseudonym), "concepts": concepts, "level": level}
    except Exception as exc:  # an AI summary is never worth a 500
        logger.warning("could not load the student profile for an AI summary (%s)", type(exc).__name__)
        return None


# --- public API ------------------------------------------------------------------------


def get_hint(level_id: int, diagnosis: Diagnosis, profile_summary: ProfileSummary | None) -> HintReply:
    """A short hint for the student. Never a solution, never code.

    Cached by (level_id, error_type, concepts), so a cached hint never depends on the profile.
    Only replies that passed the filter are cached; fallbacks never are.
    """
    fallback = FALLBACK_HINTS.get(diagnosis.error_type, GENERIC_HINT)
    if not is_enabled():
        return {"text": fallback}

    key = _hint_cache_key(level_id, diagnosis)
    cached = cache.get(key)
    if isinstance(cached, str):
        return {"text": cached}

    pseudonym = profile_summary.get("pseudonym") if isinstance(profile_summary, dict) else None
    if not _within_rate_limit(pseudonym):
        return {"text": fallback}
    reply = _ask_model("hint", {"level_id": level_id, "diagnosis": diagnosis.to_dict(), "profile": _anonymous(profile_summary)})
    text = safety_filter((reply or {}).get("text"), fallback="", max_words=MAX_HINT_WORDS)
    if not text:
        return {"text": fallback}
    cache.set(key, text, timeout=int(getattr(settings, "AI_HINT_CACHE_SECONDS", 86400)))
    return {"text": text}


def summarize_for_teacher(student_id: int, level_id: int) -> TeacherSummary:
    """Where a student is stuck on a level, for their teacher.

    `student_id` stays on the server: the StudentProfile's stats are sent, without any identifier.
    """
    fallback: TeacherSummary = {"summary": "No AI summary available. See the student's attempts.", "stuck_concept": None, "suggestion": ""}
    if not is_enabled():
        return fallback
    profile = _profile_for(student_id, level_id)
    if not _within_rate_limit(profile and profile.get("pseudonym")):
        return fallback
    reply = _ask_model("teacher_summary", {"level_id": level_id, "profile": _anonymous(profile)})
    if not reply:
        return fallback
    stuck = reply.get("stuck_concept")
    return {
        "summary": safety_filter(reply.get("summary"), fallback=fallback["summary"]),
        "stuck_concept": stuck if stuck in {c.value for c in Concept} else None,
        "suggestion": safety_filter(reply.get("suggestion"), fallback=""),
    }


def propose_level(description: str) -> LevelProposal:
    """A draft level for a teacher. The fallback is an empty draft with their own statement.

    Any proposal must still pass apps/levels/schema.py (including running the solution).
    """
    statement = description.strip()[:MAX_REPLY_CHARS] if isinstance(description, str) else ""
    fallback: LevelProposal = {"statement": statement, "solution_py": "", "inputs": []}
    reply = _ask_model("propose_level", {"description": statement}) if is_enabled() else None
    if not reply:
        return fallback
    inputs = reply.get("inputs")
    return {
        "statement": safety_filter(reply.get("statement"), fallback=statement),
        "solution_py": safety_filter(reply.get("solution_py"), fallback="", allow_code=True),
        "inputs": inputs if isinstance(inputs, list) and all(isinstance(t, list) for t in inputs) else [],
    }


def phrase_review(stats: ReviewStats) -> ReviewReply:
    """A short, encouraging review of a session. Fallback: built from the numbers."""
    fallback = _review_text(stats)
    reply = _ask_model("review", {"stats": dict(stats) if isinstance(stats, dict) else {}}) if is_enabled() else None
    return {"text": safety_filter((reply or {}).get("text"), fallback=fallback)}


def _review_text(stats: ReviewStats) -> str:
    def number(key: str) -> int:
        value = stats.get(key) if isinstance(stats, dict) else None
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0

    solved, total, attempts = number("levels_solved"), number("levels_total"), number("attempts")
    minutes = round(number("time_spent_ms") / 60000)
    if not total and not attempts:
        return "No levels played yet. Ready when you are!"
    parts = [f"You solved {solved} of {total} levels" if total else f"You solved {solved} levels"]
    if attempts:
        parts.append(f"in {attempts} {'try' if attempts == 1 else 'tries'}")
    if minutes:
        parts.append(f"over about {minutes} {'minute' if minutes == 1 else 'minutes'}")
    return " ".join(parts) + ". Keep going!"
