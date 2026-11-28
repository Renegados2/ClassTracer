# CLAUDE.md

Guidance for working in this repository.

## What this is

**ClassTracer** is an educational programming game. A Teacher builds Activities made of
Levels. A Student joins an Activity with a code and solves each Level by assembling
Blocks into a program that reads values from input tapes and writes values to output
tapes. DUM-E, a robot tutor, explains what happened.

## Glossary

| Term | Meaning | Where |
|---|---|---|
| **Teacher** | User with `role="teacher"`. Authors Activities and Levels on the `/teach/` pages (also staff, with a scoped admin). Sees and edits **only their own** Activities. | `apps/accounts` |
| **Student** | User with `role="student"` (default; public sign-up only creates students). Joins Activities and plays Levels. | `apps/accounts` |
| **Activity** | A Teacher's assignment: an ordered list of Levels plus an optional **Test** (a Level with `is_test=True`, at most one per Activity). Has a unique 6-character **join code**. | `apps/activities` |
| **Enrollment** | A Student's membership in an Activity, created by entering its join code. | `apps/activities` |
| **Level** | One puzzle: input tapes, expected output tapes, allowed blocks, optional reference solution. Its JSON format is in `docs/level-schema.md`. | `apps/levels` |
| **Block** | One unit of a program. Statements (`set`, `write`, `if`, `while`, `repeat`) stack; values (`number`, `read`, `math`, …) fill slots. The catalog is `apps/engine/blocks.py`. | `apps/engine` |
| **Input/Output tape** | Arrays named `CT_INPUT_1..N` / `CT_OUTPUT_1..N`. Programs `read` inputs in order and `write` outputs. A Level passes when every output tape equals its expected tape (same values, same types). | everywhere |
| **Attempt** | One run of a Student's program on a Level: program (+ typed Python in code view), result, error type, steps, try number, active time spent. The raw event log. | `apps/analytics` |
| **LevelProgress** | Per student/level aggregate of Attempts (tries, solved, tries/time to solve, error counts, ...), rebuilt after every run. `as_record()` is the flat shape for AI analysis. | `apps/analytics` |
| **Unlocking** | Levels are played in order (`order`, then the Test). The first is open; each next one opens when the previous is solved. | `apps/analytics/services.py` |
| **Code view** | The "</>" toggle: the playing area switches between blocks and editable Python. Conversion both ways is `apps/engine/pycode.py`. | `apps/engine`, `static/js/game/codeview.js` |
| **HelpRequest** | A student clicked the teacher at the desk: pending → active (1:1 chat open) → resolved. One open request per student per activity. Chat messages are stored. See `docs/help.md`. | `apps/help` |
| **DUM-E** | The AI tutor robot. A pixel-art sprite that wanders the playing area with a speech bubble (`static/js/game/dume.js`, state machine: idle/walking/reacting/going_to_edge/climbing/kicking/returning). On an error or wrong output he climbs the border and kicks the run's `failing_block` out of the program (undoable). His words are rule-based summaries (`apps/tutor/summaries.py`); an LLM-backed tutor belongs in `apps/tutor` too. | `apps/tutor`, `static/js/game/dume.js` |
| **Layout** | Blocks sit anywhere on the canvas. Only the stack snapped under "▶ start" is the program. Other ("loose") stacks are faded and never run. Saved per Attempt as `Attempt.layout`, validated by `apps/engine/program.py::validate_layout`. | `apps/engine`, `static/js/game/workspace.js` |

## Stack

- **Backend:** Django 6.1 (Python 3.12+; developed on 3.15). SQLite by default; any Django DB via env.
- **Frontend:** plain JavaScript ES modules plus Django templates. **No build step, no framework.**
  Files live in `static/js/game/*.js` and `static/css/`.
- **Program execution:** a Python tree-walking interpreter for the JSON block program
  (`apps/engine/interpreter.py`), run in a sandboxed subprocess (`apps/engine/sandbox.py`).
  Student programs are **never** passed to `exec`/`eval`. The "</>" code view converts
  Python to blocks with `ast.parse` only (`apps/engine/pycode.py`), then runs the blocks.

## Layout

```
config/            settings (python-dotenv), urls, wsgi/asgi
apps/
  accounts/        User(role), Teacher group sync, permissions.py, admin_mixins.py, login/signup, student profile
  activities/      Activity, Enrollment, join service, student path (locks), seed_demo
                   teach_views.py + teach_urls.py: teacher UI (/teach/): activities, ordering, join codes, students, export
  levels/          Level model, schema.py (loader + validator), forms.py (teacher level editor), teach_views.py,
                   game screen + run/convert endpoints, load_level command
  engine/          blocks.py (catalog), program.py (validation), interpreter.py, sandbox.py,
                   pycode.py (blocks <-> Python), services.py (Django glue)
  tutor/           DUM-E summaries of run results
  analytics/       Attempt, LevelProgress, services.py (record_attempt, unlocking), exports.py,
                   rebuild_progress / export_progress commands, templatetags (duration)
  help/            HelpRequest, ChatMessage, services.py (all rules), views (JSON), realtime.py (pings),
                   consumers.py (WebSocket /ws/help/, only with Channels)
templates/         base + per-app templates (levels/play.html = game screen, teach/ = teacher UI)
static/js/game/    main, workspace (palette + free canvas, snapping drag & drop), dume (DUM-E sprite + kick), codeview (Python editor),
                   tapes, player (trace replay), scene (teacher at the desk), api
static/js/teach/   reorder (level ordering + Test)
static/js/help/    student (game screen), teacher (dock in base.html), chat, live (WebSocket or polling), net
docs/              level-schema.md, examples/levels/*.json
```

