import json
from unittest import mock, skipUnless

from asgiref.sync import async_to_sync
from asgiref.testing import ApplicationCommunicator
from django.conf import settings
from django.db import IntegrityError, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from apps.accounts.models import User
from apps.activities.models import Activity, Enrollment
from apps.analytics.services import record_attempt
from apps.engine.interpreter import run
from apps.levels.models import Level
from apps.levels.schema import validate_level

from . import realtime, services
from .models import ChatMessage, HelpRequest

LEVEL = {"name": "L", "expected_outputs": {"CT_OUTPUT_1": [1]}, "blocks": [{"type": "write"}, {"type": "number"}]}
CHANNELS = settings.HELP_REALTIME == "channels"


def make_level(activity, order, name):
    level = Level(activity=activity, order=order)
    level.apply_spec(validate_level({**LEVEL, "name": name}))
    level.save()
    return level


def solve(student, level):
    program = [{"type": "write", "params": {"tape": 1}, "args": {"value": {"type": "number", "params": {"value": 1}}}}]
    record_attempt(student=student, level=level, program=program, result=run(program, [], [[1]]), time_spent_ms=0)


class HelpFixture:
    def setUp(self):
        self.teacher = User.objects.create_user("alice", password="pw", role=User.Role.TEACHER)
        self.other_teacher = User.objects.create_user("bob", password="pw", role=User.Role.TEACHER)
        self.student = User.objects.create_user("kid", password="pw")
        self.other_student = User.objects.create_user("kid2", password="pw")
        self.activity = Activity.objects.create(owner=self.teacher, title="Alice class")
        self.bob_activity = Activity.objects.create(owner=self.other_teacher, title="Bob class")
        self.level = make_level(self.activity, 1, "First")
        self.level2 = make_level(self.activity, 2, "Second")
        self.bob_level = make_level(self.bob_activity, 1, "Bob first")
        Enrollment.objects.create(student=self.student, activity=self.activity)
        Enrollment.objects.create(student=self.other_student, activity=self.activity)
        Enrollment.objects.create(student=self.student, activity=self.bob_activity)

    def as_user(self, user):
        self.client.force_login(user)

    def ask(self, level=None):
        return self.client.post(reverse("help:request", args=[(level or self.level).pk]))

    def post(self, name, pk, payload=None):
        return self.client.post(reverse(f"help:{name}", args=[pk]), json.dumps(payload or {}), content_type="application/json")


class RequestCreationTests(HelpFixture, TestCase):
    def test_student_click_creates_pending_request(self):
        self.as_user(self.student)
        response = self.ask()
        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertTrue(data["created"])
        req = HelpRequest.objects.get()
        self.assertEqual((req.student, req.activity, req.level, req.status), (self.student, self.activity, self.level, "pending"))
        self.assertIsNotNone(req.created_at)
        self.assertEqual(data["request"]["student"]["name"], "kid")  # no full name: the username
        self.student.first_name, self.student.last_name = "Anna", "Vidal"
        self.student.save()
        again = self.client.post(reverse("help:request", args=[self.level.pk])).json()
        self.assertEqual(again["request"]["student"]["name"], "Anna Vidal")
        self.assertEqual(data["request"]["level"]["name"], "First")

    def test_game_screen_carries_help_data_for_students_only(self):
        self.as_user(self.student)
        page = self.client.get(reverse("levels:play", args=[self.level.pk]))
        self.assertIsNone(page.context["game_data"]["help"]["current"])
        self.assertContains(page, 'id="btn-help"')
        self.ask()
        page = self.client.get(reverse("levels:play", args=[self.level.pk]))
        self.assertEqual(page.context["game_data"]["help"]["current"]["status"], "pending")

        self.as_user(self.teacher)
        page = self.client.get(reverse("levels:play", args=[self.level.pk]))
        self.assertIsNone(page.context["game_data"]["help"])
        self.assertNotContains(page, 'id="btn-help"')
        self.assertContains(page, 'id="help-dock"')

    def test_student_may_cancel_pending_request(self):
        self.as_user(self.student)
        pk = self.ask().json()["request"]["id"]
        response = self.post("cancel", pk)
        self.assertEqual(response.json()["request"]["status"], "resolved")
        self.assertEqual(HelpRequest.objects.get().resolved_by, self.student)


