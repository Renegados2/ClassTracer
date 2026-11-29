import importlib.util
from datetime import timedelta
from unittest import mock, skipUnless

from asgiref.sync import async_to_sync
from django.test import SimpleTestCase, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.activities.models import Activity, Enrollment
from apps.help import services as help_services
from apps.levels.models import Level
from contracts.diagnosis import Concept, ErrorType
from contracts.models import ConceptStats, StudentProfile

from . import realtime, services
from .grouping import ConceptRow, Difficulty, bucket_name, difficulty, group_students
from .models import Announcement, ClassGroup, GroupMember
from .services import ClassroomError

CHANNELS = importlib.util.find_spec("channels") is not None


class GroupingTests(SimpleTestCase):
    def test_stuck_concept_is_the_worst_one_with_enough_runs(self):
        rows = [
            ConceptRow("loop", 10, 3, {"infinite_loop": 5, "empty_tape": 2}),  # 70% failed
            ConceptRow("operator", 4, 1, {"division_by_zero": 3}),  # 75% failed
            ConceptRow("variable", 2, 0, {"undefined_variable": 2}),  # too few runs
        ]
        d = difficulty(rows)
        self.assertEqual((d.stuck_concept, d.top_error, d.failure_rate), (Concept.OPERATOR, ErrorType.DIVISION_BY_ZERO, 0.75))
        self.assertEqual(d.bucket, "stuck:operator")

    def test_ties_are_deterministic(self):
        rows = [ConceptRow("variable", 4, 2, {"undefined_variable": 2}), ConceptRow("loop", 4, 2, {"infinite_loop": 1, "empty_tape": 1})]
        d = difficulty(rows)
        self.assertEqual(d.stuck_concept, Concept.LOOP)  # same rate and failures: Concept order
        self.assertEqual(d.top_error, ErrorType.INFINITE_LOOP)  # same count: ErrorType order
        self.assertEqual(difficulty(list(reversed(rows))), d)

    def test_on_track_and_not_started(self):
        self.assertEqual(difficulty([ConceptRow("loop", 10, 8, {"infinite_loop": 2})]).bucket, "on_track")
        self.assertEqual(difficulty([]).bucket, "not_started")
        self.assertEqual(difficulty([ConceptRow("bogus", 9, 0, {})]).bucket, "on_track")

    def test_group_students_order_and_names(self):
        stuck = lambda c: Difficulty(c, None, 5, 0.8)  # noqa: E731
        groups = group_students({3: Difficulty(None, None, 0, 0), 1: stuck(Concept.VARIABLE), 2: stuck(Concept.LOOP), 4: stuck(Concept.LOOP), 5: Difficulty(None, None, 4, 0)})
        self.assertEqual(groups, [("stuck:loop", [2, 4]), ("stuck:variable", [1]), ("on_track", [5]), ("not_started", [3])])
        self.assertEqual([bucket_name(b) for b, _ in groups], ["Stuck on loops", "Stuck on variables", "On track", "Not started yet"])


class Fixture(TestCase):
    def setUp(self):
        self.teacher = User.objects.create_user("t", password="pw", role=User.Role.TEACHER)
        self.other_teacher = User.objects.create_user("t2", password="pw", role=User.Role.TEACHER)
        self.activity = Activity.objects.create(owner=self.teacher, title="A")
        self.level = Level.objects.create(activity=self.activity, name="L", order=1, inputs={}, expected_outputs={"CT_OUTPUT_1": [1]},
                                          available_blocks=[{"type": "write"}, {"type": "number"}])
        self.students = {}
        for name in ("ana", "ben", "cai", "dee"):
            self.students[name] = User.objects.create_user(name, password="pw")
            Enrollment.objects.create(activity=self.activity, student=self.students[name])
        self.outsider = User.objects.create_user("zed", password="pw")

    def stats(self, name, concept, attempts, successes, errors=None):
        profile, _ = StudentProfile.objects.get_or_create(student=self.students[name])
        ConceptStats.objects.create(profile=profile, concept=concept, attempts=attempts, successes=successes, error_counts=errors or {})


