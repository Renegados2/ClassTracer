"""DEBUG only: demo teachers, students, activities, and two weeks of realistic play.

- Levels come from apps/activities/demo_data.py. Each solution is Python converted to blocks
  by the engine's own converter; expected outputs come from running it; the level is then
  validated by apps/levels/schema.py like any teacher-made level.
- Simulated students play in order: realistic wrong programs (from the level's `mistakes`)
  run in the engine and are recorded through record_attempt, exactly like a real run.
  How far each student gets depends on their skill and the activity's difficulty.
- Idempotent: running it again updates users, activities and levels, and only simulates
  play for students who have no attempts in that activity yet. The original demo
  activity (docs/examples/levels) is kept.
"""

import random
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.activities import demo_data as D
from apps.activities.demo_modes import MODE_ACTIVITIES
from apps.activities.models import Activity, Enrollment
from apps.analytics.models import Attempt
from apps.analytics.services import record_attempt, refresh_progress, unlocked_level_ids
from apps.engine import blocks as B
from apps.engine import interpreter
from apps.engine.pycode import from_python
from apps.help import services as help_services
from apps.help.models import ChatMessage, HelpRequest
from apps.levels.models import Level
from apps.levels.modes import get_mode
from apps.levels.schema import load_level_file, validate_level

EXAMPLES = Path(settings.BASE_DIR) / "docs" / "examples" / "levels"
DAYS = 14  # simulated play is spread over the last two weeks

# Chance that one try is the right program, before skill: lower for harder activities.
# LATE_FIX: chance (times skill) that, after a few tries, the student works it out anyway.
BASE_SOLVE = {D.EASY: 0.55, D.MEDIUM: 0.3, D.HARD: 0.14}
MAX_TRIES = {D.EASY: 6, D.MEDIUM: 7, D.HARD: 8}
LATE_FIX = {D.EASY: 0.5, D.MEDIUM: 0.35, D.HARD: 0.15}
MINUTES_PER_TRY = {D.EASY: (0.3, 2.5), D.MEDIUM: (0.6, 4), D.HARD: (1, 7)}


