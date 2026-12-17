import json
import shutil
import tempfile
from io import BytesIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from bible.models import BibleTranslation
from church import services
from church.models import (Announcement, Branch, Event, GalleryImage, Member, WorkerApplication, WorkerAssignment)
from church.storage import StoryMediaCloudinaryStorage
from church.tests_helpers import make_branch, make_user

User = get_user_model()


class BaseCase(TestCase):
    def setUp(self):
        self.sa = make_user("super@example.org", User.Role.SUPER_ADMIN)
        self.ba1 = make_user("ba1@example.org", User.Role.BRANCH_ADMIN)
        self.ba2 = make_user("ba2@example.org", User.Role.BRANCH_ADMIN)
        self.b1 = make_branch("Lagos", self.ba1)
        self.b2 = make_branch("Abuja", self.ba2)
        self.member = make_user("mem@example.org")


class BranchRelationshipTests(BaseCase):
    def test_slug_unique_and_generated(self):
        dup = Branch.objects.create(name="Lagos 2", slug="")
        self.assertTrue(dup.slug)
        self.assertNotEqual(dup.slug, self.b1.slug)

    def test_admin_assignment(self):
        self.assertIn(self.b1, self.ba1.managed_branches.all())
        self.assertNotIn(self.b2, self.ba1.managed_branches.all())