class DuplicateTests(HelpFixture, TestCase):
    def test_second_click_returns_the_pending_request(self):
        self.as_user(self.student)
        first = self.ask().json()["request"]["id"]
        response = self.ask()
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["created"])
        self.assertEqual(response.json()["request"]["id"], first)
        self.assertEqual(HelpRequest.objects.count(), 1)

    def test_one_open_request_per_activity_even_from_another_level(self):
        self.as_user(self.student)
        self.assertEqual(self.ask(self.level2).status_code, 403)  # locked level: can't ask from it
        first = self.ask().json()["request"]["id"]
        solve(self.student, self.level)  # unlocks level 2
        response = self.ask(self.level2)
        self.assertEqual((response.status_code, response.json()["request"]["id"]), (200, first))
        self.assertEqual(HelpRequest.objects.count(), 1)

    def test_separate_activities_get_separate_requests(self):
        self.as_user(self.student)
        self.assertEqual(self.ask().status_code, 201)
        self.assertEqual(self.ask(self.bob_level).status_code, 201)
        self.assertEqual(HelpRequest.objects.count(), 2)

    def test_active_request_is_also_returned_not_duplicated(self):
        req, _ = services.request_help(self.student, self.level)
        services.start_chat(self.teacher, req)
        again, created = services.request_help(self.student, self.level)
        self.assertFalse(created)
        self.assertEqual((again.pk, again.status), (req.pk, "active"))

    def test_new_request_allowed_after_resolution(self):
        req, _ = services.request_help(self.student, self.level)
        services.close(self.teacher, req)
        again, created = services.request_help(self.student, self.level)
        self.assertTrue(created)
        self.assertNotEqual(again.pk, req.pk)

    def test_database_rejects_a_second_open_request(self):
        HelpRequest.objects.create(student=self.student, activity=self.activity, level=self.level)
        with self.assertRaises(IntegrityError), transaction.atomic():
            HelpRequest.objects.create(student=self.student, activity=self.activity, level=self.level2)
        HelpRequest.objects.create(student=self.student, activity=self.activity, level=self.level, status="resolved")

    def test_race_on_create_returns_the_winner(self):
        winner = HelpRequest.objects.create(student=self.student, activity=self.activity, level=self.level)
        with mock.patch.object(services, "open_request_for", side_effect=[None, winner]):
            req, created = services.request_help(self.student, self.level)
        self.assertEqual((req, created), (winner, False))
        self.assertEqual(HelpRequest.objects.count(), 1)


