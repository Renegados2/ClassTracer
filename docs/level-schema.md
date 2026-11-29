# Level JSON schema (version 1)

A **Level** is one puzzle: input tapes, the output tapes the student must
produce, and the blocks they may use. The same JSON shape is used in three places:

- level files (`docs/examples/levels/*.json`, imported with `manage.py load_level`),
- the `Level` model (`inputs`, `expected_outputs`, `available_blocks`, `solution` fields),
- the game screen (embedded in the page as `game-data`),
- the teacher level editor (`/teach/`), which builds this JSON from a form and converts the
  Python solution to a block program with `apps/engine/pycode.py`.

The validator is `apps/levels/schema.py`. It is the authoritative definition:
if this document and the code disagree, the code wins and this file should be fixed.

```python
from apps.levels.schema import load_level_file, load_level_json, validate_level, LevelSchemaError

spec = load_level_file("docs/examples/levels/02-double.json")   # -> LevelSpec
spec = validate_level(data_dict, check_solution=True)
```

## Example

```json
{
  "schema_version": 1,
  "name": "Double it",
  "description": "Write each input value multiplied by two.",
  "inputs": {"CT_INPUT_1": [1, 2, 3, 10]},
  "expected_outputs": {"CT_OUTPUT_1": [2, 4, 6, 20]},
  "blocks": [
    {"type": "while", "label": "repeat while"},
    {"type": "has_input", "label": "input has values"},
    {"type": "read", "label": "read input"},
    {"type": "write", "label": "write"},
    {"type": "math", "label": "math", "params": {"op": {"options": ["+", "*"], "default": "*"}}},
    {"type": "number", "label": "number"}
  ],
  "solution": [
    {"type": "while", "args": {"condition": {"type": "has_input", "params": {"tape": 1}}}, "body": [
      {"type": "write", "params": {"tape": 1}, "args": {"value":
        {"type": "math", "params": {"op": "*"}, "args": {
          "left": {"type": "read", "params": {"tape": 1}},
          "right": {"type": "number", "params": {"value": 2}}}}}}
    ]}
  ]
}
```

## Top-level fields

