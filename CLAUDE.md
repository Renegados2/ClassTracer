# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 1. Project overview

**ClassTracer** is an educational block-programming game built with Django. Teachers create
Activities: ordered Levels, an optional Test and a join code. Students join with the code and
solve Levels by connecting Blocks that read input tapes and write output tapes. A "</>" toggle
switches between blocks and Python. DUM-E is a pixel-art robot tutor. He walks over the
playfield, explains each run, and kicks the failing block out of the program on errors.

## 2. Glossary

| Term | Meaning (where) |
|---|---|
| **Teacher** | `User.role="teacher"`. Authors on `/teach/`. Staff, with a scoped admin. Sees and edits **only their own** Activities (`apps/accounts`). |
| **Student** | `User.role="student"`, the default. Public sign-up only creates students (`apps/accounts`). |
| **Activity** | Ordered Levels, an optional **Test** (`Level.is_test`, at most one) and a unique 6-character join code. An **Enrollment** is a student's membership (`apps/activities`). |
| **Level** | One puzzle: input tapes, expected outputs, allowed blocks, optional reference solution. JSON format: `docs/level-schema.md` (`apps/levels`). Levels unlock in order. |
| **Block** | One program node. Statements (`set`, `write`, `if`, `while`, `repeat`) stack. Values (`number`, `read`, `math`, …) fill slots. The catalog is `apps/engine/blocks.py`. Only the stack under "▶ start" runs. Loose stacks are kept in `Attempt.layout`. |
| **Input/Output conveyor belt** | How the tapes are drawn at the bottom of the game screen (`static/js/game/tapes.js`). |
| **CT_INPUT_X / CT_OUTPUT_X** | Tape names, 1-based. `read` takes inputs in order and `write` appends to outputs. A Level passes when every output equals its expected tape (same values and types). |
| **Attempt / LevelProgress** | One logged run, and the per-student/level aggregate rebuilt after each run (`apps/analytics`). |
| **HelpRequest** | Student clicks the teacher at the desk: pending → active (1:1 chat) → resolved. One open per student+activity. Messages are stored (`apps/help`, `docs/help.md`). |
| **Diagnosis** | A run, classified: `error_type` (`ErrorType`), `failing_block_id`, `step`, `concepts` (`Concept`), `details`. Built deterministically from the engine result (`error_type_for()`), never by AI (`contracts/diagnosis.py`). |
| **ErrorType / Concept** | Shared enums. ErrorType = the 6 agreed kinds plus one per engine error. Concept = SEQUENCE, LOOP, CONDITIONAL, OPERATOR, VARIABLE. `BLOCK_CONCEPTS` maps each block type (`contracts/diagnosis.py`). |
| **StudentProfile** | Per-student learning stats under a pseudonymous UUID: `ConceptStats` (attempts/successes/error counts) and `LevelStats` (attempts/time/hints_used). Fields only so far; kept `STUDENT_PROFILE_RETENTION_DAYS` (`contracts/models.py`). Not the `/accounts/profile/` page, which reads `LevelProgress`. |
| **DUM-E** | Tutor sprite (`static/js/game/dume.js`), a state machine: idle/walking/reacting/held/falling/going_to_edge/climbing/kicking/returning. He lives in a click-through overlay above the playfield (`pointer-events: none`), so blocks under him stay draggable. Only his sprite takes the pointer: click toggles his message (or skips a kick), drag moves him and he drops back to the bottom border. His words are rule-based today (`apps/tutor/summaries.py`). |

## 3. Stack and structure

- **Backend:** Django 6.1, Python 3.12+ (developed on 3.15). SQLite by default; DB via `DB_*` env.
  Optional Channels + uvicorn for help-chat WebSockets. Without them the chat polls.
- **Frontend:** Django templates + plain JS ES modules + CSS. **No build step, no framework.**
  Files: `static/js/game/` (game screen), `static/js/help/`, `static/js/teach/`, `static/css/`.
- **Execution engine:** `apps/engine/`. `interpreter.py` walks the JSON block tree, and
  `sandbox.py` runs it in a spawned subprocess with a timeout, a memory cap (Windows Job
  Object / POSIX rlimits) and an audit hook that blocks file/socket/subprocess/os/import/exec.
  Student code is **never** `exec`/`eval`'d. Python in code view goes through `ast.parse`
  (`pycode.py`) and back to blocks.

| App (`apps/`) | Owns | Key models |
|---|---|---|
| `accounts` | User + role, permissions (`permissions.py`), scoped admin mixin, teacher perms (`roles.py`), login/signup/profile | `User` |
| `activities` | Activities, join codes, enrollment, teacher UI (`teach_views.py`), `seed_demo` | `Activity`, `Enrollment` |
| `levels` | Level model, schema validator (`schema.py`), level editor, game screen, run/convert endpoints | `Level` |
| `engine` | Block catalog, program validation, interpreter, sandbox, blocks↔Python. Pure Python except `services.py` | — |
| `tutor` | DUM-E's run summaries; `ai_service.py`, the only door to an AI provider (stub) | — |
| `analytics` | `record_attempt`, unlocking, exports | `Attempt`, `LevelProgress` |
| `help` | Help requests + chat (`services.py` holds all rules), WebSocket consumer | `HelpRequest`, `ChatMessage` |
| `contracts/` (repo root, app label `contracts`) | **Shared contracts** between parallel workstreams: enums, Diagnosis, AI reply shapes (`ai.py`), profile models | `StudentProfile`, `ConceptStats`, `LevelStats` |

