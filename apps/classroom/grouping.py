"""Deterministic difficulty grouping from StudentProfile stats (no AI).

A student is *stuck* on a concept when they tried it at least MIN_ATTEMPTS times and failed at
least STUCK_FAILURE_RATE of those runs. Among such concepts the stuck one has the highest failure
rate (then most failures, then Concept order). Their top error is the most frequent ErrorType
on that concept. Students without a stuck concept are "on track", or "not started" when they
have no runs at all. Pure Python: callers pass the stats in.
"""

from __future__ import annotations

from dataclasses import dataclass

from contracts.diagnosis import Concept, ErrorType

MIN_ATTEMPTS = 3
STUCK_FAILURE_RATE = 0.5

CONCEPT_ORDER = list(Concept)
ERROR_ORDER = list(ErrorType)
CONCEPT_LABELS = {
    Concept.SEQUENCE: "sequences",
    Concept.LOOP: "loops",
    Concept.CONDITIONAL: "conditions",
    Concept.OPERATOR: "operators",
    Concept.VARIABLE: "variables",
}
ON_TRACK, NOT_STARTED = "on_track", "not_started"
BUCKET_NAMES = {ON_TRACK: "On track", NOT_STARTED: "Not started yet"}


@dataclass(frozen=True)
class ConceptRow:
    concept: str
    attempts: int
    successes: int
    error_counts: dict


@dataclass(frozen=True)
class Difficulty:
    stuck_concept: Concept | None
    top_error: ErrorType | None
    attempts: int  # runs counted on the stuck concept, else the most on any concept
    failure_rate: float  # on the stuck concept, else 0

    @property
    def bucket(self) -> str:
        if self.stuck_concept:
            return f"stuck:{self.stuck_concept.value}"
        return ON_TRACK if self.attempts else NOT_STARTED


def bucket_name(bucket: str) -> str:
    if bucket.startswith("stuck:"):
        return f"Stuck on {CONCEPT_LABELS[Concept(bucket.split(':', 1)[1])]}"
    return BUCKET_NAMES[bucket]


def bucket_order(bucket: str) -> int:
    if bucket.startswith("stuck:"):
        return CONCEPT_ORDER.index(Concept(bucket.split(":", 1)[1]))
    return len(CONCEPT_ORDER) + (0 if bucket == ON_TRACK else 1)


def _top_error(error_counts: dict) -> ErrorType | None:
    known = [(n, ErrorType(k)) for k, n in error_counts.items() if k in ErrorType._value2member_map_ and isinstance(n, int) and n > 0]
    if not known:
        return None
    return max(known, key=lambda item: (item[0], -ERROR_ORDER.index(item[1])))[1]


def difficulty(rows: list[ConceptRow]) -> Difficulty:
    candidates = []
    for row in rows:
        if row.concept not in Concept._value2member_map_ or row.attempts < MIN_ATTEMPTS:
            continue
        failures = max(0, row.attempts - row.successes)
        rate = failures / row.attempts
        if rate >= STUCK_FAILURE_RATE:
            concept = Concept(row.concept)
            candidates.append(((rate, failures, -CONCEPT_ORDER.index(concept)), concept, row, rate))
    if candidates:
        _, concept, row, rate = max(candidates, key=lambda c: c[0])
        return Difficulty(concept, _top_error(row.error_counts), row.attempts, round(rate, 2))
    return Difficulty(None, None, max((r.attempts for r in rows), default=0), 0.0)


def group_students(difficulties: dict) -> list[tuple[str, list]]:
    """{student_key: Difficulty} -> [(bucket, [student_key, ...])] in a stable order."""
    buckets: dict[str, list] = {}
    for key, diff in difficulties.items():
        buckets.setdefault(diff.bucket, []).append(key)
    return [(b, sorted(buckets[b])) for b in sorted(buckets, key=bucket_order)]