| Field | Type | Required | Rules |
|---|---|---|---|
| `schema_version` | integer | no (default `1`) | Must be `1`. |
| `name` | string | **yes** | Non-empty, ≤ 200 characters. |
| `description` | string | no | Shown to the student. DUM-E reads it out when the level opens. |
| `inputs` | object | no (default `{}`) | Input tapes; see [Tapes](#tapes). May be empty. |
| `expected_outputs` | object | **yes** | Output tapes; at least one. |
| `blocks` | array | **yes** | Allowed blocks; see [Allowed blocks](#allowed-blocks). |
| `solution` | array | no | A reference [block program](#block-programs). When present it must use only the allowed blocks **and solve the level**. |

Any other key is an error. If the key is close to a real one, the error suggests it
(`expected_output: unknown field; did you mean 'expected_outputs'?`).

## Tapes

```json
"inputs":           {"CT_INPUT_1": [1, 5, 7], "CT_INPUT_2": [2, 5, 3]},
"expected_outputs": {"CT_OUTPUT_1": [3, 10, 10]}
```

- Keys are `CT_INPUT_<n>` / `CT_OUTPUT_<n>`, numbered **consecutively from 1** (no gaps).
- Each tape is an array of **scalars**: integers, finite numbers, strings (≤ 200 chars) or booleans.
  `null`, arrays and objects are rejected.
- At most 8 tapes of each kind and 1000 values per tape.
- Values are compared **by type and value**: `"2"` does not match `2`, and `true` does not match `1`.

In code, `LevelSpec.inputs` / `.expected_outputs` are lists ordered by tape number
(index 0 = `CT_INPUT_1`).

## Allowed blocks

Each entry makes one block type available in the palette:

```json
{"type": "write", "label": "write", "params": {"tape": {"options": [1]}}}
```

| Field | Type | Required | Rules |
|---|---|---|---|
| `type` | string | **yes** | A block type from the catalog below. Each type may appear only once. |
| `label` | string | no | Palette and block text, ≤ 60 characters. Defaults to the catalog label. |
| `params` | object | no | Restrictions per parameter: `{"<param>": {"options": [...], "default": value}}`. |

A parameter restriction may have:

- `options`: a non-empty list of allowed values. The UI shows a dropdown and the engine
  rejects any other value.
- `default`: the value a newly dragged block starts with. It must be valid, and must be
  one of `options` when both are given.

Cross-field checks:

- At least one statement block must be allowed.
- If the level has output tapes, `write` must be allowed.
- If any allowed block has value slots (e.g. `write`, `math`), at least one value
  block must be allowed too.
- Tape options must refer to tapes that exist (`tape 2 does not exist: this level has 1 CT_OUTPUT tape(s) (1..1)`).

### Block catalog

Defined in `apps/engine/blocks.py`, the single source of truth.

**Statements** (stack vertically):

| type | params | value slots | nested lists | Python equivalent |
|---|---|---|---|---|
| `set` | `var` (name) | `value` | | `var = value` |
| `write` | `tape` (output #) | `value` | | `CT_OUTPUT_n.append(value)` |
| `if` | | `condition` | `body`, `else` (optional) | `if condition: … else: …` |
| `while` | | `condition` | `body` | `while condition: …` |
| `repeat` | | `times` | `body` | `for _ in range(times): …` |

**Values** (go into slots):

| type | params | value slots | result |
|---|---|---|---|
| `number` | `value` (number) | | the number |
| `text` | `value` (string ≤ 200) | | the text |
| `variable` | `var` (name) | | the variable's value (`NameError` if unset) |
| `read` | `tape` (input #) | | next value from `CT_INPUT_n` (`EmptyInputError` if none left) |
| `has_input` | `tape` (input #) | | `true` while `CT_INPUT_n` has unread values |
| `math` | `op`: `+ - * // %` | `left`, `right` | number (`+` also joins two texts) |
| `compare` | `op`: `== != < <= > >=` | `left`, `right` | boolean |
| `logic` | `op`: `and or` | `left`, `right` | Python `and`/`or` |
| `not` | | `value` | boolean |

Parameter kinds: `tape_in` / `tape_out` (1-based tape number), `var` (identifier
`[A-Za-z_][A-Za-z0-9_]*`, ≤ 30 chars), `number`, `text`, `op` (one of the listed operators).

## Block programs

Student submissions and `solution` use the same shape: an array of statement nodes.

```json
{
  "id": "b7",
  "type": "write",
  "params": {"tape": 1},
  "args": {"value": {"type": "read", "params": {"tape": 1}}},
  "body": [],
  "else": []
}
```

- `id` is optional. The engine echoes it in traces and errors so the UI can highlight the block.
- Every parameter of the type is required. Every value slot must be filled; an empty slot gives
  `the 'value' slot of block 'write' is empty`.
- Limits: 500 blocks, nesting depth 40.

Programs are validated by `apps/engine/program.py::validate_program` and run by
`apps/engine/interpreter.py::run`. Their Python form (the "</>" code view) is the "Python
equivalent" column above; an empty slot is written as `...`.

### Layout (free placement)

Blocks can sit anywhere in the playing area. Position never decides execution order: the
**program** is only the stack snapped under the "▶ start" anchor. Other stacks are *loose*.
They are shown faded, left out of the code view, and never run. The game sends the
positions next to the program, and they are saved on each Attempt (`Attempt.layout`):

```json
{
  "program": [...],
  "layout": {
    "start": {"x": 24, "y": 24},
    "loose": [{"x": 320, "y": 90, "blocks": [...]}]
  }
}
```

A loose stack is a list of statements or a single value block. Loose blocks may be
unfinished (empty slots). `validate_layout` only checks shape and size: 0..100000
coordinates, at most 200 stacks and 500 blocks. A layout that fails these checks is not
saved (`Attempt.layout` is `null`), but the program still runs.

### Failing block

Every run result has `failing_block`, which is the id of the block to blame, or `null`. On an
error it is `error.block`. On wrong output it is the `write` that produced the first wrong
value. If a tape is missing values, it is the last `write` to that tape, or `null` if that tape
was never written. The game uses it for DUM-E's kick.

## Error messages

`LevelSchemaError` collects **every** problem, each with a JSON path:

```
Level 'Double it' is invalid:
  - inputs.CT_INPUT_3: tapes must be numbered consecutively from 1 (missing CT_INPUT_2)
  - blocks[1].params.tape.options[0]: tape 2 does not exist: this level has 1 CT_OUTPUT tape(s) (1..1)
  - solution: the solution writes [2, 4, 6] to CT_OUTPUT_1, but expected_outputs says [2, 4, 7]
```

`exc.issues` is a list of `Issue(path, message)`. In the admin, `Level.clean()` maps each
issue to its form field (`blocks…` → `available_blocks`).

## Checking a file

```bash
python manage.py load_level 0 path/to/level.json --check      # validate only
python manage.py load_level <activity_id> path/to/level.json  # validate + add to an activity
python manage.py load_level <activity_id> test.json --test    # add as the activity's Test
```
