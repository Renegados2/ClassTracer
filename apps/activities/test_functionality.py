"""Whole-app checks on the demo data: every page and link works for every role, plus the
fixes from the functionality review (dead links, unreachable features)."""

import json
import re
from collections import deque
from io import StringIO
from urllib.parse import urljoin, urlparse

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import User
from apps.activities.models import Activity, Enrollment
from apps.levels.models import Level

# Links that change data (they are POST forms anyway) or are files, not pages.
SKIP = re.compile(r"/logout/|/delete/|/join-code/|\.json$|^/static/|^/admin/(.*/(delete|history)/|logout|password_change|jsi18n|r/)")


@override_settings(DEBUG=True, AI_ENABLED=False)
class DemoDataTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", stdout=StringIO())
        cls.teacher = User.objects.get(username="teacher")
        cls.other_teacher = User.objects.get(username="lfernandez")
        cls.student = User.objects.get(username="student")

    def login(self, user):
        self.client.force_login(user)


class EveryLinkWorksTests(DemoDataTestCase):
    def crawl(self, starts, limit=400):
        """Follow every same-site link and form action (GET) from `starts`; return the broken ones."""
        seen, queue, broken = set(), deque(starts), []
        while queue and len(seen) < limit:
            url = queue.popleft()
            if url in seen:
                continue
            seen.add(url)
            response = self.client.get(url)
            if response.status_code >= 400:
                broken.append((url, response.status_code))
                continue
            if response.status_code in (301, 302):
                queue.append(response["Location"])
                continue
            if "text/html" not in response.get("Content-Type", ""):
                continue
            html = response.content.decode()
            # Links, plus the actions of GET forms (POST forms change data: not links).
            get_forms = re.findall(r'<form(?![^>]*method="post")[^>]*action="([^"#]+)"', html, re.I)
            for href in re.findall(r'href="([^"#]+)"', html) + get_forms:
                target = urlparse(urljoin(url, href.replace("&amp;", "&")))
                if target.netloc or SKIP.search(target.path) or ("/admin/" in target.path and target.query):
                    continue
                queue.append(target.path)
        return seen, broken

    def test_anonymous(self):
        seen, broken = self.crawl(["/", "/accounts/login/", "/accounts/signup/"])
        self.assertEqual(broken, [])

    def test_students(self):
        for username in ("student", "anna.vidal", "biel.navarro"):
            with self.subTest(username):
                self.login(User.objects.get(username=username))
                seen, broken = self.crawl(["/", "/accounts/profile/"])
                self.assertEqual(broken, [])
                self.assertTrue(any(u.startswith("/play/levels/") for u in seen))

    def test_teachers(self):
        for teacher in (self.teacher, self.other_teacher):
            with self.subTest(teacher.username):
                self.login(teacher)
                seen, broken = self.crawl(["/", "/teach/", "/admin/"], limit=700)
                self.assertEqual(broken, [])  # includes admin links to their students (were 403)
                self.assertTrue(any(re.match(r"/teach/levels/\d+/$", u) for u in seen))
                self.assertTrue(any(u.startswith("/ladder/teach/levels/") for u in seen))  # hint editor reachable


