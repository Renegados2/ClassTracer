# Level modes

`Level.mode` says what students do on a level. `Level.mode_config` holds that mode's
settings. Code: `apps/levels/modes/`.

| Mode | Status |
|---|---|
| `default` | Build a block program that fills the output tapes. Unchanged behaviour; `mode_config` is `{}`. |
| `dummy` | Framework demo: type one answer, compared with the teacher's. Offered in the editor only with `DEBUG` on. |
| `fill_condition` | The teacher's program has gaps (`if ...:` / `while ...:`). Students fill each one from choices or a builder (variable / operator / value), and the program runs on every test case (the level's tapes + extra cases). A wrong condition names the failing case and the gap, never the condition. Logged as `WRONG_OUTPUT` until `contracts` has `WRONG_CONDITION`. See `modes/fill_condition.py`. |
| `fix_bug` | Fix a buggy program by changing only the parts the teacher marked. It must pass every test case. See below. |
| `predict_output` | Read a fixed snippet and predict its output (final tapes, or a step-by-step table of chosen variables). The engine computes the answer; see `modes/predict_output.py`. |
| `convert_construct` | Rewrite the teacher's working snippet with another construct (`while`/`for`/`if`; `for` = the `repeat` block). Config: `snippet`, `source`, `target`, `test_cases` (level-JSON tape shape; the level's own tapes are always test 1). Correct = every test passes **and** an `ast` check finds the target and no source, so the unchanged original fails. Outcomes `not_equivalent` → `WRONG_OUTPUT`, `wrong_construct` → `INVALID_PROGRAM` (no dedicated ErrorType yet). |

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

## fix_bug

| Part | How it works |
|---|---|
| Config | `bug_type` (`operator`, `off_by_one`, `inverted_condition`, `loop_bound`), `snippet` (the buggy program), `editable` (`[{block, slot?}]`) and optional `tests` (`[{inputs, expected}]`, at most 5). |
| Marking editable parts | The teacher writes the snippet in Python. A line ending in `# fix` makes that statement's params and expression slots editable, but not its body. `# fix: condition` makes only one slot or param editable. |
| Test cases | The level's own tapes are always test 1, so that run replays on the conveyor belts. Students see each test's expected output and what the buggy program produces. |
| Config checks | The snippet must use only allowed blocks and fail at least one test. Markers must name a real slot. The level's solution must pass every extra test. |
| Judging | An empty program is `empty_program`. A change outside the marked parts is `edited_elsewhere` (ErrorType `invalid_program`) and is rejected without running; the comparison is structural, so ids renumbered by the code view don't matter. Otherwise every test runs on the engine, and the first failure gives the ErrorType (a wrong fix is `wrong_output`). |
| Hints | DUM-E's text says which test failed and how to reason about that bug type. It never says the fix. The help ladder and `ai_service` hints work as for any level. |
| Game screen | Editable blocks get a dashed outline. DUM-E doesn't kick blocks in mode levels, because that would be an edit. |

## AI-drafted levels in a mode

The level builder (`/teach/build/`, `apps/level_builder/modes.py`) can create a level in any
mode except `dummy`. The AI contract (`contracts.ai.LevelProposal`) is unchanged: the AI only
proposes a correct solution (the chosen mode adds a hint to the prompt, e.g. "use a while
loop"). The exercise is then built from that solution, deterministically, and must pass the
mode's own `validate()`:

| Mode | Built from the solution |
|---|---|
| `predict_output` | The solution is the snippet, run on another example's inputs (whose outputs differ from the level's). |
| `fix_bug` | One mutation (flip a comparison, a number ±1, swap a math operator, a repeat count ±1) on one editable line, kept only if a test fails. |
| `fill_condition` | Each `if`/`while` comparison becomes a gap. Near misses are choices only if the engine shows they change some example's outputs. |
| `convert_construct` | `while` → `for` (`repeat`), or the reverse; the target block is enabled and the other examples become test cases. |

The review page shows what students start from. Approval is refused while the mode can't be built.

## Not done yet

- The student's mode answer is returned to the browser (`result.mode`) but not stored on the
  Attempt, which has no field for it. Storing it needs a change in `apps/analytics`.
- The level JSON format (`docs/level-schema.md`, `load_level`) has no `mode` yet. Levels
  loaded from JSON are default-mode.