class PermissionTests(BaseCase):
    def test_anonymous_redirected_to_login(self):
        resp = self.client.get(reverse("church:members"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/accounts/login/", resp["Location"])

    def test_member_forbidden_from_staff_pages(self):
        self.client.force_login(self.member)
        for name in ("church:members", "church:events", "church:dashboard", "church:branches", "bible:list"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)

    def test_branch_admin_forbidden_from_super_only_pages(self):
        self.client.force_login(self.ba1)
        for name in ("church:branches", "church:giving", "bible:list", "church:settings", "church:ministries"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)

    def test_role_redirect(self):
        for user, target in ((self.sa, "church:dashboard"), (self.ba1, "church:branch_dashboard"),
                             (self.member, "church:member_dashboard")):
            self.client.force_login(user)
            self.assertRedirects(self.client.get(reverse("church:home")), reverse(target))

    def test_branch_admin_only_sees_own_members(self):
        Member.objects.create(full_name="Lagos Person", branch=self.b1)
        Member.objects.create(full_name="Abuja Person", branch=self.b2)
        self.client.force_login(self.ba1)
        html = self.client.get(reverse("church:members")).content.decode()
        self.assertIn("Lagos Person", html)
        self.assertNotIn("Abuja Person", html)

    def test_branch_admin_cannot_open_or_edit_other_branch_member(self):
        other = Member.objects.create(full_name="Abuja Person", branch=self.b2)
        self.client.force_login(self.ba1)
        self.assertEqual(self.client.get(reverse("church:member_detail", args=[other.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("church:member_edit", args=[other.pk]), {"full_name": "x"}).status_code, 404)
        self.assertEqual(self.client.post(reverse("church:member_delete", args=[other.pk])).status_code, 404)

    def test_branch_admin_cannot_create_event_in_other_branch(self):
        self.client.force_login(self.ba1)
        resp = self.client.post(reverse("church:event_create"), {
            "title": "X", "start_at": "2030-01-01T10:00", "branch": self.b2.pk, "status": "confirmed",
            "kind": "service", "repeat": "none"})
        self.assertEqual(resp.status_code, 200)  # form re-rendered with an error
        self.assertFalse(Event.objects.filter(title="X").exists())

    def test_branch_admin_creates_event_in_own_branch(self):
        self.client.force_login(self.ba1)
        resp = self.client.post(reverse("church:event_create"), {
            "title": "Mine", "start_at": "2030-01-01T10:00", "branch": self.b1.pk, "status": "confirmed",
            "kind": "service", "repeat": "none"})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(Event.objects.get(title="Mine").branch, self.b1)

    def test_branch_admin_cannot_edit_global_announcement(self):
        a = Announcement.objects.create(title="Global", body="b", branch=None, is_published=True)
        self.client.force_login(self.ba1)
        self.assertEqual(self.client.get(reverse("church:announcement_edit", args=[a.pk])).status_code, 403)

    def test_super_admin_manages_branch_and_promotes_admin(self):
        self.client.force_login(self.sa)
        resp = self.client.post(reverse("church:branch_create"), {
            "name": "Accra", "is_active": "on", "admins": [self.member.pk]})
        self.assertEqual(resp.status_code, 302)
        self.member.refresh_from_db()
        self.assertEqual(self.member.role, User.Role.BRANCH_ADMIN)
        self.assertEqual(Branch.objects.get(name="Accra").admins.count(), 1)


class WorkerApplicationTests(BaseCase):
    def apply(self, branch=None):
        return services.submit_worker_application(self.member, branch or self.b1, None, "I can serve well here.", "Sundays")

    def test_duplicate_pending_rejected(self):
        self.apply()
        with self.assertRaises(services.ApplicationError):
            self.apply()

    def test_approval_creates_single_assignment_and_promotes(self):
        app = self.apply()
        services.approve_application(app, self.ba1, "Welcome")
        app.refresh_from_db()
        self.member.refresh_from_db()
        self.assertEqual(app.status, "approved")
        self.assertEqual(app.reviewed_by, self.ba1)
        self.assertEqual(self.member.role, User.Role.WORKER)
        self.assertEqual(WorkerAssignment.objects.filter(user=self.member, branch=self.b1).count(), 1)

    def test_cannot_approve_twice(self):
        app = self.apply()
        services.approve_application(app, self.ba1)
        with self.assertRaises(services.ApplicationError):
            services.approve_application(app, self.ba1)
        self.assertEqual(WorkerAssignment.objects.filter(user=self.member).count(), 1)

    def test_reapply_after_approval_reuses_assignment(self):
        services.approve_application(self.apply(), self.ba1)
        WorkerAssignment.objects.filter(user=self.member).update(is_active=False)
        # not an active worker any more, so a new application is allowed and approval reactivates
        app2 = services.submit_worker_application(self.member, self.b1, None, "Applying again, thanks!")
        services.approve_application(app2, self.ba1)
        self.assertEqual(WorkerAssignment.objects.filter(user=self.member, branch=self.b1).count(), 1)
        self.assertTrue(WorkerAssignment.objects.get(user=self.member, branch=self.b1).is_active)

    def test_other_branch_admin_cannot_review(self):
        app = self.apply()
        with self.assertRaises(PermissionError):
            services.approve_application(app, self.ba2)

    def test_reject_notifies_applicant(self):
        app = self.apply()
        services.reject_application(app, self.ba1, "Not now")
        app.refresh_from_db()
        self.assertEqual(app.status, "rejected")
        self.assertEqual(services.notifications_for(self.member).filter(recipient=self.member).count(), 1)

    def test_views_enforce_branch_scope(self):
        app = self.apply(self.b1)
        self.client.force_login(self.ba2)
        self.assertEqual(self.client.post(reverse("church:application_approve", args=[app.pk])).status_code, 404)
        self.client.force_login(self.member)
        self.assertEqual(self.client.post(reverse("church:application_approve", args=[app.pk])).status_code, 403)
        self.client.force_login(self.ba1)
        self.assertEqual(self.client.post(reverse("church:application_approve", args=[app.pk])).status_code, 302)
        app.refresh_from_db()
        self.assertEqual(app.status, "approved")

    def test_apply_page_creates_application_and_shows_status(self):
        self.client.force_login(self.member)
        resp = self.client.post(reverse("church:apply"), {
            "branch": self.b1.pk, "experience": "I have led choirs for many years.", "availability": ""})
        self.assertEqual(resp.status_code, 302)
        self.assertIn("Pending", self.client.get(reverse("church:apply")).content.decode())

    def test_member_dashboard_has_apply_link(self):
        self.client.force_login(self.member)
        html = self.client.get(reverse("church:member_dashboard")).content.decode()
        self.assertIn("Apply to Become a Worker", html)


class PublicSiteTests(BaseCase):
    def test_public_pages_render(self):
        for name in ("core:home", "core:about", "core:contact", "core:new_here", "core:ministries", "core:gallery",
                     "core:locations", "core:give", "core:prayer", "core:praise", "core:devotionals", "core:events"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)

    def test_only_confirmed_events_public(self):
        now = timezone.now() + timezone.timedelta(days=2)
        Event.objects.create(title="Visible", start_at=now, status="confirmed")
        Event.objects.create(title="Hidden draft", start_at=now, status="draft")
        html = self.client.get(reverse("core:events")).content.decode()
        self.assertIn("Visible", html)
        self.assertNotIn("Hidden draft", html)

    def test_prayer_form_saves(self):
        resp = self.client.post(reverse("core:prayer"), {"name": "Sam", "title": "Healing", "request": "Please pray"})
        self.assertEqual(resp.status_code, 302)
        from church.models import PrayerRequest
        self.assertTrue(PrayerRequest.objects.filter(title="Healing", status="pending").exists())

    def test_subscribe_no_duplicates(self):
        for _ in range(2):
            self.client.post(reverse("core:subscribe"), {"email": "Fan@Example.org"})
        from church.models import ContactMessage
        self.assertEqual(ContactMessage.objects.filter(kind="subscribe").count(), 1)


class BibleTests(BaseCase):
    def setUp(self):
        super().setUp()
        self.media = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=self.media)
        self.override.enable()

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.media, ignore_errors=True)

    def upload(self, name="KJV", content=b'{"Genesis": {"1": {"1": "In the beginning"}}}', filename="k.json"):
        return self.client.post(reverse("bible:upload"), {"name": name, "file": SimpleUploadedFile(filename, content)})

    def test_only_super_admin_can_manage(self):
        for user in (self.member, self.ba1):
            self.client.force_login(user)
            self.assertEqual(self.upload().status_code, 403)
        self.assertEqual(BibleTranslation.objects.count(), 0)

    def test_upload_valid_json_then_replace_then_delete(self):
        self.client.force_login(self.sa)
        self.upload()
        t = BibleTranslation.objects.get(name="KJV")
        self.assertGreater(t.size_in_bytes, 0)
        old_path = t.file.path
        self.client.post(reverse("bible:replace", args=[t.pk]), {
            "name": "KJV", "file": SimpleUploadedFile("n.json", b'{"a": 1}')})
        t.refresh_from_db()
        self.assertEqual(t.size_in_bytes, len(b'{"a": 1}'))
        self.client.post(reverse("bible:delete", args=[t.pk]))
        self.assertEqual(BibleTranslation.objects.count(), 0)

    def test_invalid_json_and_bad_names_rejected(self):
        self.client.force_login(self.sa)
        self.upload(content=b"{not json")
        self.upload(name="../evil", content=b"{}")
        self.upload(name="OK", content=b"{}", filename="x.txt")
        self.upload(name="EMPTY", content=b"{}")  # empty object is rejected
        self.assertEqual(BibleTranslation.objects.count(), 0)

    def test_duplicate_name_rejected_case_insensitive(self):
        self.client.force_login(self.sa)
        self.upload()
        self.upload(name="kjv")
        self.assertEqual(BibleTranslation.objects.count(), 1)

    @override_settings(BIBLE_MAX_UPLOAD_MB=0)
    def test_size_limit(self):
        self.client.force_login(self.sa)
        self.upload()
        self.assertEqual(BibleTranslation.objects.count(), 0)


class GalleryTests(BaseCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.sa)

    def make_photo(self, title="Photo", category="worship"):
        photo = GalleryImage(title=title, category=category, branch=self.b1)
        photo.image.name = "gallery/" + title.lower().replace(" ", "-") + ".jpg"
        photo.save()
        return photo

    def test_heic_upload_is_converted_to_jpeg(self):
        from PIL import Image
        from church.gallery import save_gallery_image

        try:
            from pillow_heif import register_heif_opener
        except ImportError:
            self.skipTest("pillow-heif is not installed")
        register_heif_opener()

        buffer = BytesIO()
        Image.new("RGB", (1600, 1200), "orange").save(buffer, format="HEIF")
        upload = SimpleUploadedFile("iphone.heic", buffer.getvalue(), content_type="image/heic")
        item = save_gallery_image(upload, title="iPhone photo", category="worship")

        with Image.open(BytesIO(item.image.read())) as saved:
            self.assertEqual(saved.format, "JPEG")
            self.assertEqual(max(saved.size), 1600)

    def test_gallery_page_is_paginated(self):
        for index in range(16):
            self.make_photo(f"Photo {index}")
        first = self.client.get(reverse("church:gallery_manage"))
        self.assertEqual(len(first.context["images"]), 15)
        self.assertContains(first, "page 1 of 2")
        second = self.client.get(reverse("church:gallery_manage"), {"page": 2})
        self.assertEqual(len(second.context["images"]), 1)

    def test_bulk_delete_removes_only_selected_photos(self):
        photos = [self.make_photo(f"Photo {index}") for index in range(3)]
        with mock.patch.object(StoryMediaCloudinaryStorage, "delete", return_value=True):
            response = self.client.post(
                reverse("church:gallery_bulk_delete"), {"ids": [photos[0].pk, photos[1].pk]}
            )
        self.assertRedirects(response, reverse("church:gallery_manage"), fetch_redirect_response=False)
        self.assertEqual(GalleryImage.objects.count(), 1)
        self.assertTrue(GalleryImage.objects.filter(pk=photos[2].pk).exists())

    def test_bulk_delete_without_selection_keeps_photos(self):
        self.make_photo()
        response = self.client.post(reverse("church:gallery_bulk_delete"), {"ids": []})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(GalleryImage.objects.count(), 1)

    def test_single_delete_returns_to_filtered_page(self):
        photo = self.make_photo()
        url = reverse("church:gallery_manage") + "?type=worship&page=1"
        with mock.patch.object(StoryMediaCloudinaryStorage, "delete", return_value=True):
            response = self.client.post(reverse("church:gallery_delete", args=[photo.pk]), {"next": url})
        self.assertRedirects(response, url, fetch_redirect_response=False)

    def test_public_gallery_renders_photos_for_client_side_filters(self):
        worship = self.make_photo("Sunday worship", "worship")
        events = self.make_photo("Harvest night", "events")
        response = self.client.get(reverse("core:gallery"))
        # The filter chips are campuses now, not photo types.
        self.assertContains(response, f'data-f="{self.b1.pk}"')
        self.assertNotContains(response, 'data-f="worship"')
        self.assertContains(response, worship.title)
        self.assertContains(response, events.title)
        self.assertContains(response, f'data-branch="{self.b1.pk}"')


class WebsiteRequestsTests(BaseCase):
    """Dashboard list of shuttle requests and cell sign-ups, scoped by campus."""

    def setUp(self):
        super().setUp()
        from church.models import ContactMessage
        self.CM = ContactMessage
        mk = ContactMessage.objects.create
        self.s1 = mk(kind="shuttle", subject="Shuttle request", name="Ada", email="a@example.org", phone="0700",
                     branch=self.b1, message="Pickup point: LU1 · Luton station\nPassengers: 3")
        self.s2 = mk(kind="shuttle", subject="Shuttle request", name="Ben", email="b@example.org", phone="0701",
                     branch=self.b2, message="Pickup point: Other: =SUM(1)\nPassengers: 1")
        self.c1 = mk(kind="contact", subject="Cell group sign-up", name="Cy", phone="0702", branch=self.b1,
                     message="Postcode area: LU1")
        self.c0 = mk(kind="contact", subject="Cell group sign-up", name="Dee", phone="0703", message="Postcode area: PE1")
        self.other = mk(kind="contact", subject="Hello", name="Eve", email="e@example.org", branch=self.b1, message="Hi")
        self.nobranch = mk(kind="contact", subject="Question", name="Gus", email="g@example.org", message="=1+1")
        self.v1 = mk(kind="visit", subject="Plan a visit", name="Fay", email="f@example.org", branch=self.b1, message="Two kids")
        self.v2 = mk(kind="visit", subject="Plan a visit", name="Hal", email="h@example.org", branch=self.b2)
        self.url = reverse("church:website_requests")

    def names(self, response):
        return sorted(item.name for item in response.context["items"])

    def test_super_admin_sees_every_campus(self):
        self.client.force_login(self.sa)
        self.assertEqual(self.names(self.client.get(self.url)), ["Ada", "Ben"])
        self.assertEqual(self.names(self.client.get(self.url, {"tab": "cell"})), ["Cy", "Dee"])

    def test_branch_admin_only_sees_own_campus(self):
        self.client.force_login(self.ba1)
        response = self.client.get(self.url)
        self.assertEqual(self.names(response), ["Ada"])
        self.assertEqual(response.context["items"][0].pickup, "LU1 · Luton station")
        self.assertEqual(response.context["items"][0].passengers, "3")
        self.assertEqual(self.names(self.client.get(self.url, {"tab": "cell"})), ["Cy"])
        # Asking for another campus by id does not widen the list.
        self.assertEqual(self.names(self.client.get(self.url, {"branch": self.b2.pk})), ["Ada"])

    def test_ordinary_contact_messages_are_not_listed(self):
        self.client.force_login(self.sa)
        for tab in ("shuttle", "cell"):
            self.assertNotIn("Eve", self.names(self.client.get(self.url, {"tab": tab})))

    def test_visit_and_contact_tabs(self):
        self.client.force_login(self.sa)
        self.assertEqual(self.names(self.client.get(self.url, {"tab": "visit"})), ["Fay", "Hal"])
        response = self.client.get(self.url, {"tab": "contact"})
        self.assertEqual(self.names(response), ["Eve", "Gus"])      # cell sign-ups stay in their own tab
        self.assertContains(response, "Question")
        self.assertEqual(response.context["visit_open"], 2)
        self.assertEqual(response.context["contact_open"], 2)
        # A campus admin sees their campus only; messages with no campus are for super admins.
        self.client.force_login(self.ba1)
        self.assertEqual(self.names(self.client.get(self.url, {"tab": "visit"})), ["Fay"])
        self.assertEqual(self.names(self.client.get(self.url, {"tab": "contact"})), ["Eve"])
        # A campus id that is not a number is ignored, not an error.
        self.assertEqual(self.client.get(self.url, {"tab": "visit", "branch": "abc"}).status_code, 200)
        self.assertEqual(self.client.get(self.url, {"tab": "visit", "branch": "\u00b2"}).status_code, 200)
        # An unknown tab falls back to shuttle.
        self.assertEqual(self.names(self.client.get(self.url, {"tab": "nope"})), ["Ada"])

    def test_visit_and_contact_handled_and_download(self):
        self.client.force_login(self.ba1)
        mine = reverse("church:website_request_handled", args=[self.v1.pk])
        theirs = reverse("church:website_request_handled", args=[self.v2.pk])
        self.assertEqual(self.client.post(mine, {"tab": "visit", "handled": "1"}).status_code, 302)
        self.v1.refresh_from_db()
        self.assertTrue(self.v1.handled)
        self.assertEqual(self.client.post(theirs, {"tab": "visit", "handled": "1"}).status_code, 404)
        # The tab must match the message: a visit cannot be ticked through the contact tab.
        self.assertEqual(self.client.post(mine, {"tab": "contact", "handled": "0"}).status_code, 404)
        self.client.force_login(self.sa)
        body = self.client.get(self.url, {"tab": "contact", "export": "csv"}).content.decode("utf-8-sig")
        self.assertIn("Subject", body)
        self.assertIn("Gus", body)
        self.assertIn("'=1+1", body)
        self.assertNotIn("Cy", body)
        body = self.client.get(self.url, {"tab": "visit", "export": "csv"}).content.decode("utf-8-sig")
        self.assertIn("Two kids", body)
        self.assertNotIn("Gus", body)

    def test_members_and_visitors_are_kept_out(self):
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.client.force_login(self.member)
        self.assertIn(self.client.get(self.url).status_code, (302, 403))

    def test_handled_toggle_respects_campus(self):
        self.client.force_login(self.ba1)
        mine = reverse("church:website_request_handled", args=[self.s1.pk])
        theirs = reverse("church:website_request_handled", args=[self.s2.pk])
        self.assertEqual(self.client.post(mine, {"tab": "shuttle", "handled": "1"}).status_code, 302)
        self.s1.refresh_from_db()
        self.assertTrue(self.s1.handled)
        self.assertEqual(self.client.post(theirs, {"tab": "shuttle", "handled": "1"}).status_code, 404)
        self.s2.refresh_from_db()
        self.assertFalse(self.s2.handled)
        # An unsafe "next" address is ignored.
        response = self.client.post(mine, {"tab": "shuttle", "handled": "0", "next": "https://evil.example/"})
        self.assertTrue(response["Location"].startswith(self.url))

    def test_spreadsheet_download_is_scoped_and_formula_safe(self):
        self.client.force_login(self.ba1)
        body = self.client.get(self.url, {"export": "csv"}).content.decode("utf-8-sig")
        self.assertIn("Ada", body)
        self.assertNotIn("Ben", body)
        self.client.force_login(self.sa)
        response = self.client.get(self.url, {"export": "csv"})
        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")
        body = response.content.decode("utf-8-sig")
        self.assertIn("Other: =SUM(1)", body)          # text inside a cell is fine
        self.CM.objects.filter(pk=self.s2.pk).update(name="=HYPERLINK(1)")
        self.assertIn("'=HYPERLINK(1)", self.client.get(self.url, {"export": "csv"}).content.decode("utf-8-sig"))


class EventFlyerTests(BaseCase):
    """Optional flyer picture on an event: dashboard upload, public page, share preview."""

    def setUp(self):
        super().setUp()
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        override = override_settings(MEDIA_ROOT=self.media)
        override.enable()
        self.addCleanup(override.disable)
        self.client.force_login(self.sa)

    def image(self, name="Cross Over.png", size=(3000, 1600), mode="RGB"):
        from PIL import Image
        buffer = BytesIO()
        Image.new(mode, size, "orange").save(buffer, format="PNG")
        return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/png")

    def data(self, **extra):
        return {"title": "Cross Over Service", "start_at": "2026-12-31T21:00", "status": "confirmed",
                "kind": "service", "repeat": "none", "location": "Holme", **extra}

    def create(self, **extra):
        response = self.client.post(reverse("church:event_create"), self.data(**extra))
        self.assertEqual(response.status_code, 302, getattr(response, "context", None) and response.context["form"].errors)
        return Event.objects.get(title="Cross Over Service")

    def test_event_without_flyer_is_unchanged(self):
        event = self.create()
        self.assertFalse(event.flyer)
        html = self.client.get(reverse("core:event", args=[event.pk])).content.decode()
        self.assertNotIn("ev-flyer", html)
        self.assertIn("site/logo", html.split('property="og:image"')[1][:200])
        self.assertEqual(html.count('property="og:image"'), 1)
        self.assertEqual(html.count('name="twitter:image"'), 1)

    def test_flyer_is_compressed_and_shown_on_the_event_page(self):
        from PIL import Image
        event = self.create(flyer=self.image())
        self.assertTrue(event.flyer.name.startswith("events/"))
        self.assertTrue(event.flyer.name.endswith(".jpg"))
        with Image.open(event.flyer.path) as saved:
            self.assertEqual(saved.format, "JPEG")
            self.assertEqual(max(saved.size), 1600)
        html = self.client.get(reverse("core:event", args=[event.pk])).content.decode()
        self.assertIn(f'<img src="{event.flyer.url}" alt="Cross Over Service flyer"', html)
        self.assertIn(f'http://testserver{event.flyer.url}', html.split('property="og:image"')[1][:300])
        self.assertEqual(html.count('property="og:image"'), 1)
        self.assertEqual(html.count('name="twitter:image"'), 1)

    def test_file_that_is_not_an_image_is_refused(self):
        bad = SimpleUploadedFile("flyer.png", b"<script>alert(1)</script>", content_type="image/png")
        response = self.client.post(reverse("church:event_create"), self.data(flyer=bad))
        self.assertEqual(response.status_code, 200)
        self.assertIn("could not be read as an image", str(response.context["form"].errors["flyer"]))
        self.assertFalse(Event.objects.filter(title="Cross Over Service").exists())

    def test_editing_keeps_the_flyer_and_the_remove_tick_removes_it(self):
        create_page = self.client.get(reverse("church:event_create")).content.decode()
        self.assertNotIn('name="remove_flyer"', create_page)
        event = self.create(flyer=self.image())
        name = event.flyer.name
        edit = reverse("church:event_edit", args=[event.pk])
        page = self.client.get(edit).content.decode()
        self.assertIn("Replace the flyer (optional)", page)
        self.assertIn(f'<a href="{event.flyer.url}"', page)
        # The upload's label must hold only the file input, so tapping it can never tick "remove".
        self.assertNotIn("flyer-clear", page)
        self.assertEqual(self.client.post(edit, self.data(location="Short Drove")).status_code, 302)
        event.refresh_from_db()
        self.assertEqual((event.flyer.name, event.location), (name, "Short Drove"))
        # A new file together with the tick replaces the flyer: the new file wins.
        self.assertEqual(self.client.post(edit, self.data(flyer=self.image("New.png"), remove_flyer="on")).status_code, 302)
        event.refresh_from_db()
        self.assertTrue(event.flyer and event.flyer.name != name)
        self.assertEqual(self.client.post(edit, self.data(remove_flyer="on")).status_code, 302)
        event.refresh_from_db()
        self.assertFalse(event.flyer)

    def test_stored_name_is_plain_and_not_guessable(self):
        one = self.create(flyer=self.image("../évènement flyer.php.png"))
        self.assertRegex(one.flyer.name, r"^events/\d{4}/\d{2}/[a-z0-9-]+-[0-9a-f]{8}\.jpg$")
        self.assertNotIn("php", one.flyer.name.rsplit("/", 1)[1].split("-")[-1])

    def test_share_preview_uses_the_event_title(self):
        event = self.create(flyer=self.image())
        html = self.client.get(reverse("core:event", args=[event.pk])).content.decode()
        self.assertIn('<meta property="og:title" content="Cross Over Service | Kings Portal Global">', html)
        for tag in ('property="og:title"', 'property="og:description"', 'name="twitter:title"', 'name="twitter:description"'):
            self.assertEqual(html.count(tag), 1, tag)
        home = self.client.get(reverse("core:home")).content.decode()
        self.assertIn('<meta property="og:title" content="Kings Portal Global | Centre for Exploits">', home)

    def test_campus_admin_can_add_a_flyer_to_their_own_event(self):
        self.client.force_login(self.ba1)
        event = self.create(branch=self.b1.pk, flyer=self.image(mode="RGBA", size=(400, 400)))
        self.assertTrue(event.flyer)

    def test_error_elsewhere_keeps_the_flyer_and_asks_for_the_file_again(self):
        event = self.create(flyer=self.image())
        name = event.flyer.name
        edit = reverse("church:event_edit", args=[event.pk])
        response = self.client.post(edit, self.data(title="", flyer=self.image("New.png"), remove_flyer="on"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("choose the flyer again", str(response.context["form"].errors["flyer"]))
        self.assertNotIn("checked", str(response.context["form"]["remove_flyer"]))
        event.refresh_from_db()
        self.assertEqual(event.flyer.name, name)
        bad = SimpleUploadedFile("flyer.png", b"not an image", content_type="image/png")
        self.assertEqual(self.client.post(edit, self.data(flyer=bad, remove_flyer="on")).status_code, 200)
        event.refresh_from_db()
        self.assertEqual(event.flyer.name, name)

    def test_campus_admin_cannot_remove_another_campus_flyer(self):
        event = self.create(branch=self.b2.pk, flyer=self.image())
        self.client.force_login(self.ba1)
        response = self.client.post(reverse("church:event_edit", args=[event.pk]), self.data(remove_flyer="on"))
        self.assertIn(response.status_code, (403, 404))
        event.refresh_from_db()
        self.assertTrue(event.flyer)

    def test_teen_cell_page_and_dashboard_detail_show_the_flyer(self):
        event = self.create(flyer=self.image())
        Event.objects.filter(pk=event.pk).update(title="Teen Cell Hangout")
        html = self.client.get(reverse("core:event", args=[event.pk])).content.decode()
        self.assertIn(f'<img src="{event.flyer.url}" alt="Teen Cell Hangout flyer"', html)
        self.assertIn(f"http://testserver{event.flyer.url}", html.split('property="og:image"')[1][:300])
        self.assertEqual(html.count('property="og:image"'), 1)
        self.assertEqual(html.count('name="twitter:image"'), 1)
        self.assertContains(self.client.get(reverse("church:event_detail", args=[event.pk])), "View flyer")

