"""Practice rules: when to offer a round, making and running rounds, reviews after a success.

All deterministic. Grading is the engine's; the AI (if enabled) only phrases the review.
"""

from __future__ import annotations

import dataclasses
import secrets
from collections import Counter

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.analytics.models import Attempt, LevelProgress
from apps.analytics.services import play_sequence
from apps.engine.interpreter import Limits, Status
from apps.engine.services import run_level
from apps.tutor.summaries import summarize
from contracts.diagnosis import BLOCK_CONCEPTS, Concept, Diagnosis, ErrorType, error_type_for

from .generator import PracticeUnavailable, make_practice
from .models import PracticeRound
from .review import build_review
from .stars import compute_stars, reference_for

CONCEPT_ORDER = list(Concept)


def engine_limits() -> Limits:
    config = settings.ENGINE_SANDBOX
    return Limits(max_steps=config["MAX_STEPS"], max_output_items=config["MAX_OUTPUT_ITEMS"])


# --- diagnosing past attempts ------------------------------------------------------------


def _walk(nodes):
    for node in nodes if isinstance(nodes, list) else [nodes]:
        if not isinstance(node, dict):
            continue
        yield node
        for value in (node.get("args") or {}).values():
            yield from _walk(value)
        yield from _walk(node.get("body") or [])
        yield from _walk(node.get("else") or [])


def concepts_of(node: dict) -> set[Concept]:
    """Concepts of a block and of the values in its slots (not of the statements it contains)."""
    found = set(BLOCK_CONCEPTS.get(node.get("type"), ()))
    for value in (node.get("args") or {}).values():
        if isinstance(value, dict):
            found |= concepts_of(value)
    return found


def _ordered(concepts) -> tuple[Concept, ...]:
    return tuple(sorted(concepts, key=CONCEPT_ORDER.index))


def diagnose_attempt(attempt: Attempt) -> Diagnosis:
    """Attempt -> Diagnosis. The blamed block is the error's block; for wrong output (whose
    failing write isn't stored on the Attempt) every `write` in the program is blamed."""
    error = attempt.error or {}
    error_type = error_type_for({"status": attempt.result, "error": error}, attempt.layout)
    block_id = error.get("block")
    nodes = list(_walk(attempt.program or []))
    if block_id:
        blamed = [n for n in nodes if n.get("id") == block_id][:1]
    elif error_type == ErrorType.WRONG_OUTPUT:
        blamed = [n for n in nodes if n.get("type") == "write"]
    else:
        blamed = []
    concepts = set().union(*(concepts_of(n) for n in blamed)) if blamed else set()
    return Diagnosis(error_type, block_id, attempt.steps, _ordered(concepts))


def repeated_concept(student, level) -> tuple[Concept | None, int]:
    """The concept blamed most often in the failures since the student's last pass, and how often."""
    counts: Counter = Counter()
    for attempt in Attempt.objects.filter(student=student, level=level).order_by("-created_at", "-pk")[:200]:
        if attempt.result == Status.PASSED:
            break
        counts.update(diagnose_attempt(attempt).concepts)
    if not counts:
        return None, 0
    concept = max(counts, key=lambda c: (counts[c], -CONCEPT_ORDER.index(c)))
    return concept, counts[concept]


def offer_for(student, level) -> dict:
    """{"offer", "concept", "failures", "threshold"}: offer after PRACTICE_OFFER_AFTER failures on one concept."""
    threshold = settings.PRACTICE_OFFER_AFTER
    concept, failures = repeated_concept(student, level)
    offer = bool(concept) and failures >= threshold and bool(level.solution)
    return {"offer": offer, "concept": concept.value if offer else None, "failures": failures, "threshold": threshold}


# --- rounds -----------------------------------------------------------------------------


def start_round(student, level, *, concept: str = "", seed: int | None = None) -> PracticeRound:
    """Create a round for `level`. Raises PracticeUnavailable (or LevelSchemaError for a broken level)."""
    spec = level.spec()
    seed = secrets.randbits(48) if seed is None else seed
    practice = make_practice(spec, seed, limits=engine_limits())
    return PracticeRound.objects.create(
        student=student,
        level=level,
        concept=concept if concept in {c.value for c in Concept} else "",
        seed=practice.seed,
        inputs=practice.inputs,
        expected_outputs=practice.expected_outputs,
    )


def _activity_counts(student, activity) -> tuple[int, int]:
    total = len(play_sequence(activity))
    solved = LevelProgress.objects.filter(student=student, activity=activity, solved=True).count()
    return solved, total


def run_round(practice: PracticeRound, program) -> dict:
    """Run a program on the round's tapes. Adds "tutor", and on success "stars" and "review"."""
    level = practice.level
    spec = dataclasses.replace(level.spec(), inputs=practice.inputs, expected_outputs=practice.expected_outputs)
    result = run_level(spec, program)
    payload = {**result, "tutor": summarize(result)}
    with transaction.atomic():
        current = PracticeRound.objects.select_for_update().get(pk=practice.pk)
        current.runs += 1
        if result["success"]:
            reference = reference_for(spec.solution, spec.inputs, len(spec.expected_outputs), engine_limits())
            stars = compute_stars(program, result, reference)
            solved, total = _activity_counts(current.student, level.activity)
            payload["stars"] = stars.to_dict()
            payload["review"] = build_review(stars, attempts=current.runs, levels_solved=solved, levels_total=total)
            current.best_stars = max(current.best_stars or 0, stars.count)
            current.solved_at = current.solved_at or timezone.now()
        current.save(update_fields=["runs", "best_stars", "solved_at"])
    payload["round"] = {"id": current.pk, "runs": current.runs, "best_stars": current.best_stars, "solved": current.solved_at is not None}
    return payload


# --- review of the real level -----------------------------------------------------------


def level_review(student, level) -> dict | None:
    """Stars + review for the student's latest passing run of `level`, or None if none passed."""
    attempt = Attempt.objects.filter(student=student, level=level, result=Status.PASSED).order_by("-created_at", "-pk").first()
    if attempt is None:
        return None
    spec = level.spec()
    reference = reference_for(spec.solution, spec.inputs, len(spec.expected_outputs), engine_limits())
    stars = compute_stars(attempt.program, {"status": attempt.result, "steps": attempt.steps}, reference)
    progress = LevelProgress.objects.filter(student=student, level=level).first()
    solved, total = _activity_counts(student, level.activity)
    return build_review(
        stars,
        attempts=(progress.tries_to_solve or progress.tries) if progress else 0,
        time_spent_ms=(progress.time_to_solve_ms or 0) if progress else 0,
        levels_solved=solved,
        levels_total=total,
    )


__all__ = ["PracticeUnavailable", "offer_for", "start_round", "run_round", "level_review", "diagnose_attempt"]