class Command(BaseCommand):
    help = "DEBUG only: demo teachers, students and activities (easy to hard) with realistic play history."

    def add_arguments(self, parser):
        parser.add_argument("--seed", type=int, default=2026, help="Random seed for the simulated play (default 2026).")

    def handle(self, seed, **_):
        if not settings.DEBUG:
            raise CommandError("seed_demo only runs with DJANGO_DEBUG=True.")
        self.rng = random.Random(seed)
        self.now = timezone.now()
        with transaction.atomic():
            users = self._users()
            demo = self._original_demo(users)
            activities = [self._activity(spec, users) for spec in D.ACTIVITIES]
            mode_activities = [self._activity(spec, users) for spec in MODE_ACTIVITIES]
            played = sum(self._play(activity, spec, users) for activity, spec in zip(activities, D.ACTIVITIES))
            chats = self._help(users)

        self.stdout.write(self.style.SUCCESS("Demo data ready."))
        self.stdout.write(f"  {len(D.TEACHERS)} teachers, {len(D.STUDENTS)} students (password = username)")
        self.stdout.write(f"  {demo.title}: join code {demo.join_code}")
        for activity, spec in zip(activities, D.ACTIVITIES):
            self.stdout.write(f"  [{spec['difficulty']:<6}] {activity.title} ({activity.owner.username}): "
                              f"{activity.levels.count()} levels, {activity.enrollments.count()} students, join code {activity.join_code}")
        for activity, spec in zip(mode_activities, MODE_ACTIVITIES):
            self.stdout.write(f"  [{spec['levels'][0]['mode']}] {activity.title} ({activity.owner.username}): "
                              f"{activity.levels.count()} levels, {activity.enrollments.count()} students, join code {activity.join_code}")
        self.stdout.write(f"  {played} simulated attempts, {chats} help requests")

    # --- users and activities -------------------------------------------------------

    def _users(self):
        users = {}
        for username, first, last in D.TEACHERS:
            users[username] = self._user(username, User.Role.TEACHER, first, last)
        for username, first, last, _skill in D.STUDENTS:
            users[username] = self._user(username, User.Role.STUDENT, first, last)
        return users

    def _user(self, username, role, first, last):
        user, created = User.objects.get_or_create(username=username, defaults={"role": role})
        user.role, user.first_name, user.last_name = role, first, last
        if created:
            user.set_password(username)
        user.save()
        return user

    def _original_demo(self, users):
        """The four example levels from docs/examples/levels (kept as before)."""
        activity, _ = Activity.objects.get_or_create(owner=users["teacher"], title="Demo: tapes and loops")
        if not activity.description:
            activity.description = "Easy · The four example levels: copy, double, add pairs, and sort evens and odds."
            activity.save()
        Enrollment.objects.get_or_create(student=users["student"], activity=activity)
        files = sorted(EXAMPLES.glob("*.json"))
        for order, path in enumerate(files, start=1):
            spec = load_level_file(path)
            is_test = path == files[-1]
            self._save_level(activity, spec, 0 if is_test else order, is_test)
        return activity

    def _activity(self, spec, users):
        activity, _ = Activity.objects.get_or_create(owner=users[spec["owner"]], title=spec["title"])
        activity.description = spec["description"]
        activity.save()
        last = len(spec["levels"]) - 1
        for order, data in enumerate(spec["levels"], start=1):
            is_test = order - 1 == last
            level = self._save_level(activity, validate_level(self._level_json(data)), 0 if is_test else order, is_test)
            if data.get("mode"):
                self._apply_mode(level, data)
        for index, username in enumerate(spec["students"]):
            enrollment, created = Enrollment.objects.get_or_create(student=users[username], activity=activity)
            if created:  # joined over the first days of the two weeks
                Enrollment.objects.filter(pk=enrollment.pk).update(joined_at=self.now - timedelta(days=DAYS, hours=-index * 3))
        return activity

    def _save_level(self, activity, spec, order, is_test):
        level = Level.objects.filter(activity=activity, name=spec.name).first()
        if level is None:
            # Park on a free order first: (activity, order) is unique among non-Test levels.
            level = Level(activity=activity)
        level.order, level.is_test = (order, is_test)
        level.apply_spec(spec)
        level.full_clean()
        level.save()
        return level

    def _apply_mode(self, level, data):
        """Mode settings through the mode's own form and validator, as the level editor does."""
        mode = get_mode(data["mode"])
        spec = level.spec()
        form = mode.config_form(data=data["form"])
        if not form.is_valid():
            raise CommandError(f"{level.name} ({mode.name}): {form.errors.as_text()}")
        try:
            config = mode.config_from_form(form.cleaned_data, spec)
        except ValidationError as exc:
            raise CommandError(f"{level.name} ({mode.name}): {exc.messages}") from exc
        issues = mode.validate(config, spec)
        if issues:
            raise CommandError(f"{level.name} ({mode.name}): {'; '.join(map(str, issues))}")
        level.mode, level.mode_config = mode.name, config
        level.full_clean()
        level.save()

    def _level_json(self, data):
        """Level JSON from a Python solution: blocks via the converter, outputs via the engine."""
        n_inputs = len(data["inputs"])
        n_outputs = max(2 if "CT_OUTPUT_2" in data["solution"] else 1, 1)
        solution, _ = from_python(data["solution"], n_inputs=n_inputs, n_outputs=n_outputs)
        used = set(_block_types(solution))
        # The realistic wrong programs, and a mode's snippets, must be buildable too.
        for mistake in [*data["mistakes"], *data.get("extra", ()), data.get("form", {}).get("snippet_code", "")]:
            program, _ = from_python(mistake, n_inputs=n_inputs, n_outputs=n_outputs)
            used |= set(_block_types(program))
        result = interpreter.run(solution, data["inputs"], [[] for _ in range(n_outputs)])
        if result["error"]:
            raise CommandError(f"{data['name']}: the solution fails: {result['error']}")
        outputs = [tape["actual"] for tape in result["tapes"]["outputs"]]
        chosen = used | set(data["distractors"])
        return {
            "schema_version": 1,
            "name": data["name"],
            "description": data["description"],
            "inputs": {f"CT_INPUT_{i + 1}": tape for i, tape in enumerate(data["inputs"])},
            "expected_outputs": {f"CT_OUTPUT_{i + 1}": tape for i, tape in enumerate(outputs)},
            "blocks": [{"type": t, "label": B.BLOCKS[t].label} for t in B.BLOCKS if t in chosen],
            "solution": solution,
        }

    # --- simulated play --------------------------------------------------------------

    def _play(self, activity, spec, users):
        skills = {u: s for u, _f, _l, s in D.STUDENTS}
        levels = list(activity.levels.order_by("is_test", "order"))
        by_name = {d["name"]: d for d in spec["levels"]}
        count = 0
        for username in spec["students"]:
            student = users[username]
            if Attempt.objects.filter(student=student, level__activity=activity).exists():
                continue  # already has history here: never duplicate
            clock = self.now - timedelta(days=self.rng.uniform(DAYS - 2, DAYS - 0.5))
            touched = []
            for level in levels:
                if level.pk not in unlocked_level_ids(student, activity):
                    break
                data = by_name[level.name]
                solved, tries, clock = self._play_level(student, level, data, spec["difficulty"], skills[username], clock)
                count += tries
                touched.append(level)
                if not solved:
                    break  # stuck here: the next level stays locked
                if self.rng.random() < 0.35:  # a new session another day
                    clock += timedelta(days=self.rng.uniform(0.5, 2.5))
            for level in touched:  # recompute first/last/solved times from the backdated attempts
                refresh_progress(student, level)
        return count

    def _play_level(self, student, level, data, difficulty, skill, clock):
        rng = self.rng
        spec = level.spec()
        n_outputs = len(spec.expected_outputs)
        chance = min(0.95, BASE_SOLVE[difficulty] + (skill - 0.5) * 0.8)
        give_up_after = max(3, round(MAX_TRIES[difficulty] * (0.2 + skill * 0.6)))
        tries = 0
        while tries < give_up_after:
            tries += 1
            right = rng.random() < chance or (tries >= 3 and rng.random() < skill * LATE_FIX[difficulty])
            if right:
                source = data["solution"]
            elif tries == 1 and rng.random() < 0.12:
                source = "CT_OUTPUT_1.append(...)"  # dragged a block but left its slot empty
            else:
                source = rng.choice(data["mistakes"])
            program, _ = from_python(source, n_inputs=len(spec.inputs), n_outputs=n_outputs, allowed=spec.allowed)
            result = interpreter.run(program, spec.inputs, spec.expected_outputs, allowed=spec.allowed,
                                     limits={"max_steps": settings.ENGINE_SANDBOX["MAX_STEPS"],
                                             "max_output_items": settings.ENGINE_SANDBOX["MAX_OUTPUT_ITEMS"]})
            low, high = MINUTES_PER_TRY[difficulty]
            spent = timedelta(minutes=rng.uniform(low, high) * (1.4 - skill * 0.6))
            clock += spent
            code_view = skill > 0.7 and rng.random() < 0.3
            attempt, _progress, _unlocked = record_attempt(
                student=student, level=level, program=program, result=result,
                view="code" if code_view else "blocks", code=source if code_view else "",
                time_spent_ms=int(spent.total_seconds() * 1000),
            )
            Attempt.objects.filter(pk=attempt.pk).update(created_at=min(clock, self.now - timedelta(minutes=5)))
            if result["status"] == "passed":
                return True, tries, clock
        return False, tries, clock

    # --- help requests ----------------------------------------------------------------

    def _help(self, users):
        made = 0
        for username, title, level_name, lines in D.HELP_CHATS:
            req = self._ask(users[username], title, level_name)
            if req is None or req.messages.exists() or req.status != HelpRequest.Status.PENDING:
                continue
            teacher = req.activity.owner
            help_services.start_chat(teacher, req)
            when = self.now - timedelta(days=self.rng.uniform(1, 10))
            for i, (who, text) in enumerate(lines):
                msg = help_services.post_message(users[username] if who == "student" else teacher, req, text)
                ChatMessage.objects.filter(pk=msg.pk).update(created_at=when + timedelta(minutes=i * 1.5))
            help_services.close(teacher, req)
            HelpRequest.objects.filter(pk=req.pk).update(
                created_at=when - timedelta(minutes=3), started_at=when, resolved_at=when + timedelta(minutes=len(lines) * 1.5 + 1))
            made += 1
        for username, title, level_name in D.HELP_PENDING:
            req = self._ask(users[username], title, level_name)
            if req is not None:
                HelpRequest.objects.filter(pk=req.pk, status=HelpRequest.Status.PENDING).update(created_at=self.now - timedelta(minutes=4))
                made += 1
        return made

    def _ask(self, student, title, level_name):
        """Open (or reuse) a help request, on `level_name` if unlocked, else where they are now."""
        activity = Activity.objects.filter(title=title).first()
        if activity is None or not Enrollment.objects.filter(student=student, activity=activity).exists():
            return None
        if HelpRequest.objects.filter(student=student, activity=activity).exclude(status=HelpRequest.Status.PENDING).exists():
            return None  # this conversation was seeded before
        unlocked = unlocked_level_ids(student, activity)
        level = activity.levels.filter(name=level_name, pk__in=unlocked).first() or (
            activity.levels.filter(pk__in=unlocked).order_by("-is_test", "-order").first())
        if level is None:
            return None
        req, _created = help_services.request_help(student, level)
        return req


def _block_types(program):
    found = set()

    def walk(nodes):
        for node in nodes or []:
            found.add(node["type"])
            for child in node.get("args", {}).values():
                walk([child])
            for body in B.BLOCKS[node["type"]].bodies:
                walk(node.get(body))

    walk(program)
    return [t for t in B.BLOCKS if t in found]