class FixesTests(DemoDataTestCase):
    def test_get_join_redirects_to_the_join_form(self):
        self.login(self.student)
        self.assertRedirects(self.client.get(reverse("activities:join")), reverse("activities:home"))

    def test_teachers_land_on_my_activities(self):
        self.login(User.objects.create_user("new.teacher", password="x", role=User.Role.TEACHER))
        self.assertRedirects(self.client.get(reverse("activities:home")), reverse("teach:home"))
        self.assertContains(self.client.get(reverse("teach:home")), "Create activity")

    def test_teacher_admin_shows_only_own_students(self):
        self.login(self.teacher)
        own = Enrollment.objects.filter(activity__owner=self.teacher).first().student
        foreign = User.objects.get(username="irene.castro")  # only in Laura's classes
        self.assertFalse(Enrollment.objects.filter(student=foreign, activity__owner=self.teacher).exists())
        self.assertEqual(self.client.get(reverse("admin:accounts_user_change", args=[own.pk])).status_code, 200)
        self.assertNotEqual(self.client.get(reverse("admin:accounts_user_change", args=[foreign.pk])).status_code, 200)
        listing = self.client.get(reverse("admin:accounts_user_changelist")).content.decode()
        self.assertIn(own.username, listing)
        self.assertNotIn("irene.castro", listing)
        self.assertNotIn("lfernandez", listing)

    def test_teacher_admin_is_read_only_for_users(self):
        self.login(self.teacher)
        own = Enrollment.objects.filter(activity__owner=self.teacher).first().student
        response = self.client.post(reverse("admin:accounts_user_change", args=[own.pk]), {"username": "hacked"})
        self.assertEqual(response.status_code, 403)
        own.refresh_from_db()
        self.assertNotEqual(own.username, "hacked")
        self.assertEqual(self.client.get(reverse("admin:accounts_user_add")).status_code, 403)

    def test_level_edit_links_the_hint_editor(self):
        self.login(self.teacher)
        level = Level.objects.filter(activity__owner=self.teacher).first()
        html = self.client.get(reverse("teach:level_edit", args=[level.pk])).content.decode()
        self.assertIn(reverse("help_ladder:edit_hint", args=[level.pk]), html)
        self.assertEqual(self.client.get(reverse("help_ladder:edit_hint", args=[level.pk])).status_code, 200)

    def test_teacher_can_delete_a_level(self):
        self.login(self.teacher)
        level = Level.objects.filter(activity__owner=self.teacher, is_test=False).first()
        response = self.client.post(reverse("teach:level_delete", args=[level.pk]))
        self.assertRedirects(response, reverse("teach:activity", args=[level.activity_id]))
        self.assertFalse(Level.objects.filter(pk=level.pk).exists())
        other = Level.objects.filter(activity__owner=self.other_teacher).first()
        self.assertEqual(self.client.post(reverse("teach:level_delete", args=[other.pk])).status_code, 404)

    def test_logout(self):
        self.login(self.student)
        self.client.post(reverse("accounts:logout"))
        self.assertNotIn("_auth_user_id", self.client.session)


class PracticeOnTheGameScreenTests(DemoDataTestCase):
    """Practice rounds and stars had endpoints but no UI; the game screen now uses them."""

    def setUp(self):
        self.activity = Activity.objects.get(title="Getting started: moving values")
        self.level = self.activity.levels.get(name="First delivery")
        self.kid = User.objects.create_user("practice.kid", password="x", first_name="Quim", last_name="Puig")
        Enrollment.objects.create(student=self.kid, activity=self.activity)

    def game_data(self):
        html = self.client.get(reverse("levels:play", args=[self.level.pk])).content.decode()
        return json.loads(re.search(r'<script id="game-data" type="application/json">(.*?)</script>', html, re.S).group(1))

    def run_program(self, n_writes):
        read = {"id": "r", "type": "read", "params": {"tape": 1}}
        program = [{"id": f"w{i}", "type": "write", "params": {"tape": 1}, "args": {"value": {**read, "id": f"r{i}"}}}
                   for i in range(n_writes)]
        response = self.client.post(reverse("levels:run", args=[self.level.pk]), json.dumps({"program": program}),
                                    content_type="application/json")
        return program, response.json()

    def test_students_get_the_practice_urls_teachers_do_not(self):
        self.login(self.kid)
        urls = self.game_data()["practice"]
        self.assertEqual(urls["offer"], reverse("practice:offer", args=[self.level.pk]))
        self.assertEqual(urls["review"], reverse("practice:review", args=[self.level.pk]))
        self.assertIn('id="practice"', self.client.get(reverse("levels:play", args=[self.level.pk])).content.decode())
        self.login(self.teacher)
        self.assertIsNone(self.game_data()["practice"])

    def test_offer_round_run_and_stars(self):
        self.login(self.kid)
        urls = self.game_data()["practice"]
        self.assertFalse(self.client.get(urls["offer"]).json()["offer"])
        for _ in range(3):  # the same mistake: one value short
            self.run_program(2)
        offer = self.client.get(urls["offer"]).json()
        self.assertTrue(offer["offer"])
        round_ = self.client.post(urls["start"], json.dumps({"concept": offer["concept"]}), content_type="application/json")
        self.assertEqual(round_.status_code, 201)
        round_ = round_.json()
        program, _ = self.run_program(3)
        result = self.client.post(round_["run_url"], json.dumps({"program": program}), content_type="application/json").json()
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["stars"]["max"], 3)
        self.assertIn("text", result["review"])
        review = self.client.get(urls["review"]).json()  # the real level was passed too
        self.assertGreaterEqual(review["stars"]["count"], 1)
        self.assertEqual(len(review["comparison"]), 2)


class HiddenMeansHiddenTests(TestCase):
    def test_hidden_attribute_beats_component_display_rules(self):
        """.chat and .help-ladder set display:flex, which showed empty panels on every game screen."""
        from django.conf import settings

        css = (settings.BASE_DIR / "static" / "css" / "main.css").read_text(encoding="utf-8")
        self.assertIn("[hidden] { display: none !important; }", css)
