from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from apps.activities.models import Activity
from apps.levels.models import Level
from apps.levels.schema import validate_level

from .models import User
from .permissions import can_edit_activity

LEVEL = {
    "name": "Say 1",
    "expected_outputs": {"CT_OUTPUT_1": [1]},
    "blocks": [{"type": "write"}, {"type": "number"}],
}


class RoleTests(TestCase):
    def test_teacher_is_staff_and_in_teacher_group(self):
        teacher = User.objects.create_user("t", password="pw", role=User.Role.TEACHER)
        self.assertTrue(teacher.is_staff)
        self.assertTrue(teacher.groups.filter(name="Teacher").exists())
        self.assertTrue(teacher.has_perm("activities.change_activity"))
        self.assertFalse(teacher.has_perm("accounts.change_user"))

    def test_student_has_no_admin_access(self):
        student = User.objects.create_user("s", password="pw")
        self.assertTrue(student.is_student)
        self.assertFalse(student.is_staff)
        self.assertFalse(student.has_perm("activities.change_activity"))

    def test_role_change_updates_access(self):
        user = User.objects.create_user("u", password="pw", role=User.Role.TEACHER)
        user.role = User.Role.STUDENT
        user.save()
        user = User.objects.get(pk=user.pk)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.groups.exists())

    def test_teacher_group_permissions_are_synced(self):
        codenames = set(Group.objects.get(name="Teacher").permissions.values_list("codename", flat=True))
        self.assertIn("add_level", codenames)
        self.assertIn("view_attempt", codenames)
        self.assertNotIn("change_attempt", codenames)

    def test_signup_creates_students_only(self):
        response = self.client.post(reverse("accounts:signup"), {
            "username": "newkid", "password1": "a-Long-pass-123", "password2": "a-Long-pass-123", "role": "teacher",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(User.objects.get(username="newkid").role, User.Role.STUDENT)


class TeacherOwnershipTests(TestCase):
    """A teacher only sees and edits their own activities, levels, enrollments and attempts."""

    def setUp(self):
        self.alice = User.objects.create_user("alice", password="pw", role=User.Role.TEACHER)
        self.bob = User.objects.create_user("bob", password="pw", role=User.Role.TEACHER)
        self.admin = User.objects.create_superuser("root", password="pw")
        self.alice_activity = Activity.objects.create(owner=self.alice, title="Alice's class")
        self.bob_activity = Activity.objects.create(owner=self.bob, title="Bob's class")
        self.bob_level = Level(activity=self.bob_activity, order=1)
        self.bob_level.apply_spec(validate_level(LEVEL))
        self.bob_level.save()

    def test_permission_helper(self):
        self.assertTrue(can_edit_activity(self.alice, self.alice_activity))
        self.assertFalse(can_edit_activity(self.alice, self.bob_activity))
        self.assertTrue(can_edit_activity(self.admin, self.bob_activity))

    def test_changelist_only_shows_own_activities(self):
        self.client.force_login(self.alice)
        response = self.client.get(reverse("admin:activities_activity_changelist"))
        self.assertContains(response, "Alice&#x27;s class")
        self.assertNotContains(response, "Bob&#x27;s class")

    def test_cannot_open_or_edit_another_teachers_activity(self):
        self.client.force_login(self.alice)
        url = reverse("admin:activities_activity_change", args=[self.bob_activity.pk])
        self.assertRedirects(self.client.get(url), reverse("admin:index"), fetch_redirect_response=False)
        self.client.post(url, {"title": "hacked", "description": ""})
        self.bob_activity.refresh_from_db()
        self.assertEqual(self.bob_activity.title, "Bob's class")

    def test_cannot_delete_another_teachers_activity(self):
        self.client.force_login(self.alice)
        self.client.post(reverse("admin:activities_activity_delete", args=[self.bob_activity.pk]), {"post": "yes"})
        self.assertTrue(Activity.objects.filter(pk=self.bob_activity.pk).exists())

    def test_cannot_edit_another_teachers_level(self):
        self.client.force_login(self.alice)
        url = reverse("admin:levels_level_change", args=[self.bob_level.pk])
        self.assertNotEqual(self.client.get(url).status_code, 200)

    def test_new_activity_is_owned_by_creator(self):
        self.client.force_login(self.alice)
        self.client.post(reverse("admin:activities_activity_add"), {
            "title": "New", "description": "",
            "levels-TOTAL_FORMS": "0", "levels-INITIAL_FORMS": "0",
            "enrollments-TOTAL_FORMS": "0", "enrollments-INITIAL_FORMS": "0",
        })
        self.assertEqual(Activity.objects.get(title="New").owner, self.alice)

    def test_level_form_only_offers_own_activities(self):
        self.client.force_login(self.alice)
        response = self.client.get(reverse("admin:levels_level_add"))
        choices = list(response.context["adminform"].form.fields["activity"].queryset)
        self.assertEqual(choices, [self.alice_activity])

    def test_cannot_attach_level_to_another_teachers_activity(self):
        self.client.force_login(self.alice)
        import json

        self.client.post(reverse("admin:levels_level_add"), {
            "activity": self.bob_activity.pk, "order": 2, "name": "sneaky", "description": "",
            "inputs": "{}", "expected_outputs": json.dumps(LEVEL["expected_outputs"]),
            "available_blocks": json.dumps(LEVEL["blocks"]), "solution": "null",
        })
        self.assertFalse(Level.objects.filter(name="sneaky").exists())

    def test_superuser_sees_everything(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("admin:activities_activity_changelist"))
        self.assertContains(response, "Alice&#x27;s class")
        self.assertContains(response, "Bob&#x27;s class")

    def test_students_cannot_use_admin(self):
        student = User.objects.create_user("s", password="pw")
        self.client.force_login(student)
        response = self.client.get(reverse("admin:activities_activity_changelist"))
        self.assertEqual(response.status_code, 302)