**A run, end to end:** `main.js` POSTs `{program, layout, view, code, elapsed_ms}` to
`levels/views.py::run`, which calls `engine/services.py::run_level`, then
`tutor/summaries.py::summarize`, then (students) `analytics/services.py::record_attempt`.
The browser replays the trace (`player.js`, `tapes.js`). On a failure, DUM-E kicks `failing_block`.

## 4. Commands

```bash
python -m venv .venv && .venv\Scripts\activate      # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                                # then set DJANGO_SECRET_KEY (required)
python manage.py migrate
python manage.py seed_demo                          # DEBUG only: teacher/teacher, student/student
python manage.py runserver                          # help chat polls (WSGI: no WebSockets)
python -m uvicorn config.asgi:application           # same app + live WebSockets
python manage.py makemigrations
python manage.py test                               # full suite (~25 s; spawns sandbox processes)
python manage.py test apps.help.tests.DuplicateTests            # one class (or .test_<name>)
python manage.py load_level <activity_id> <file.json> [--test] [--check]
python manage.py export_progress [--activity ID] [--attempts]
python manage.py rebuild_progress                   # recompute LevelProgress from Attempts
```

Lint/format: **TODO**, none configured. JS tests: **TODO**, none. The frontend is only checked in a browser.

## 5. Conventions

- **Style (as found):** 4-space indent, double quotes, type hints on service functions, short
  docstrings, comments that explain *why*. Lines up to ~120 characters. JS: ES modules, classes,
  `textContent` only (never `innerHTML` with user data).
- **Settings via python-dotenv:** read with `os.getenv`/`env_bool`/`env_list` in `config/settings.py`.
  Add every new setting to `.env.example`. Never commit `.env` or secrets.
- **Tests are required for every change.** Put them next to the app (`tests.py`, `test_*.py`).
- **Migrations are committed.** Run `makemigrations` and commit the files with the model change.
- One app per domain; `AppConfig.name` is `apps.<name>`. `apps/engine` imports no Django except
  `services.py`, because the sandbox child process runs without Django.
- **Adding a block:** `blocks.py`, `interpreter.py`, `pycode.py` (both directions + `SNIPPETS`),
  `workspace.js` (`TEMPLATES`), `docs/level-schema.md`, and a `CASES` entry in
  `apps/engine/test_pycode.py`. Blocks↔Python must round-trip. Never guess a translation:
  raise `PythonConversionError`.
- Attempts only via `record_attempt`. Level JSON only via `schema.py` (`validate_level`, `Level.spec()`).
- **Permissions** live in `accounts/permissions.py`. Teacher admins use `OwnerScopedAdminMixin`.
  Answer **404, not 403**, for objects the user may not see.
- Help: every state change calls `realtime.notify()`. Pings carry no data, only "refetch". HTTP is the source of truth.
- Student-facing errors are short and named after Python exceptions (`ZeroDivisionError`, …).

## 6. Design system

- 16-bit arcade pixel art. The purple→orange gradient goes **only** on frames and backgrounds.
  The playfield is a dark neutral.
- Pixel font only for titles, buttons and numbers. A readable font for body text, monospace for code.
- Pixel art uses integer scaling and `image-rendering: pixelated` (see `dume.js` `rescale()`).
- Respect `prefers-reduced-motion`: DUM-E stops wandering and kicks instantly.
- Never use color alone to convey meaning. Pair it with text, an icon or a shape.

## 7. AI rules (non-negotiable, global)

- **AI never grades.** Correctness is always the deterministic engine, and a Diagnosis is built
  from the engine result, never by a model.
- **Every AI call goes through `apps/tutor/ai_service.py`**, and every AI reply goes through its
  `safety_filter` before anyone sees it. Student-facing text may contain no code and no links.
- **DUM-E never gives solutions or code.**
- **The app fully works with `AI_ENABLED=False`** (the default). Every `ai_service` function
  returns a deterministic fallback, and the same fallback applies on any AI failure or timeout.
- **No personal data goes to the AI provider.** Send only the `StudentProfile.pseudonym` and
  stats (`contracts.ai.ProfileSummary`), never names, usernames, emails or user ids.
- Settings: `AI_ENABLED`, `AI_MODEL_FAST`, `AI_MODEL_SMART`, `AI_TIMEOUT` (s),
  `AI_RATE_LIMIT` (calls per student per minute), `STUDENT_PROFILE_RETENTION_DAYS`.
- Status: `ai_service` is a stub. `_ask_model` returns None, so the fallbacks are always used.
  The older `TUTOR_*` settings are unused and overlap with `AI_*`.

## 8. Parallel work rules

- Each agent works on its own branch and only modifies the paths it owns.
- Never change files in `contracts/`. If a change seems needed there, stop and report.
  Import shared types from `contracts.diagnosis` / `contracts.ai`; don't redefine them.
- `config/settings.py` and `config/urls.py` are append-only, inside marked blocks.
- Run the full test suite (`python manage.py test`) before finishing.

## Gotchas

- The sandbox uses `multiprocessing` spawn. Scripts calling `run_sandboxed` need an `if __name__ == "__main__":` guard.
- Drafts live in `localStorage` as `classtracer:{draft,code,mode}:level:<id>`. A stale draft
  comes back as `invalid_program`; it doesn't crash.
- Reordering levels parks them on temporary `order` values first: `(activity, order)` is unique among non-Test levels.
- `channels.testing` imports Daphne, which doesn't install on Python 3.15. WebSocket tests use
  the `Socket` communicator in `apps/help/tests.py`. The in-memory channel layer is
  per process, so use `CHANNEL_REDIS_URL` for several processes.
- Attempt time comes from the browser and is clamped to 0–6 h server-side. Treat it as approximate.
