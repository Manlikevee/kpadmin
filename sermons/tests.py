import io
import urllib.error
from unittest import mock
from urllib.parse import parse_qs, urlparse

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from sermons.youtube import YouTubeError, YouTubeService


def video(vid, live="none", thumbs=True):
    return {"id": vid, "snippet": {
        "title": f"Title {vid}", "description": "d", "publishedAt": "2026-10-11T09:00:00Z",
        "liveBroadcastContent": live,
        "thumbnails": {"high": {"url": f"https://img/{vid}.jpg"}} if thumbs else {}},
        "contentDetails": {"duration": "PT42M10S"}, "statistics": {"viewCount": "12"},
        "liveStreamingDetails": {}}


class FakeYouTube:
    def __init__(self, live_ids=(), missing=(), no_thumb=()):
        self.calls = []
        self.live_ids, self.missing, self.no_thumb = set(live_ids), set(missing), set(no_thumb)

    def __call__(self, svc, url):
        parsed = urlparse(url)
        endpoint = parsed.path.rsplit("/", 1)[-1]
        q = parse_qs(parsed.query)
        self.calls.append((endpoint, q))
        if endpoint == "channels":
            return {"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "UUabc"}}}]}
        if endpoint == "playlistItems":
            token = q.get("pageToken", [""])[0]
            ids = ["vid00003", "vid00004"] if token == "NEXT" else ["vid00001", "vid00002"]
            out = {"items": [{"contentDetails": {"videoId": i}} for i in ids]}
            if not token:
                out["nextPageToken"] = "NEXT"
            return out
        if endpoint == "videos":
            ids = q["id"][0].split(",")
            return {"items": [video(i, "live" if i in self.live_ids else "none", i not in self.no_thumb)
                              for i in ids if i not in self.missing]}
        raise AssertionError(endpoint)

    def count(self, endpoint):
        return sum(1 for e, _ in self.calls if e == endpoint)


@override_settings(YOUTUBE_API_KEY="test-key", YOUTUBE_CHANNEL_ID="UC_test")
class YouTubeServiceTests(TestCase):
    def setUp(self):
        cache.clear()

    def run_with(self, fake, fn):
        with mock.patch.object(YouTubeService, "_http_get", fake):
            return fn()

    def test_results_are_cached_across_calls(self):
        fake = FakeYouTube()
        svc = YouTubeService()
        first = self.run_with(fake, svc.get_sermons)
        second = self.run_with(fake, svc.get_sermons)
        self.assertEqual([v["video_id"] for v in first["items"]], ["vid00001", "vid00002"])
        self.assertEqual(first["items"], second["items"])
        self.assertEqual(fake.count("playlistItems"), 1)
        self.assertEqual(fake.count("channels"), 1)

    def test_pagination_token_supports_archive_beyond_first_page(self):
        fake = FakeYouTube()
        svc = YouTubeService()
        page1 = self.run_with(fake, svc.get_sermons)
        page2 = self.run_with(fake, lambda: svc.get_sermons(page_token=page1["next_page_token"]))
        self.assertEqual([v["video_id"] for v in page2["items"]], ["vid00003", "vid00004"])

    def test_stale_cache_served_when_api_fails(self):
        fake = FakeYouTube()
        svc = YouTubeService()
        self.run_with(fake, svc.get_sermons)
        cache.delete(f"yt:page:UC_test:12:first")  # fresh copy expired, stale copy remains

        def boom(self_, url):
            raise urllib.error.URLError("down")

        page = self.run_with(boom, svc.get_sermons)
        self.assertTrue(page["stale"])
        self.assertEqual(len(page["items"]), 2)

    def test_quota_error_is_graceful_and_blocks_hammering(self):
        err = urllib.error.HTTPError("u", 403, "Forbidden", {}, io.BytesIO(b'{"error":{"errors":[{"reason":"quotaExceeded"}]}}'))
        calls = []

        def quota(self_, url):
            calls.append(url)
            raise err

        svc = YouTubeService()
        page = self.run_with(quota, svc.get_sermons)
        self.assertEqual(page["items"], [])
        self.assertTrue(page["error"])
        n = len(calls)
        self.run_with(quota, svc.get_sermons)
        self.assertEqual(len(calls), n)  # blocked: no new HTTP calls during cool-down

    def test_missing_thumbnail_and_unavailable_video(self):
        fake = FakeYouTube(missing=["vid00002"], no_thumb=["vid00001"])
        page = self.run_with(fake, YouTubeService().get_sermons)
        self.assertEqual([v["video_id"] for v in page["items"]], ["vid00001"])
        self.assertEqual(page["items"][0]["thumbnail"], "")

    def test_no_api_key_does_not_raise(self):
        svc = YouTubeService(api_key="")
        self.assertEqual(svc.get_sermons()["items"], [])
        self.assertEqual(svc.get_live_status()["live"], None)

    def test_live_detected_then_disappears_when_broadcast_ends(self):
        svc = YouTubeService()
        live = FakeYouTube(live_ids=["vid00001"])
        self.assertEqual(self.run_with(live, svc.get_live_status)["live"]["video_id"], "vid00001")
        self.assertEqual(live.count("videos"), 1)
        self.run_with(live, svc.get_live_status)
        self.assertEqual(live.count("videos"), 1)  # cached for the live TTL
        cache.delete("yt:live:UC_test")  # TTL elapsed
        ended = FakeYouTube()
        self.assertIsNone(self.run_with(ended, svc.get_live_status)["live"])

    def test_stale_live_status_never_keeps_banner_up(self):
        svc = YouTubeService()
        self.run_with(FakeYouTube(live_ids=["vid00001"]), svc.get_live_status)
        cache.delete("yt:live:UC_test")

        def boom(self_, url):
            raise urllib.error.URLError("down")

        self.assertIsNone(self.run_with(boom, svc.get_live_status)["live"])


@override_settings(YOUTUBE_API_KEY="test-key", YOUTUBE_CHANNEL_ID="UC_test")
class SermonPagesTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_live_banner_on_public_pages_and_not_in_dashboard(self):
        fake = FakeYouTube(live_ids=["vid00001"])
        with mock.patch.object(YouTubeService, "_http_get", fake):
            html = self.client.get(reverse("core:home")).content.decode()
            self.assertIn("LIVE NOW", html)
            self.assertIn("https://www.youtube.com/watch?v=vid00001", html)
            self.assertEqual(self.client.get(reverse("sermons:live_status")).json()["live"]["video_id"], "vid00001")

    def test_sermon_pages_render_and_share_cache(self):
        fake = FakeYouTube()
        with mock.patch.object(YouTubeService, "_http_get", fake):
            self.assertContains(self.client.get(reverse("sermons:list")), "Title vid00001")
            self.assertContains(self.client.get(reverse("sermons:detail", args=["vid00001"])), "Title vid00001")
            self.assertContains(self.client.get(reverse("core:home")), "Title vid00001")
        self.assertEqual(fake.count("channels"), 1)

    def test_hidden_sermon_is_not_shown(self):
        from sermons.models import SermonNote
        SermonNote.objects.create(video_id="vid00001", is_hidden=True)
        with mock.patch.object(YouTubeService, "_http_get", FakeYouTube()):
            html = self.client.get(reverse("sermons:list")).content.decode()
        self.assertNotIn("Title vid00001", html)
        self.assertIn("Title vid00002", html)

    def test_invalid_video_id_404(self):
        with mock.patch.object(YouTubeService, "_http_get", FakeYouTube(missing=["bad_id_123"])):
            self.assertEqual(self.client.get(reverse("sermons:detail", args=["bad_id_123"])).status_code, 404)


class LiveRecordingTests(TestCase):
    """Recordings of finished live streams stay off the public lists unless an admin shows one."""

    def vids(self):
        return [
            {"video_id": "edited0001", "live_status": "none", "actual_start": "", "actual_end": ""},
            {"video_id": "stream0001", "live_status": "none",
             "actual_start": "2026-12-13T10:00:00Z", "actual_end": "2026-12-13T12:10:00Z"},
            {"video_id": "livenow001", "live_status": "live", "actual_start": "2026-12-20T10:00:00Z", "actual_end": ""},
            {"video_id": "upcoming01", "live_status": "upcoming", "actual_start": "", "actual_end": ""},
            {"video_id": "oldcache01"},  # cached before these keys existed
        ]

    def ids(self):
        from sermons.views import overlay_notes
        return [v["video_id"] for v in overlay_notes(self.vids())]

    def test_finished_stream_is_held_back_by_default(self):
        self.assertEqual(self.ids(), ["edited0001", "livenow001", "upcoming01", "oldcache01"])

    def test_admin_can_show_a_recording(self):
        from sermons.models import SermonNote
        SermonNote.objects.create(video_id="stream0001", show_live_recording=True)
        self.assertIn("stream0001", self.ids())

    def test_hidden_still_wins_over_show(self):
        from sermons.models import SermonNote
        SermonNote.objects.create(video_id="stream0001", show_live_recording=True, is_hidden=True)
        self.assertNotIn("stream0001", self.ids())

    def test_a_note_without_the_tick_does_not_show_it(self):
        from sermons.models import SermonNote
        SermonNote.objects.create(video_id="stream0001", speaker="Gentle Donald")
        self.assertNotIn("stream0001", self.ids())

    def test_form_and_api_carry_the_switch(self):
        from api.admin_serializers import SermonNoteSerializer
        from sermons.forms import SermonNoteForm
        self.assertIn("show_live_recording", SermonNoteForm().fields)
        self.assertIn("show_live_recording", SermonNoteSerializer().fields)


class _StubService:
    """Stands in for the YouTube service so the pages can be tested without the network."""

    def __init__(self, items):
        self.items = items

    def get_sermons(self, page_token="", page_size=12):
        return {"items": list(self.items), "next_page_token": "", "prev_page_token": "", "stale": False, "error": ""}

    def get_video(self, video_id):
        return next((v for v in self.items if v["video_id"] == video_id), None)

    def get_live_status(self):
        return {"live": None, "upcoming": None, "stale": False}


def _full(vid, title, **extra):
    base = {"video_id": vid, "title": title, "description": "", "thumbnail": "", "published_at": "2026-12-13T12:00:00Z",
            "watch_url": f"https://www.youtube.com/watch?v={vid}", "embed_url": f"https://www.youtube.com/embed/{vid}",
            "duration": "29:05", "view_count": 3, "live_status": "none", "is_live": False,
            "scheduled_start": "", "actual_start": "", "actual_end": ""}
    return {**base, **extra}


class LiveRecordingPagesTests(TestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model
        User = get_user_model()
        self.admin = User.objects.create_user(username="sa", email="sa@example.org", password="x",
                                              role=User.Role.SUPER_ADMIN)
        self.stub = _StubService([
            _full("edited0001", "Edited message"),
            _full("stream0001", "Whole Sunday stream",
                  actual_start="2026-12-13T10:00:00Z", actual_end="2026-12-13T12:10:00Z"),
        ])
        patches = [mock.patch(target, return_value=self.stub) for target in (
            "sermons.views.get_service", "sermons.views_admin.get_service",
            "sermons.context_processors.get_service", "api.views.get_service")]
        for patch in patches:
            try:
                patch.start()
                self.addCleanup(patch.stop)
            except AttributeError:
                pass

    def test_public_pages_and_app_leave_the_recording_out(self):
        page = self.client.get(reverse("sermons:list"))
        self.assertContains(page, "Edited message")
        self.assertNotContains(page, "Whole Sunday stream")
        self.assertEqual(self.client.get(reverse("sermons:detail", args=["stream0001"])).status_code, 404)
        self.assertEqual(self.client.get(reverse("sermons:detail", args=["edited0001"])).status_code, 200)

    def test_dashboard_marks_it_and_the_tick_shows_it(self):
        self.client.force_login(self.admin)
        listing = self.client.get(reverse("sermons_admin:list"))
        self.assertContains(listing, "Whole Sunday stream")
        self.assertContains(listing, "Hidden · live recording", count=1)
        edit = reverse("sermons_admin:edit", args=["stream0001"])
        self.assertContains(self.client.get(edit), "Show this live recording")
        # The tick is only offered on a live recording.
        self.assertNotContains(self.client.get(reverse("sermons_admin:edit", args=["edited0001"])), "Show this live recording")
        self.client.post(edit, {"speaker": "", "series": "", "notes": "", "show_live_recording": "on"})
        self.assertNotContains(self.client.get(reverse("sermons_admin:list")), "Hidden · live recording")
        self.assertContains(self.client.get(reverse("sermons:list")), "Whole Sunday stream")


class _PagedStub(_StubService):
    """Two pages: the first holds only live recordings, the second an edited message."""

    def get_sermons(self, page_token="", page_size=12):
        if page_token == "P2":
            items, nxt, prev = [_full("edited0002", "Older edited message")], "", "P1"
        else:
            items, nxt, prev = [_full(f"stream00{i:02d}", f"Stream {i}", actual_start="2026-12-13T10:00:00Z")
                                for i in range(4)], "P2", ""
        return {"items": items, "next_page_token": nxt, "prev_page_token": prev, "stale": False, "error": ""}


class RunOfRecordingsTests(TestCase):
    """A run of recordings at the top of the channel must not empty the public pages."""

    def setUp(self):
        stub = _PagedStub([])
        for target in ("sermons.views.get_service", "core.views.get_service", "api.views.get_service",
                       "sermons.context_processors.get_service"):
            patch = mock.patch(target, return_value=stub)
            patch.start()
            self.addCleanup(patch.stop)

    def test_helper_moves_on_to_the_next_page(self):
        from sermons.views import visible_sermons
        page, items = visible_sermons(_PagedStub([]))
        self.assertEqual([v["video_id"] for v in items], ["edited0002"])
        self.assertEqual(page["next_page_token"], "")
        self.assertEqual(page["prev_page_token"], "")   # nothing newer than where the visitor started
        # It gives up after the allowed number of extra pages instead of looping.
        self.assertEqual(visible_sermons(_PagedStub([]), extra_pages=0)[1], [])

    def test_sermons_page_home_page_and_app_still_show_a_message(self):
        self.assertContains(self.client.get(reverse("sermons:list")), "Older edited message")
        self.assertContains(self.client.get(reverse("core:home")), "Older edited message")
        data = self.client.get("/api/v1/sermons/").json()
        self.assertEqual([v["video_id"] for v in data["results"]], ["edited0002"])
