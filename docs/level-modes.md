# Level modes

`Level.mode` says what students do on a level. `Level.mode_config` holds that mode's
settings. Code: `apps/levels/modes/`.

| Mode | Status |
|---|---|
| `default` | Build a block program that fills the output tapes. Unchanged behaviour; `mode_config` is `{}`. |
| `dummy` | Framework demo: type one answer, compared with the teacher's. Offered in the editor only with `DEBUG` on. |
| `convert_construct` | Rewrite the teacher's working snippet with another construct (`while`/`for`/`if`; `for` = the `repeat` block). Config: `snippet`, `source`, `target`, `test_cases` (level-JSON tape shape; the level's own tapes are always test 1). Correct = every test passes **and** an `ast` check finds the target and no source, so the unchanged original fails. Outcomes `not_equivalent` → `WRONG_OUTPUT`, `wrong_construct` → `INVALID_PROGRAM` (no dedicated ErrorType yet). |
| `fill_condition`, `fix_bug`, `predict_output` | Planned. Valid model choices, but not registered: saving a level with one is refused. |

## What a mode provides (`Mode` in `base.py`)

| Piece | Attribute / method |
|---|---|
| Config schema | `config_schema` (JSON-schema subset, `config_schema.py`), plus `check_config(config, spec)` for cross-checks (e.g. a snippet uses only allowed blocks) |
| Teacher form | `config_form` (a Django form), `form_initial()`, `config_from_form()` |
| Student UI | `ui`: an ES module under `static/js/game/` exporting `mount({root, config, say, onChange}) -> {payload(), afterRun?(result)}` |
| Public data | `public_config()` (never the answer), `snippet()` (a block program shown as blocks, or as Python with `</>`) |
| Validator | `check(config, spec, data) -> Outcome`; deterministic, never AI |
| ErrorType mapping | `error_types`: outcome name -> `contracts.diagnosis.ErrorType` (`None` = solved) |
| DUM-E's words | `summary(outcome, result)`; must not give the answer |

Register with `@register` (`registry.py`). The name must be in `MODE_NAMES`, which also gives
the model's choices.

## Why everything else keeps working

`engine_result()` turns an Outcome into the same dict the engine returns, chosen so that
`contracts.diagnosis.error_type_for()` gives back the mapped ErrorType (tested for every
ErrorType). `levels/views.py::run` passes it to `record_attempt` as usual. The Attempt stores
the mode's snippet as `program` and no layout. From there:

- the Diagnosis is the same;
- StudentProfile stats come from the analytics signal;
- the help ladder counts failures and offers hints through `ai_service`.

There is no separate hint system. On the game screen, a mode's own DUM-E text replaces the
ladder's tape-oriented message, but the ladder still runs. Practice rounds are offered only
on default-mode levels.

## Not done yet

- The student's mode answer is returned to the browser (`result.mode`) but not stored on the
  Attempt, which has no field for it. Storing it needs a change in `apps/analytics`.
- The level JSON format (`docs/level-schema.md`, `load_level`) has no `mode` yet. Levels
  loaded from JSON are default-mode.
