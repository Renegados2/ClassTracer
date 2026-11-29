"""Student learning profiles: Diagnosis per Attempt, per-concept and per-level stats.

Every new Attempt (see `signals.py`) is classified into a `contracts.diagnosis.Diagnosis`,
deterministically from the stored engine result (never by AI), and folded into the
student's `contracts.models.StudentProfile`:

- `ConceptStats` for each concept the Diagnosis names: attempts, successes, and a count per
  `ErrorType`. A failed run names the concepts of the block it failed on; a run with no
  failing block (passed, timed out, ...) names every concept its program uses.
- `LevelStats` for the attempt's level: attempts and active time. `hints_used` is left as is;
  nothing records hints yet.

`profile_summary()` is the only shape that may go to an AI provider (`contracts.ai.ProfileSummary`):
the pseudonym plus stats, never names, usernames, emails or user ids.

`apply_retention()` deletes profiles (and their stats) not updated for
`settings.STUDENT_PROFILE_RETENTION_DAYS` days. Attempts are kept: level unlocking and
`LevelProgress` are rebuilt from them.
"""

from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from contracts.ai import ConceptSummary, LevelSummary, ProfileSummary
from contracts.diagnosis import BLOCK_CONCEPTS, Concept, Diagnosis, error_type_for
from contracts.models import ConceptStats, LevelStats, StudentProfile

CONCEPT_ORDER = {concept: i for i, concept in enumerate(Concept)}


def _block_types(nodes) -> tuple[dict[str, str], list[str]]:
    """(id -> type map, list of every known type) for a stored program or list of blocks.

    Stored programs may be malformed (invalid runs are logged too), so this walks
    defensively and without recursion.
    """
    by_id: dict[str, str] = {}
    types: list[str] = []
    stack = list(nodes) if isinstance(nodes, list) else []
    while stack:
        node = stack.pop()
        if not isinstance(node, dict):
            continue
        btype = node.get("type")
        if isinstance(btype, str) and btype in BLOCK_CONCEPTS:
            types.append(btype)
            if isinstance(node.get("id"), str):
                by_id[node["id"]] = btype
        args = node.get("args")
        if isinstance(args, dict):
            stack.extend(args.values())
        for key in ("body", "else"):
            if isinstance(node.get(key), list):
                stack.extend(node[key])
    return by_id, types


def _concepts_of(types) -> tuple[Concept, ...]:
    found = set()
    for btype in types:
        found |= BLOCK_CONCEPTS[btype]
    return tuple(sorted(found, key=CONCEPT_ORDER.get))


def diagnose(attempt) -> Diagnosis:
    """Classify a stored Attempt. Deterministic; uses only what the Attempt recorded."""
    result = {"status": attempt.result, "error": attempt.error, "steps": attempt.steps}
    error_type = error_type_for(result, attempt.layout)
    failing = attempt.failing_block or (attempt.error or {}).get("block") or None
    by_id, types = _block_types(attempt.program)

    if error_type is not None and failing in by_id:
        concepts = _concepts_of([by_id[failing]])  # the block the run failed on
    else:
        concepts = _concepts_of(types)  # everything the program uses
    if not concepts and error_type is not None:
        # Nothing under ▶ start: judge by the loose blocks lying around, else it's about
        # building a sequence at all.
        loose = [b for stack in (attempt.layout or {}).get("loose", []) if isinstance(stack, dict) for b in stack.get("blocks", [])]
        concepts = _concepts_of(_block_types(loose)[1]) or (Concept.SEQUENCE,)
    return Diagnosis(
        error_type=error_type,
        failing_block_id=failing,
        step=attempt.steps,
        concepts=concepts,
        details={"status": attempt.result},
    )


@transaction.atomic
def update_profile(attempt) -> Diagnosis:
    """Fold one new Attempt into its student's profile. Returns the Diagnosis used."""
    diagnosis = diagnose(attempt)
    profile, _ = StudentProfile.objects.get_or_create(student_id=attempt.student_id)

    for concept in diagnosis.concepts:
        stats, _ = ConceptStats.objects.select_for_update().get_or_create(profile=profile, concept=concept.value)
        stats.attempts += 1
        if diagnosis.error_type is None:
            stats.successes += 1
        else:
            key = diagnosis.error_type.value
            stats.error_counts = {**stats.error_counts, key: stats.error_counts.get(key, 0) + 1}
        stats.save()

    level_stats, _ = LevelStats.objects.select_for_update().get_or_create(profile=profile, level_id=attempt.level_id)
    level_stats.attempts += 1
    level_stats.time_spent_ms += attempt.time_spent_ms
    level_stats.save()

    profile.save(update_fields=["updated_at"])  # keeps an active student out of retention
    return diagnosis


def profile_summary(student_id, level_id=None) -> ProfileSummary | None:
    """Compact, pseudonymous stats for AI use, or None if the student has no profile yet.

    Shape: {pseudonym, concepts: {concept: {attempts, successes, errors}}, level}. `level`
    describes `level_id` (zeros if not played yet), or is None when no level is given.
    """
    profile = StudentProfile.objects.filter(student_id=student_id).first()
    if profile is None:
        return None
    concepts: dict[str, ConceptSummary] = {}
    for stats in sorted(profile.concepts.all(), key=lambda s: CONCEPT_ORDER.get(Concept(s.concept), 99)):
        concepts[stats.concept] = ConceptSummary(
            attempts=stats.attempts,
            successes=stats.successes,
            errors={k: v for k, v in sorted(stats.error_counts.items()) if v},
        )
    level = None
    if level_id is not None:
        stats = profile.levels.filter(level_id=level_id).first()
        level = LevelSummary(
            attempts=stats.attempts if stats else 0,
            time_spent_ms=stats.time_spent_ms if stats else 0,
            hints_used=stats.hints_used if stats else 0,
        )
    return ProfileSummary(pseudonym=str(profile.pseudonym), concepts=concepts, level=level)


def apply_retention(days: int | None = None, *, now=None, dry_run: bool = False) -> int:
    """Delete profiles (and their concept/level stats) not updated for `days` days.

    `days` defaults to settings.STUDENT_PROFILE_RETENTION_DAYS. Returns how many profiles
    were (or, with dry_run, would be) deleted.
    """
    days = settings.STUDENT_PROFILE_RETENTION_DAYS if days is None else days
    if days < 1:
        raise ValueError("retention must be at least 1 day")
    cutoff = (now or timezone.now()) - timedelta(days=days)
    expired = StudentProfile.objects.filter(updated_at__lt=cutoff)
    count = expired.count()
    if not dry_run and count:
        expired.delete()  # ConceptStats / LevelStats cascade
    return count
