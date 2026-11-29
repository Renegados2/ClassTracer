# Level modes

`Level.mode` says what students do on a level. `Level.mode_config` holds that mode's
settings. Code: `apps/levels/modes/`.

| Mode | Status |
|---|---|
| `default` | Build a block program that fills the output tapes. Unchanged behaviour; `mode_config` is `{}`. |
| `dummy` | Framework demo: type one answer, compared with the teacher's. Offered in the editor only with `DEBUG` on. |
| `fix_bug` | Fix a buggy program by changing only the lines (or slots) the teacher marked; judged on the teacher's test cases. See below. |
| `fill_condition`, `predict_output`, `convert_construct` | Planned. Valid model choices, but not registered: saving a level with one is refused. |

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

## fix_bug (`modes/fix_bug.py`, `static/js/game/modes/fix_bug.js`)

- **Config:** `bug_type` (operator, off_by_one, inverted_condition, loop_bound: picks DUM-E's
  hints, never shown), `buggy` (block program), `editable_lines` and/or `editable_slots`
  (`"<line>:<path>"`, e.g. `3:condition`, `2:value.op`), `tests` (`[{inputs, expected}]`),
  optional `prompt` and `fix` (the teacher's reference fix, checked on save, never shown).
- **Teacher editor:** end a line of the buggy Python with `# editable` (or
  `# editable: value.op`). Tests are one per line, `1, 2, 3 | 2, 4, 6`; empty = the level's tapes.
  Saving checks that the buggy program fails a test and that the fix obeys the edit rules and passes.
- **Line numbers** count `program_to_python(buggy)` lines. It is canonical, so the edit check is
  the same whether the student edited blocks or Python. Unmarked lines must stay identical and
  the line count must not change; a slot line may differ only in its marked slot.
- **Judging:** outside edit → `outside` (InvalidProgram, the line is highlighted, nothing runs);
  otherwise every test runs in the sandbox → `fixed` / `wrong` / the engine's error kind.
  The "actual" column comes from running the buggy program, so it is always true.
- **Logged:** the Attempt stores the student's program (not the snippet).

## Not done yet

- The student's mode answer is returned to the browser (`result.mode`) but not stored on the
  Attempt, which has no field for it. Storing it needs a change in `apps/analytics`.
- The level JSON format (`docs/level-schema.md`, `load_level`) has no `mode` yet. Levels
  loaded from JSON are default-mode.
