import json

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.templatetags.static import static
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.accounts.permissions import can_edit_activity, can_view_activity
from apps.analytics.services import is_unlocked, next_level, play_sequence, record_attempt, unlocked_level_ids
from apps.engine.blocks import catalog_as_dict
from apps.engine.program import Issue, validate_layout
from apps.engine.pycode import SNIPPETS, PythonConversionError, from_python, to_python
from apps.help import services as help_services
from apps.tutor.summaries import summarize

from .models import Level
from .modes import DEFAULT, is_registered
from .schema import LevelSchemaError

MAX_PROGRAM_BYTES = 200_000


def _get_playable_level(request, pk) -> Level:
    level = get_object_or_404(Level.objects.select_related("activity"), pk=pk)
    if not can_view_activity(request.user, level.activity):
        raise Http404  # don't reveal levels of activities the user can't see
    return level


def _help_data(user, level):
    """What the game screen needs for "click the teacher for help" (students only)."""
    if not user.is_student:
        return None
    current = help_services.open_request_for(user, level.activity)
    return {
        "request_url": reverse("help:request", args=[level.pk]),
        "current": help_services.serialize(current) if current else None,
        "realtime": settings.HELP_REALTIME,
        "ws_path": "/ws/help/",
        "poll_seconds": settings.HELP_POLL_SECONDS,
    }


def _neighbours(level: Level):
    sequence = play_sequence(level.activity)
    ids = [lvl.pk for lvl in sequence]
    i = ids.index(level.pk)
    previous = sequence[i - 1] if i > 0 else None
    following = sequence[i + 1] if i + 1 < len(sequence) else None
    return previous, following


def _practice_urls(user, level) -> dict | None:
    """Practice rounds and stars (apps/practice) are for students, who record attempts.

    They re-run a block program on new tapes, so only the default mode has them."""
    if not user.is_student or level.mode != DEFAULT:
        return None
    return {
        "offer": reverse("practice:offer", args=[level.pk]),
        "start": reverse("practice:start", args=[level.pk]),
        "review": reverse("practice:review", args=[level.pk]),
    }


def _mode_data(level, spec) -> dict:
    """The mode part of the game data. Never includes answers (Mode.public_config)."""
    mode = level.get_mode()
    return {
        "name": mode.name,
        "label": mode.label,
        "ui": static(f"js/game/{mode.ui}") if mode.ui else None,
        "config": mode.public_config(level.mode_config, spec),
        "snippet": mode.snippet(level.mode_config, spec),
    }


def _broken_mode_issue(level, spec) -> str | None:
    """Why the level's mode can't be played (unknown mode, or a config that no longer fits)."""
    if not is_registered(level.mode):
        return f"mode: “{level.mode}” is not available yet"
    issues = level.get_mode().validate(level.mode_config, spec)
    return "; ".join(f"mode_config.{issue}" for issue in issues) or None


@login_required
def play(request, pk):
    level = _get_playable_level(request, pk)
    if not is_unlocked(request.user, level):
        messages.info(request, "Solve the previous level first to unlock this one.")
        return redirect("activities:detail", pk=level.activity_id)
    try:
        spec = level.spec()
        broken = _broken_mode_issue(level, spec)
        if broken:
            raise LevelSchemaError([Issue("", broken)], level.name)
    except LevelSchemaError as exc:
        return render(
            request,
            "levels/broken.html",
            {"level": level, "error": exc, "can_edit": can_edit_activity(request.user, level.activity)},
            status=503,
        )
    previous, following = _neighbours(level)
    next_unlocked = following is not None and (
        not request.user.is_student or following.pk in unlocked_level_ids(request.user, level.activity)
    )
    game_data = {
        "level_id": level.pk,
        "name": spec.name,
        "description": spec.description,
        "inputs": spec.inputs,
        "expected_outputs": spec.expected_outputs,
        "blocks": [block.to_dict() for block in spec.blocks],
        "catalog": catalog_as_dict(),
        "run_url": reverse("levels:run", args=[level.pk]),
        "convert_url": reverse("levels:convert", args=[level.pk]),
        "snippets": SNIPPETS,
        "records_attempts": request.user.is_student,
        "help": _help_data(request.user, level),
        "practice": _practice_urls(request.user, level),
        "mode": _mode_data(level, spec),
    }
    return render(
        request,
        "levels/play.html",
        {"level": level, "game_data": game_data, "previous": previous, "next": following, "next_unlocked": next_unlocked},
    )


