# Teacher help (live chat, no AI)

A student who is stuck clicks the **teacher at the desk** on the game screen. Their teacher
gets a notification with the student's name and level, presses **Start chat**, and the two
talk 1:1. The chat opens inside the student's game screen. The teacher closes it when done.

Code: `apps/help` (models, services, views, WebSocket consumer), `static/js/help/`
(`student.js` on the game screen, `teacher.js` for the dock on every teacher page,
`chat.js` shared panel, `live.js` transport, `net.js` fetch helpers).

## Lifecycle

```
student clicks teacher ──► pending ──(teacher: Start chat)──► active ──(teacher: Close chat)──► resolved
                              │                                                        ▲
                              ├──(teacher: Dismiss)────────────────────────────────────┤
                              └──(student: Cancel request)─────────────────────────────┘
```

- **One open request per student per activity.** Clicking again while a request is pending
  or active returns the existing one (`created: false`), also from another level of the same
  activity. The database enforces it with the conditional unique constraint
  `one_open_help_request_per_student_activity`; a double-click race returns the winner.
- After a request is resolved the student can ask again (a new request).
- Students can only ask from a level they may play (enrolled, unlocked).
- Messages can only be sent while the request is **active**; at most 1000 characters.

## Permissions

| Who | Can |
|---|---|
| The student who asked | see the request and its messages, send messages while active, cancel while pending |
| The teacher who owns the activity | see it in their inbox/dock, start, send messages, close/dismiss |
| Anyone else (other teachers, other students) | nothing: every endpoint answers **404** |

Rules live in `apps/help/services.py` (`is_owner`, `can_view_request`, `requests_for_teacher`).
The admin uses `OwnerScopedAdminMixin` (`activity__owner`) and is read-only.

## Real time: WebSockets, falling back to polling

The HTTP endpoints are the source of truth. "Real time" is only a ping that says *refetch now*:

1. Every change calls `apps.help.realtime.notify()`, which (after the DB commit) sends
   `{"kind", "request_id", "status"}` to the channel groups `help.teacher.<owner id>` and
   `help.request.<id>`.
2. Browsers connect to `/ws/help/` (`apps.help.consumers.HelpConsumer`). Teachers join their
   group on connect; a page sends `{"subscribe": <request id>}` to follow one request it may see.
3. On each ping the page refetches over HTTP. A 30 s safety poll covers anything missed.
4. **Fallback:** if the socket can't connect or drops, the page polls every
   `HELP_POLL_SECONDS` (default 4). With `HELP_REALTIME=polling`, it only polls.

| Setting (`.env`) | Default | Meaning |
|---|---|---|
| `HELP_REALTIME` | `auto` | `auto`: Channels if installed, else polling. `channels` / `polling` force one. |
| `HELP_POLL_SECONDS` | `4` | Polling interval when there is no WebSocket. |
| `CHANNEL_REDIS_URL` | empty | Use Redis (`pip install channels-redis`) instead of the in-memory layer. |

How to run:

- `python manage.py runserver`: no WebSockets (WSGI), so pages poll. Fine for development.
- `uvicorn config.asgi:application`: WebSockets for HTTP and `/ws/help/` (updates in ~0.1 s).
  The in-memory channel layer only works with **one** server process; for several, set
  `CHANNEL_REDIS_URL`. (Daphne is not used: it doesn't install on Python 3.15.)

## Are chat messages stored? Yes.

`ChatMessage` rows are kept with their `HelpRequest`. Reasons:

- **Polling needs them.** Without a server-side copy a polling client (or a page reload,
  or a dropped socket) would lose messages. One store serves both transports.
- **Teachers need context.** The chat survives navigation; the student page shows the open
  chat after a reload.
- **Same as attempts.** Attempts are logged for later analysis; who asked for help, on which
  level, and how it was resolved belongs next to them.

Limits and retention:

- Visible only to the student and the owning teacher (and superusers in the admin).
- Deleted with the request, which is deleted with its activity, level or student account.
  There is no automatic expiry yet; add a cleanup command if your school requires one.
- Messages are plain text, shown with `textContent` (never as HTML).

## Endpoints (JSON, mounted at `/help/`)

| Method | URL | Who | Result |
|---|---|---|---|
| POST | `levels/<level_id>/request/` | student | `{request, created}`: 201 new, 200 existing |
| GET | `requests/<id>/` | student / owner | `{request}` with `messages` |
| POST | `requests/<id>/messages/` `{"body"}` | student / owner | 201 `{request}`; 409 if not active |
| POST | `requests/<id>/start/` | owner | pending → active |
| POST | `requests/<id>/close/` | owner | pending/active → resolved |
| POST | `requests/<id>/cancel/` | student | pending → resolved |
| GET | `inbox/` | teacher | `{requests}`: their open requests, oldest first |
