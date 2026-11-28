from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import User

from .models import JOIN_CODE_ALPHABET, JOIN_CODE_LENGTH, Activity, Enrollment
from .services import join_activity


class ActivityTests(TestCase):
    def setUp(self):
        self.teacher = User.objects.create_user("t", password="pw", role=User.Role.TEACHER)
        self.student = User.objects.create_user("s", password="pw")

    def test_join_code_is_generated_and_unique(self):
        codes = {Activity.objects.create(owner=self.teacher, title=f"A{i}").join_code for i in range(25)}
        self.assertEqual(len(codes), 25)
        for code in codes:
            self.assertEqual(len(code), JOIN_CODE_LENGTH)
            self.assertTrue(set(code) <= set(JOIN_CODE_ALPHABET))

    def test_join_code_is_stable(self):
        activity = Activity.objects.create(owner=self.teacher, title="A")
        code = activity.join_code
        activity.title = "B"
        activity.save()
        self.assertEqual(Activity.objects.get(pk=activity.pk).join_code, code)

    def test_only_teachers_own_activities(self):
        with self.assertRaises(ValidationError):
            Activity(owner=self.student, title="nope").full_clean()


class JoinTests(TestCase):
    def setUp(self):
        self.teacher = User.objects.create_user("t", password="pw", role=User.Role.TEACHER)
        self.student = User.objects.create_user("s", password="pw")
        self.activity = Activity.objects.create(owner=self.teacher, title="A")

    def test_join_is_case_and_space_insensitive(self):
        code = self.activity.join_code
        enrollment, created = join_activity(self.student, f"  {code[:3].lower()} {code[3:]} ")
        self.assertTrue(created)
        self.assertEqual(enrollment.activity, self.activity)
        _, created_again = join_activity(self.student, code)
        self.assertFalse(created_again)
        self.assertEqual(Enrollment.objects.count(), 1)

    def test_wrong_code(self):
        with self.assertRaisesMessage(ValidationError, "No activity uses that join code"):
            join_activity(self.student, "ZZZZZZ")

    def test_teacher_cannot_join(self):
        with self.assertRaises(ValidationError):
            join_activity(self.teacher, self.activity.join_code)

    def test_join_view(self):
        self.client.force_login(self.student)
        response = self.client.post(reverse("activities:join"), {"code": self.activity.join_code})
        self.assertRedirects(response, reverse("activities:detail", args=[self.activity.pk]))
        self.assertContains(self.client.get(reverse("activities:home")), "A")

    def test_detail_requires_enrollment(self):
        self.client.force_login(self.student)
        url = reverse("activities:detail", args=[self.activity.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        Enrollment.objects.create(student=self.student, activity=self.activity)
        self.assertEqual(self.client.get(url).status_code, 200)