class SuggestGroupsTests(Fixture):
    def test_suggest_from_profiles_and_replace(self):
        self.stats("ana", "loop", 6, 1, {"infinite_loop": 4, "empty_tape": 1})
        self.stats("ben", "loop", 5, 2, {"empty_tape": 3})
        self.stats("cai", "loop", 6, 6)
        groups = services.suggest_groups(self.activity)
        members = {g.name: sorted(m.student.username for m in g.members.all()) for g in groups}
        self.assertEqual(members, {"Stuck on loops": ["ana", "ben"], "On track": ["cai"], "Not started yet": ["dee"]})
        self.assertEqual(groups[0].key, "stuck:loop")

        diffs = services.class_difficulties(self.activity)
        self.assertEqual(diffs[self.students["ana"].pk].top_error, ErrorType.INFINITE_LOOP)
        self.assertEqual(diffs[self.students["ben"].pk].top_error, ErrorType.EMPTY_TAPE)

        old = Announcement.objects.create(activity=self.activity, author=self.teacher, body="hi", to_group=True, group=groups[0], group_name=groups[0].name)
        services.suggest_groups(self.activity)  # replaces the groups
        self.assertEqual(ClassGroup.objects.filter(activity=self.activity).count(), 3)
        old.refresh_from_db()
        self.assertIsNone(old.group)  # kept, but reaches nobody now
        self.assertTrue(old.to_group)

    def test_teacher_adjusts_groups(self):
        group = services.create_group(self.activity, "  Table   one ")
        self.assertEqual(group.name, "Table one")
        with self.assertRaises(ClassroomError):
            services.create_group(self.activity, "Table one")
        with self.assertRaises(ClassroomError):
            services.rename_group(group, "")
        services.rename_group(group, "Front row")
        services.move_student(self.activity, self.students["ana"].pk, group)
        second = services.create_group(self.activity, "Back row")
        services.move_student(self.activity, self.students["ana"].pk, second)  # moving keeps one group per student
        self.assertEqual(list(GroupMember.objects.filter(student=self.students["ana"]).values_list("group__name", flat=True)), ["Back row"])
        services.move_student(self.activity, self.students["ana"].pk, None)
        self.assertFalse(GroupMember.objects.filter(student=self.students["ana"]).exists())
        with self.assertRaises(ClassroomError):
            services.move_student(self.activity, self.outsider.pk, group)
        foreign = ClassGroup.objects.create(activity=Activity.objects.create(owner=self.teacher, title="B"), name="X")
        with self.assertRaises(ClassroomError):
            services.move_student(self.activity, self.students["ana"].pk, foreign)


