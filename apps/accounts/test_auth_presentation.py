"""The arcade redesign must not change the auth form contract or routing."""

from django.test import TestCase
from django.urls import reverse

from .models import User


class AuthPresentationTests(TestCase):
    def assert_scene(self, response):
        self.assertContains(response, 'class="auth-scene"')
        self.assertContains(response, "ClassTracer")
        self.assertContains(response, 'class="auth-card"')
        self.assertContains(response, 'class="auth-mascot"')
        self.assertContains(response, 'class="auth-tabs"')
        self.assertContains(response, 'method="post"')
        self.assertContains(response, "csrfmiddlewaretoken")
        # The old conveyor-belt scene is gone, and no external image is required.
        self.assertNotContains(response, "belt-cell")
        self.assertNotContains(response, "<img")
        # The mascot is a high-density, crisp pixel grid (not the old coarse blocks).
        html = response.content.decode()
        self.assertIn('viewBox="0 0 96 96"', html)
        self.assertGreater(html.count("<rect"), 300)

    def test_login_page_keeps_form_and_links(self):
        response = self.client.get(reverse("accounts:login"))
        self.assertEqual(response.status_code, 200)
        self.assert_scene(response)
        self.assertContains(response, 'name="username"')
        self.assertContains(response, 'name="password"')
        self.assertContains(response, 'href="' + reverse("accounts:login") + '"')
        self.assertContains(response, 'href="' + reverse("accounts:signup") + '"')
        self.assertContains(response, "Log In")

    def test_signup_page_keeps_every_field_and_links(self):
        response = self.client.get(reverse("accounts:signup"))
        self.assertEqual(response.status_code, 200)
        self.assert_scene(response)
        for name in ("username", "first_name", "last_name", "password1", "password2"):
            self.assertContains(response, 'name="' + name + '"')
        self.assertContains(response, 'href="' + reverse("accounts:login") + '"')
        self.assertContains(response, 'href="' + reverse("accounts:signup") + '"')
        self.assertContains(response, "Teachers: ask an administrator for a teacher account.")

    def test_login_errors_still_render_in_the_card(self):
        response = self.client.post(reverse("accounts:login"), {"username": "nobody", "password": "wrong"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'class="errorlist nonfield"')
        self.assertContains(response, "Please enter a correct username and password")

    def test_signup_errors_still_render_in_the_card(self):
        response = self.client.post(reverse("accounts:signup"), {
            "username": "x!", "password1": "1", "password2": "2",
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "errorlist")

    def test_successful_signup_still_creates_a_student(self):
        response = self.client.post(reverse("accounts:signup"), {
            "username": "pixelkid", "password1": "a-Long-pass-123", "password2": "a-Long-pass-123",
            "role": "teacher",  # must stay ignored: public sign-up creates students only
        })
        self.assertRedirects(response, reverse("activities:home"), fetch_redirect_response=False)
        self.assertTrue(User.objects.get(username="pixelkid").is_student)
