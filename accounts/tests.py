from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from church.models import Branch, Member
from church.tests_helpers import make_user

User = get_user_model()


class ProfileSignalTests(TestCase):
    def test_profile_created_once(self):
        u = make_user("a@example.org")
        self.assertEqual(Profile.objects.filter(user=u).count(), 1)
        u.first_name = "Changed"
        u.save()
        self.assertEqual(Profile.objects.filter(user=u).count(), 1)

    def test_superuser_gets_super_admin_role(self):
        u = User.objects.create_superuser(username="root", email="root@example.org", password="x12345678!A")
        self.assertTrue(u.is_super_admin)
        self.assertEqual(u.role, User.Role.SUPER_ADMIN)


class AuthTests(TestCase):
    def test_login_with_email_case_insensitive(self):
        make_user("Grace@Example.org")
        self.assertTrue(self.client.login(username="grace@example.ORG", password="pass12345!Xy"))

    def test_registration_creates_member_profile_and_member_record(self):
        branch = Branch.objects.create(name="Lagos")
        resp = self.client.post(reverse("accounts:register"), {
            "first_name": "Ada", "last_name": "Obi", "email": "ada@example.org", "phone": "+2348000000",
            "branch": branch.pk, "password1": "Str0ng-pass-99", "password2": "Str0ng-pass-99"})
        self.assertEqual(resp.status_code, 302)
        user = User.objects.get(email="ada@example.org")
        self.assertEqual(user.role, User.Role.MEMBER)
        self.assertEqual(user.profile.phone, "+2348000000")
        self.assertEqual(Member.objects.get(user=user).branch, branch)

    def test_registration_cannot_choose_role(self):
        self.client.post(reverse("accounts:register"), {
            "first_name": "Eve", "last_name": "X", "email": "eve@example.org", "role": "super_admin",
            "password1": "Str0ng-pass-99", "password2": "Str0ng-pass-99"})
        self.assertEqual(User.objects.get(email="eve@example.org").role, User.Role.MEMBER)

    def test_duplicate_email_rejected(self):
        make_user("dup@example.org")
        resp = self.client.post(reverse("accounts:register"), {
            "first_name": "D", "last_name": "U", "email": "DUP@example.org",
            "password1": "Str0ng-pass-99", "password2": "Str0ng-pass-99"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(User.objects.filter(email__iexact="dup@example.org").count(), 1)

    def test_profile_page_cannot_change_role(self):
        u = make_user("m@example.org")
        self.client.force_login(u)
        self.client.post(reverse("accounts:profile"), {
            "u-first_name": "New", "u-last_name": "Name", "u-email": "m@example.org", "u-role": "super_admin",
            "p-phone": "123", "p-bio": ""})
        u.refresh_from_db()
        self.assertEqual(u.role, User.Role.MEMBER)
        self.assertEqual(u.first_name, "New")


class SignUpNextTests(TestCase):
    def test_register_page_keeps_safe_next_and_drops_unsafe(self):
        r = self.client.get(reverse("accounts:register"), {"next": "/portal/apply/?ministry=1"})
        self.assertEqual(r.context["next"], "/portal/apply/?ministry=1")
        for bad in ("https://evil.example.com/", "//evil.example.com", "javascript:alert(1)"):
            self.assertEqual(self.client.get(reverse("accounts:register"), {"next": bad}).context["next"], "")

    def test_signed_in_visitor_follows_next(self):
        make_user("in@example.org")
        self.client.login(username="in@example.org", password="pass12345!Xy")
        r = self.client.get(reverse("accounts:register"), {"next": "/portal/apply/?ministry=1"})
        self.assertRedirects(r, "/portal/apply/?ministry=1", fetch_redirect_response=False)
        r = self.client.get(reverse("accounts:register"), {"next": "https://evil.example.com/"})
        self.assertRedirects(r, reverse("church:home"), fetch_redirect_response=False)


class ApplyPreselectTests(TestCase):
    def test_ministry_link_preselects_and_junk_is_ignored(self):
        from church.models import Ministry
        branch = Branch.objects.create(name="Test Branch")
        ministry = Ministry.objects.create(name="Choir", branch=branch)
        make_user("ap@example.org")
        self.client.login(username="ap@example.org", password="pass12345!Xy")
        url = reverse("church:apply")
        form = self.client.get(url, {"ministry": ministry.pk}).context["form"]
        self.assertEqual(form.initial.get("ministry"), ministry)
        self.assertEqual(form.initial.get("branch"), branch)
        for junk in ("abc", "-1", "999999", "", "\u00b2", "1" * 30):
            r = self.client.get(url, {"ministry": junk})
            self.assertEqual(r.status_code, 200)
            self.assertFalse(r.context["form"].initial)
        branch.is_active = False
        branch.save()
        self.assertFalse(self.client.get(url, {"ministry": ministry.pk}).context["form"].initial)