@override_settings(CLASSROOM_ANNOUNCEMENT_HOURS=12)
class AnnouncementTests(Fixture):
    def feed(self, user):
        self.client.force_login(user)
        return self.client.get(reverse("classroom:feed", args=[self.activity.pk]))

    def bodies(self, user):
        return [a["body"] for a in self.feed(user).json()["announcements"]]

    def test_delivery_to_class_and_group(self):
        group = services.create_group(self.activity, "Loops")
        services.move_student(self.activity, self.students["ana"].pk, group)
        services.post_announcement(self.teacher, self.activity, "Hello class")
        services.post_announcement(self.teacher, self.activity, "Loops: check your condition", group)

        self.assertEqual(self.bodies(self.students["ana"]), ["Loops: check your condition", "Hello class"])
        self.assertEqual(self.bodies(self.students["ben"]), ["Hello class"])
        self.assertEqual(len(self.bodies(self.teacher)), 2)  # the owner sees everything
        item = self.feed(self.students["ana"]).json()["announcements"][0]
        self.assertEqual((item["audience"], item["group"], item["author"]), ("group", "Loops", "t"))

        services.move_student(self.activity, self.students["ana"].pk, None)  # left the group
        self.assertEqual(self.bodies(self.students["ana"]), ["Hello class"])

    def test_old_and_other_activity_announcements_are_hidden(self):
        old = services.post_announcement(self.teacher, self.activity, "Yesterday")
        Announcement.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(hours=13))
        other = Activity.objects.create(owner=self.teacher, title="B")
        services.post_announcement(self.teacher, other, "Other class")
        self.assertEqual(self.bodies(self.students["ben"]), [])

    def test_validation(self):
        for body in ("", "   ", "x" * (Announcement.MAX_LENGTH + 1)):
            with self.subTest(body=body[:5]), self.assertRaises(ClassroomError):
                services.post_announcement(self.teacher, self.activity, body)
        foreign = ClassGroup.objects.create(activity=Activity.objects.create(owner=self.teacher, title="B"), name="X")
        with self.assertRaises(ClassroomError):
            services.post_announcement(self.teacher, self.activity, "hi", foreign)

    @override_settings(HELP_REALTIME="channels")
    def test_ping_goes_to_the_activity_after_commit_without_the_text(self):
        with mock.patch("apps.help.realtime._send") as send, self.captureOnCommitCallbacks(execute=True):
            services.post_announcement(self.teacher, self.activity, "Secret text")
        send.assert_called_once_with([realtime.activity_group(self.activity.pk)], {"kind": "announcement", "activity_id": self.activity.pk})

    @override_settings(HELP_REALTIME="polling")
    def test_no_ping_when_polling(self):
        with mock.patch("apps.help.realtime._send") as send, self.captureOnCommitCallbacks(execute=True):
            services.post_announcement(self.teacher, self.activity, "hi")
        send.assert_not_called()

    def test_teacher_form_sends_and_removes(self):
        group = services.create_group(self.activity, "G")
        self.client.force_login(self.teacher)
        self.client.post(reverse("classroom:announce", args=[self.activity.pk]), {"body": "To G", "group": group.pk})
        self.client.post(reverse("classroom:announce", args=[self.activity.pk]), {"body": "To all", "group": ""})
        a = Announcement.objects.get(body="To G")
        self.assertEqual((a.to_group, a.group, a.group_name), (True, group, "G"))
        self.assertFalse(Announcement.objects.get(body="To all").to_group)
        self.client.post(reverse("classroom:announcement_delete", args=[self.activity.pk, a.pk]))
        self.assertFalse(Announcement.objects.filter(pk=a.pk).exists())

    def test_banner_on_students_game_screen(self):
        self.client.force_login(self.students["ana"])
        page = self.client.get(reverse("levels:play", args=[self.level.pk]))
        self.assertContains(page, 'id="class-banner"')
        self.assertContains(page, reverse("classroom:feed", args=[self.activity.pk]))


class PermissionTests(Fixture):
    def teacher_urls(self, activity, group, announcement, help_request):
        a = activity.pk
        return {
            "get": [reverse("classroom:tools", args=[a]), reverse("classroom:help_history", args=[a]), reverse("classroom:help_chat", args=[a, help_request.pk])],
            "post": [
                reverse("classroom:suggest", args=[a]), reverse("classroom:group_create", args=[a]),
                reverse("classroom:group_rename", args=[a, group.pk]), reverse("classroom:group_delete", args=[a, group.pk]),
                reverse("classroom:member_move", args=[a]), reverse("classroom:announce", args=[a]),
                reverse("classroom:announcement_delete", args=[a, announcement.pk]),
            ],
        }

    def setUp(self):
        super().setUp()
        self.group = services.create_group(self.activity, "G")
        self.announcement = services.post_announcement(self.teacher, self.activity, "hi")
        self.help_request, _ = help_services.request_help(self.students["ana"], self.level)
        self.urls = self.teacher_urls(self.activity, self.group, self.announcement, self.help_request)

    def test_owner_has_access(self):
        self.client.force_login(self.teacher)
        for url in self.urls["get"]:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_other_teacher_and_students_get_404(self):
        for user in (self.other_teacher, self.students["ana"], self.outsider):
            self.client.force_login(user)
            for url in self.urls["get"]:
                with self.subTest(user=user.username, url=url):
                    self.assertEqual(self.client.get(url).status_code, 404)
            for url in self.urls["post"]:
                with self.subTest(user=user.username, url=url):
                    self.assertEqual(self.client.post(url, {"name": "x", "body": "x", "student": self.students["ben"].pk}).status_code, 404)
        self.assertTrue(ClassGroup.objects.filter(pk=self.group.pk, name="G").exists())
        self.assertEqual(Announcement.objects.count(), 1)

    def test_anonymous_redirects_to_login(self):
        response = self.client.get(self.urls["get"][0])
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("accounts:login"), response["Location"])

    def test_feed_needs_enrollment(self):
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(reverse("classroom:feed", args=[self.activity.pk])).status_code, 404)
        self.client.force_login(self.other_teacher)
        self.assertEqual(self.client.get(reverse("classroom:feed", args=[self.activity.pk])).status_code, 404)

    def test_objects_of_another_activity_are_404(self):
        other = Activity.objects.create(owner=self.teacher, title="B")
        foreign_group = ClassGroup.objects.create(activity=other, name="X")
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.post(reverse("classroom:group_rename", args=[self.activity.pk, foreign_group.pk]), {"name": "Y"}).status_code, 404)
        self.assertEqual(self.client.post(reverse("classroom:announce", args=[self.activity.pk]), {"body": "x", "group": foreign_group.pk}).status_code, 404)
        self.assertEqual(self.client.get(reverse("classroom:help_chat", args=[other.pk, self.help_request.pk])).status_code, 404)

    def test_may_follow_activity(self):
        self.assertTrue(realtime.may_follow_activity(self.students["ana"], self.activity.pk))
        self.assertTrue(realtime.may_follow_activity(self.teacher, self.activity.pk))
        self.assertFalse(realtime.may_follow_activity(self.outsider, self.activity.pk))
        self.assertFalse(realtime.may_follow_activity(self.students["ana"], 999999))