## Conventions

- **Settings come from `.env`**, loaded by python-dotenv at the top of `config/settings.py`.
  Every new setting is read with `os.getenv` (or the `env_bool`/`env_list` helpers) and
  gets a line in `.env.example`. Never commit `.env`. `DJANGO_SECRET_KEY` is required.
- **One app per domain:** `accounts`, `activities`, `levels`, `engine`, `tutor`, `analytics`, `help`.
  Put code in the app that owns the concept (see the glossary). Apps live under `apps/`,
  so their `AppConfig.name` is `apps.<name>`.
- **`apps/engine` has no Django imports** except `services.py`. The sandbox child process
  imports `blocks`, `program` and `interpreter` without Django set up, so keep them pure Python.
- **Block types are defined once** in `apps/engine/blocks.py`. To add a block, update the
  catalog, the interpreter, `apps/engine/pycode.py` (both directions + `SNIPPETS`),
  `static/js/game/workspace.js` (`TEMPLATES`), `docs/level-schema.md`, and add a case to
  `CASES` in `apps/engine/test_pycode.py` (a test fails if any block type lacks one).
- **Blocks <-> Python must round-trip.** `from_python(to_python(p)) == p` (ignoring ids) and the
  generated code is a fixed point. Python with no block equivalent raises
  `PythonConversionError(message, line)`; never guess a translation.
- **Attempts go through `apps.analytics.services.record_attempt`**, which also refreshes
  `LevelProgress`. Don't create `Attempt` rows directly. If the aggregate ever drifts:
  `manage.py rebuild_progress`.
- **Permissions:** role checks and object rules live in `apps/accounts/permissions.py`
  (`can_edit_activity`, `can_view_activity`, `teacher_required`, …). Admin classes for
  teacher-owned data use `OwnerScopedAdminMixin` with an `owner_path`. New views must check
  ownership or enrollment. Return 404, not 403, for objects the user may not see.
- **`is_staff` follows the role** (`User.save`): teachers and superusers only. Model
  permissions for teachers are in `apps/accounts/roles.py::TEACHER_PERMISSIONS`, synced on `migrate`.
- **Level data is validated by `apps/levels/schema.py`.** Don't hand-validate level JSON
  elsewhere; call `validate_level` or `Level.spec()`.
- **Help-request rules live in `apps/help/services.py`.** Views and the consumer call it. Every
  state change calls `realtime.notify()`; pings only say "refetch", HTTP stays the source of
  truth, so polling and WebSockets share one code path. Never put data in a ping.
- **Errors shown to students are short and named after Python exceptions**
  (`ZeroDivisionError`, `NameError`, …) so they transfer to real Python.

## Engine sandbox

From the inside out:

1. **Interpreter:** walks the JSON tree. It has no file, network or builtins access. It
   enforces a step limit (`ENGINE_MAX_STEPS`), output size, integer size and text length.
2. **Child process** (`multiprocessing` spawn):
   - wall-clock timeout (`ENGINE_TIMEOUT_SECONDS`, counted after start-up);
   - memory cap (`ENGINE_MEMORY_LIMIT_MB`): Windows Job Object, or POSIX `RLIMIT_AS`/`RLIMIT_CPU`/`RLIMIT_NPROC`;
   - an audit hook that refuses `open`, `socket.*`, `subprocess.*`, `os.*`, `import`, `exec`/`compile` and similar.
3. `ENGINE_SANDBOX_ENABLED=False` runs the interpreter in-process (still step-limited). Use it
   only for tests or debugging.

Level `solution` checks (in the schema validator) run in-process because teachers author them.

## Commands

```bash
python manage.py runserver                  # help chat polls (no WebSockets under WSGI)
python -m uvicorn config.asgi:application   # same app + live WebSockets for the help chat
python manage.py test                       # full suite (spawns sandbox processes; ~25 s)
python manage.py test apps.engine           # engine + sandbox only
python manage.py makemigrations && python manage.py migrate
python manage.py seed_demo                  # DEBUG only: teacher/teacher, student/student, demo activity
python manage.py load_level <activity_id> <file.json> [--test] [--check]
python manage.py export_progress [--activity ID] [--attempts]   # JSON Lines for analysis
python manage.py rebuild_progress           # recompute LevelProgress from Attempts
```

## Gotchas

- `multiprocessing` uses spawn, so the sandbox re-imports `apps.engine.sandbox` in a
  fresh interpreter. Scripts that call `run_sandboxed` need an `if __name__ == "__main__":` guard.
- The game screen keeps the student's draft in `localStorage`: `classtracer:{draft,code,mode}:level:<id>`
  (workspace `{start, program, loose}`, code-view text, current view; a bare program array from
  older drafts still loads). The code view shows only the program, so loose blocks survive a round
  trip and get fresh ids if the converted program reuses theirs. A draft that no longer fits an edited level is
  reported by the engine as `invalid_program`; it does not crash the page.
- The `LevelInline` on the Activity admin is read-only on purpose. Levels need the full
  form because `Level.clean()` reports errors on the JSON fields.
- Reordering levels must park them on temporary `order` values first (see `teach_views.reorder`):
  `(activity, order)` is unique among non-Test levels.
- Time spent per attempt comes from the browser (active, visible-tab time since the previous
  run) and is clamped server-side to 0-6 h. Treat it as approximate.
- `channels.testing` imports Daphne, which doesn't install on Python 3.15. WebSocket tests use
  the small `Socket` communicator in `apps/help/tests.py` (built on `asgiref.testing`).
- The in-memory channel layer is per process. With several server processes set `CHANNEL_REDIS_URL`.