class PermissionTests(HelpFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.req, _ = services.request_help(self.student, self.level)
        self.bob_req, _ = services.request_help(self.student, self.bob_level)

    def test_inbox_only_lists_own_activities(self):
        self.as_user(self.teacher)
        ids = [r["id"] for r in self.client.get(reverse("help:inbox")).json()["requests"]]
        self.assertEqual(ids, [self.req.pk])
        self.as_user(self.other_teacher)
        ids = [r["id"] for r in self.client.get(reverse("help:inbox")).json()["requests"]]
        self.assertEqual(ids, [self.bob_req.pk])

    def test_other_teacher_cannot_see_or_act(self):
        self.as_user(self.other_teacher)
        self.assertEqual(self.client.get(reverse("help:detail", args=[self.req.pk])).status_code, 404)
        for name in ("start", "close", "messages"):
            with self.subTest(name=name):
                self.assertEqual(self.post(name, self.req.pk, {"body": "hi"}).status_code, 404)
        self.req.refresh_from_db()
        self.assertEqual(self.req.status, "pending")

    def test_students_cannot_start_or_close_or_see_others(self):
        self.as_user(self.student)
        self.assertEqual(self.post("start", self.req.pk).status_code, 404)
        self.assertEqual(self.post("close", self.req.pk).status_code, 404)
        self.assertEqual(self.client.get(reverse("help:inbox")).status_code, 404)
        self.as_user(self.other_student)
        self.assertEqual(self.client.get(reverse("help:detail", args=[self.req.pk])).status_code, 404)
        self.assertEqual(self.post("cancel", self.req.pk).status_code, 404)
        self.assertEqual(self.post("messages", self.req.pk, {"body": "hi"}).status_code, 404)

    def test_who_may_ask(self):
        outsider = User.objects.create_user("outsider", password="pw")
        self.as_user(outsider)
        self.assertEqual(self.ask().status_code, 404)  # not enrolled: the level doesn't exist for them
        self.as_user(self.teacher)
        self.assertEqual(self.ask().status_code, 403)  # teachers don't ask for help
        self.client.logout()
        self.assertEqual(self.ask().status_code, 302)  # to the login page

    def test_admin_is_scoped_to_owner(self):
        self.as_user(self.other_teacher)
        page = self.client.get("/admin/help/helprequest/")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Bob first")
        self.assertNotContains(page, ">First<")


class ChatTests(HelpFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.req, _ = services.request_help(self.student, self.level)

    def test_full_chat(self):
        self.as_user(self.student)
        self.assertEqual(self.post("messages", self.req.pk, {"body": "help"}).status_code, 409)  # not open yet

        self.as_user(self.teacher)
        started = self.post("start", self.req.pk).json()["request"]
        self.assertEqual(started["status"], "active")
        self.assertIsNotNone(started["started_at"])
        self.assertEqual(self.post("messages", self.req.pk, {"body": "Hi! What's up?"}).status_code, 201)

        self.as_user(self.student)
        response = self.post("messages", self.req.pk, {"body": "  My loop never stops  "})
        messages = response.json()["request"]["messages"]
        self.assertEqual([(m["from"], m["body"]) for m in messages], [("teacher", "Hi! What's up?"), ("student", "My loop never stops")])
        self.assertEqual(self.post("cancel", self.req.pk).status_code, 409)  # too late: the chat is open

        self.as_user(self.teacher)
        closed = self.post("close", self.req.pk).json()["request"]
        self.assertEqual(closed["status"], "resolved")
        self.req.refresh_from_db()
        self.assertEqual(self.req.resolved_by, self.teacher)
        self.assertEqual(self.post("messages", self.req.pk, {"body": "late"}).status_code, 409)
        self.assertEqual(self.post("close", self.req.pk).status_code, 409)
        self.assertEqual(self.client.get(reverse("help:inbox")).json()["requests"], [])
        self.assertEqual(ChatMessage.objects.count(), 2)  # kept: see docs/help.md

    def test_teacher_may_dismiss_without_chatting(self):
        self.as_user(self.teacher)
        self.assertEqual(self.post("close", self.req.pk).json()["request"]["status"], "resolved")

    def test_message_validation(self):
        services.start_chat(self.teacher, self.req)
        self.as_user(self.student)
        self.assertEqual(self.post("messages", self.req.pk, {"body": "   "}).status_code, 409)
        self.assertEqual(self.post("messages", self.req.pk, {"body": "x" * 1001}).status_code, 409)
        self.assertEqual(self.post("messages", self.req.pk, {"text": "hi"}).status_code, 400)


class RealtimeTests(HelpFixture, TestCase):
    @override_settings(HELP_REALTIME="channels")
    def test_events_go_to_teacher_and_request_groups_after_commit(self):
        with mock.patch.object(realtime, "_send") as send, self.captureOnCommitCallbacks(execute=True):
            req, _ = services.request_help(self.student, self.level)
        groups, event = send.call_args.args
        self.assertEqual(groups, [f"help.teacher.{self.teacher.pk}", f"help.request.{req.pk}"])
        self.assertEqual(event, {"kind": "created", "request_id": req.pk, "status": "pending"})

    @override_settings(HELP_REALTIME="polling")
    def test_polling_mode_sends_nothing(self):
        with mock.patch.object(realtime, "_send") as send, self.captureOnCommitCallbacks(execute=True):
            services.request_help(self.student, self.level)
        send.assert_not_called()


class Socket(ApplicationCommunicator):
    """Minimal WebSocket test client. (channels.testing imports daphne, which may not be installed.)"""

    def __init__(self, user):
        from .consumers import HelpConsumer

        scope = {"type": "websocket", "path": "/ws/help/", "headers": [], "subprotocols": [], "user": user}
        super().__init__(HelpConsumer.as_asgi(), scope)

    async def connect(self):
        await self.send_input({"type": "websocket.connect"})
        message = await self.receive_output(2)
        return message["type"] == "websocket.accept", message

    async def send_json_to(self, data):
        await self.send_input({"type": "websocket.receive", "text": json.dumps(data)})

    async def receive_json_from(self):
        message = await self.receive_output(2)
        return json.loads(message["text"])

    async def disconnect(self):
        await self.send_input({"type": "websocket.disconnect", "code": 1000})
        await self.wait(1)


@skipUnless(CHANNELS, "Django Channels is not installed")
class ConsumerTests(HelpFixture, TransactionTestCase):
    def connect(self, user):
        return Socket(user)

    def test_teacher_gets_pinged_and_students_follow_only_their_requests(self):
        from channels.layers import get_channel_layer

        req, _ = services.request_help(self.student, self.level)
        layer = get_channel_layer()

        async def scenario():
            teacher = self.connect(self.teacher)
            self.assertTrue((await teacher.connect())[0])
            student = self.connect(self.student)
            await student.connect()
            await student.send_json_to({"subscribe": req.pk})
            self.assertEqual(await student.receive_json_from(), {"subscribed": req.pk})
            snoop = self.connect(self.other_student)
            await snoop.connect()
            await snoop.send_json_to({"subscribe": req.pk})
            self.assertEqual((await snoop.receive_json_from())["error"], "not found")

            event = {"kind": "started", "request_id": req.pk, "status": "active"}
            for group in (realtime.teacher_group(self.teacher.pk), realtime.request_group(req.pk)):
                await layer.group_send(group, {"type": "help.event", "event": event})
            self.assertEqual(await teacher.receive_json_from(), event)
            self.assertEqual(await student.receive_json_from(), event)
            self.assertTrue(await snoop.receive_nothing())

            other = self.connect(self.other_teacher)
            await other.connect()
            await layer.group_send(realtime.teacher_group(self.teacher.pk), {"type": "help.event", "event": event})
            self.assertTrue(await other.receive_nothing())
            for c in (teacher, student, snoop, other):
                await c.disconnect()

        async_to_sync(scenario)()

    def test_anonymous_is_refused(self):
        from django.contrib.auth.models import AnonymousUser

        async def scenario():
            communicator = self.connect(AnonymousUser())
            connected, _ = await communicator.connect()
            self.assertFalse(connected)

        async_to_sync(scenario)()
