"""Shared contracts between parallel workstreams. Changing them needs an explicit agreement.

- `contracts.diagnosis`: ErrorType, Concept, Diagnosis, BLOCK_CONCEPTS, error_type_for().
- `contracts.ai`: the shapes the AI service takes and returns (TypedDicts).
- `contracts.models`: StudentProfile (+ ConceptStats, LevelStats): fields only.

`diagnosis` and `ai` are pure Python (no Django), so the engine side can import them.
"""