class HelpHistoryTests(Fixture):
    def test_teacher_reads_past_chats(self):
        ana, ben = self.students["ana"], self.students["ben"]
        req, _ = help_services.request_help(ana, self.level)
        help_services.start_chat(self.teacher, req)
        help_services.post_message(ana, req, "My loop never stops")
        help_services.post_message(self.teacher, req, "What changes each time?")
        help_services.close(self.teacher, req)
        other, _ = help_services.request_help(ben, self.level)

        self.client.force_login(self.teacher)
        listing = self.client.get(reverse("classroom:help_history", args=[self.activity.pk]))
        self.assertEqual([r.pk for r in listing.context["requests"]], [other.pk, req.pk])
        self.assertEqual(listing.context["requests"][1].message_count, 2)
        only_ana = self.client.get(reverse("classroom:help_history", args=[self.activity.pk]), {"student": ana.pk})
        self.assertEqual([r.pk for r in only_ana.context["requests"]], [req.pk])

        chat = self.client.get(reverse("classroom:help_chat", args=[self.activity.pk, req.pk]))
        self.assertContains(chat, "My loop never stops")
        self.assertContains(chat, "What changes each time?")
        self.assertContains(chat, "Resolved")


@skipUnless(CHANNELS, "Django Channels is not installed")
@override_settings(HELP_REALTIME="channels", CHANNEL_LAYERS={"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}})
class ConsumerTests(TransactionTestCase):
    def test_students_follow_their_activity_and_get_pings(self):
        from apps.help.tests import Socket

        teacher = User.objects.create_user("t", password="pw", role=User.Role.TEACHER)
        activity = Activity.objects.create(owner=teacher, title="A")
        student = User.objects.create_user("s", password="pw")
        outsider = User.objects.create_user("o", password="pw")
        Enrollment.objects.create(activity=activity, student=student)

        async def scenario():
            sock = Socket(student)
            self.assertTrue((await sock.connect())[0])
            await sock.send_json_to({"announcements": activity.pk})
            self.assertEqual(await sock.receive_json_from(), {"announcements": activity.pk})
            from channels.layers import get_channel_layer

            await get_channel_layer().group_send(realtime.activity_group(activity.pk), {"type": "help.event", "event": {"kind": "announcement", "activity_id": activity.pk}})
            self.assertEqual(await sock.receive_json_from(), {"kind": "announcement", "activity_id": activity.pk})
            await sock.disconnect()

            stranger = Socket(outsider)
            self.assertTrue((await stranger.connect())[0])
            await stranger.send_json_to({"announcements": activity.pk})
            self.assertEqual(await stranger.receive_json_from(), {"error": "not found", "activity_id": activity.pk})
            await stranger.disconnect()

        async_to_sync(scenario)()
