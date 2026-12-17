import json
from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse

from church.models import Branch, ContactMessage
from core.shuttle_sheet import send_booking

SHEET_URL = "https://script.google.com/macros/s/TEST/exec?key=test"


class FakeReply:
    def __init__(self, body):
        self.body = body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class ShuttleSheetTests(TestCase):
    def setUp(self):
        self.branch = Branch.objects.create(name="HQ", city="Peterborough", is_active=True)
        self.form = {
            "name": "Ada Obi",
            "email": "ada@example.org",
            "phone": "07000 000001",
            "branch": self.branch.pk,
            "pickup": "Asda (PE1 1ET)",
            "passengers": "2",
        }

    def post(self):
        return self.client.post(reverse("core:shuttle"), self.form)

    @override_settings(SHUTTLE_SHEET_SECRET_URL="")
    def test_no_setting_sends_nothing(self):
        with mock.patch("core.shuttle_sheet.urllib.request.urlopen") as urlopen:
            response = self.post()
        self.assertEqual(response.status_code, 302)
        urlopen.assert_not_called()
        self.assertEqual(ContactMessage.objects.filter(kind="shuttle").count(), 1)

    @override_settings(SHUTTLE_SHEET_SECRET_URL=SHEET_URL)
    def test_booking_is_copied_to_the_sheet(self):
        with mock.patch("core.shuttle_sheet.urllib.request.urlopen", return_value=FakeReply(b'{"ok": true, "tab": "HQ"}')) as urlopen:
            response = self.post()
        self.assertEqual(response.status_code, 302)
        request = urlopen.call_args[0][0]
        self.assertEqual(request.full_url, SHEET_URL)
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(
            json.loads(request.data),
            {
                "campus": "HQ Peterborough",
                "name": "Ada Obi",
                "phone": "07000 000001",
                "email": "ada@example.org",
                "pickup": "Asda (PE1 1ET)",
                "passengers": 2,
            },
        )

    @override_settings(SHUTTLE_SHEET_SECRET_URL=SHEET_URL)
    def test_sheet_failure_still_saves_the_booking(self):
        with mock.patch("core.shuttle_sheet.urllib.request.urlopen", side_effect=OSError("down")):
            response = self.post()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(ContactMessage.objects.filter(kind="shuttle").count(), 1)

    @override_settings(SHUTTLE_SHEET_SECRET_URL=SHEET_URL)
    def test_sheet_refusal_is_reported_as_not_sent(self):
        obj = ContactMessage.objects.create(kind="shuttle", name="Ben", email="b@example.org", phone="0700", branch=self.branch)
        with mock.patch("core.shuttle_sheet.urllib.request.urlopen", return_value=FakeReply(b'{"ok": false, "error": "unauthorised"}')):
            self.assertFalse(send_booking(obj, "Asda (PE1 1ET)", 1))

    @override_settings(SHUTTLE_SHEET_SECRET_URL="script.google.com/no-scheme?key=test")
    def test_bad_setting_never_breaks_the_booking(self):
        response = self.post()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(ContactMessage.objects.filter(kind="shuttle").count(), 1)

    @override_settings(SHUTTLE_SHEET_SECRET_URL=SHEET_URL)
    def test_odd_reply_is_reported_as_not_sent(self):
        obj = ContactMessage.objects.create(kind="shuttle", name="Ben", email="b@example.org", phone="0700", branch=self.branch)
        for body in (b"null", b"[]", b"<html>Sign in</html>"):
            with mock.patch("core.shuttle_sheet.urllib.request.urlopen", return_value=FakeReply(body)):
                self.assertFalse(send_booking(obj, "Asda (PE1 1ET)", 1))


class SitemapAndRobotsTests(TestCase):
    def test_robots_lists_private_areas_and_the_sitemap(self):
        reply = self.client.get("/robots.txt")
        self.assertEqual(reply.status_code, 200)
        self.assertTrue(reply["Content-Type"].startswith("text/plain"))
        body = reply.content.decode()
        for path in ("/portal/", "/accounts/", "/api/", "/django-admin/"):
            self.assertIn(f"Disallow: {path}", body)
        self.assertIn("/sitemap.xml", body)

    def test_sitemap_has_public_pages_only(self):
        from church.models import Ministry

        shown = Ministry.objects.create(name="Ushers")
        hidden = Ministry.objects.create(name="Old team", is_active=False)
        reply = self.client.get("/sitemap.xml")
        self.assertEqual(reply.status_code, 200)
        body = reply.content.decode()
        for path in ("/new-here/", "/locations/", "/sermons/", "/events/", f"/ministries/{shown.pk}/"):
            self.assertIn(f"{path}</loc>", body)
        for path in (f"/ministries/{hidden.pk}/", "/portal/", "/accounts/", "/prayer/"):
            self.assertNotIn(path, body)

    def test_sitemap_lists_only_confirmed_events_still_to_come(self):
        from datetime import timedelta

        from django.utils import timezone

        from church.models import Event

        now = timezone.now()
        coming = Event.objects.create(title="Coming", start_at=now + timedelta(days=3), status="confirmed")
        past = Event.objects.create(title="Past", start_at=now - timedelta(days=3), status="confirmed")
        draft = Event.objects.create(title="Draft", start_at=now + timedelta(days=3), status="draft")
        cancelled = Event.objects.create(title="Off", start_at=now + timedelta(days=3), status="cancelled")
        weekly = Event.objects.create(title="Weekly", start_at=now - timedelta(days=30), status="confirmed", repeat="weekly")
        body = self.client.get("/sitemap.xml").content.decode()
        self.assertIn(f"/events/{coming.pk}/</loc>", body)
        self.assertIn(f"/events/{weekly.pk}/</loc>", body)
        self.assertNotIn(f"/events/{past.pk}/</loc>", body)
        self.assertNotIn(f"/events/{draft.pk}/</loc>", body)
        self.assertNotIn(f"/events/{cancelled.pk}/</loc>", body)

    def test_live_site_links_use_https(self):
        with self.settings(DEBUG=False):
            robots = self.client.get("/robots.txt").content.decode()
            sitemap = self.client.get("/sitemap.xml").content.decode()
        self.assertIn("Sitemap: https://testserver/sitemap.xml", robots)
        self.assertIn("<loc>https://testserver/</loc>", sitemap)

    def test_google_verification_file(self):
        reply = self.client.get("/googlef505a03572e10c45.html")
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.content.decode(), "google-site-verification: googlef505a03572e10c45.html")
        self.assertEqual(self.client.get("/google0000000000000000.html").status_code, 404)
        self.assertNotIn("google", self.client.get("/sitemap.xml").content.decode())