@require_POST
@login_required
def run(request, pk):
    level = _get_playable_level(request, pk)
    if not is_unlocked(request.user, level):
        return JsonResponse({"detail": "This level is still locked."}, status=403)
    if len(request.body) > MAX_PROGRAM_BYTES:
        return JsonResponse({"detail": "Program is too large."}, status=413)
    data = _json_body(request)
    if data is None or "program" not in data:
        return JsonResponse({"detail": 'Send JSON like {"program": [...]}.'}, status=400)
    # Where blocks sit on the canvas; loose blocks are stored, never run. A layout we can't
    # store (malformed, or too many loose blocks) must not stop the program from running.
    layout = data.get("layout")
    if layout is not None and validate_layout(layout):
        layout = None
    try:
        spec = level.spec()
        if _broken_mode_issue(level, spec):
            raise LevelSchemaError([])
    except LevelSchemaError:
        return JsonResponse({"detail": "This level is not configured correctly."}, status=503)

    # The default mode runs the student's program on the engine, as before. Other modes judge
    # their own submission, but return an engine-shaped result, so the Attempt, its Diagnosis,
    # the StudentProfile and the help ladder treat it like any other run.
    result, program, tutor = level.get_mode().evaluate(level.mode_config, spec, data)
    tutor = tutor or summarize(result)
    if level.mode != DEFAULT:
        layout = None  # where the student put blocks isn't part of a mode's answer
    payload = {**result, "tutor": tutor}
    if request.user.is_student:
        code = data.get("code") if isinstance(data.get("code"), str) else ""
        elapsed = data.get("elapsed_ms")
        _, progress, newly_unlocked = record_attempt(
            student=request.user,
            level=level,
            program=program,
            layout=layout,
            result=result,
            view=data.get("view", "blocks"),
            code=code[:20_000],
            time_spent_ms=elapsed if isinstance(elapsed, (int, float)) and not isinstance(elapsed, bool) else 0,
        )
        following = next_level(level)
        payload["progress"] = {
            "tries": progress.tries,
            "solved": progress.solved,
            "next_url": reverse("levels:play", args=[following.pk]) if following and progress.solved else None,
            "just_unlocked": bool(following and following.pk in newly_unlocked),
        }
    return JsonResponse(payload)


def _json_body(request):
    if len(request.body) > MAX_PROGRAM_BYTES:
        return None
    try:
        data = json.loads(request.body)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


@require_POST
@login_required
def convert(request, pk):
    """Switch the playing area between block view and Python code view.

    {"to": "python", "program": [...]} -> {"code": str, "lines": {block_id: line}}
    {"to": "blocks", "code": str}      -> {"program": [...], "lines": {...}}
                                          or 422 {"error": {"message", "line"}}
    """
    level = _get_playable_level(request, pk)
    data = _json_body(request)
    if data is None:
        return JsonResponse({"detail": "Send a JSON object."}, status=400)
    try:
        spec = level.spec()
    except LevelSchemaError:
        return JsonResponse({"detail": "This level is not configured correctly."}, status=503)

    if data.get("to") == "python":
        program = data.get("program")
        if not isinstance(program, list):
            return JsonResponse({"detail": "program must be a list"}, status=400)
        try:
            code, lines = to_python(program, spec.inputs, len(spec.expected_outputs))
        except (KeyError, TypeError, ValueError, AttributeError):
            return JsonResponse({"detail": "The block program is malformed."}, status=400)
        return JsonResponse({"code": code, "lines": lines})

    if data.get("to") == "blocks":
        code = data.get("code")
        if not isinstance(code, str):
            return JsonResponse({"detail": "code must be a string"}, status=400)
        try:
            program, lines = from_python(
                code,
                n_inputs=len(spec.inputs),
                n_outputs=len(spec.expected_outputs),
                allowed=spec.allowed,
                labels={block.type: block.label for block in spec.blocks},
            )
        except PythonConversionError as exc:
            return JsonResponse({"error": {"message": exc.message, "line": exc.line}}, status=422)
        return JsonResponse({"program": program, "lines": lines})

    return JsonResponse({"detail": 'Set "to" to "python" or "blocks".'}, status=400)
