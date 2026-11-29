from django.test import TestCase
from django.urls import reverse


class FaviconTests(TestCase):
    def test_favicon_ico_redirects_to_the_static_icon(self):
        response = self.client.get("/favicon.ico")
        self.assertEqual(response.status_code, 301)
        self.assertTrue(response["Location"].endswith("img/favicon/favicon.ico"))

    def test_pages_link_the_icons(self):
        response = self.client.get(reverse("accounts:login"))
        self.assertContains(response, 'rel="icon"')
        self.assertContains(response, 'rel="apple-touch-icon"')
        self.assertContains(response, 'rel="manifest"')
