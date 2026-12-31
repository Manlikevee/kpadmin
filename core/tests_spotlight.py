from datetime import timedelta
from unittest import mock

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from church.models import Event
from core.spotlight import spotlight_event


def make_event(title, starts_in, flyer="events/2026/12/flyer.jpg", **extra):
    extra.setdefault("status", Event.Status.CONFIRMED)
    return Event.objects.create(title=title, start_at=timezone.now() + starts_in, flyer=flyer, **extra)


class SpotlightRuleTests(TestCase):
    def test_one_off_event_with_a_flyer_is_picked(self):
        event = make_event("Cross Over Service", timedelta(days=1))
        self.assertEqual(spotlight_event(), event)

    def test_nothing_without_a_flyer(self):
        make_event("No flyer", timedelta(days=1), flyer="")
        self.assertIsNone(spotlight_event())

    def test_repeating_events_are_never_picked(self):
        for repeat in (Event.Repeat.WEEKLY, Event.Repeat.DAILY, Event.Repeat.MONTHLY):
            make_event(f"Every {repeat}", timedelta(days=1), repeat=repeat)
        self.assertIsNone(spotlight_event())

    def test_draft_cancelled_and_online_only_are_never_picked(self):
        make_event("Draft", timedelta(days=1), status=Event.Status.DRAFT)
        make_event("Cancelled", timedelta(days=1), status=Event.Status.CANCELLED)
        make_event("Online", timedelta(days=1), online_only=True)
        self.assertIsNone(spotlight_event())

    def test_the_soonest_one_wins(self):
        make_event("Later", timedelta(days=9))
        soon = make_event("Sooner", timedelta(days=2))
        self.assertEqual(spotlight_event(), soon)

    def test_stays_during_the_event_then_drops_off(self):
        event = make_event("Tonight", timedelta(hours=-1))
        self.assertEqual(spotlight_event(), event)                                  # started an hour ago
        self.assertEqual(spotlight_event(timezone.now() + timedelta(hours=4)), event)
        self.assertIsNone(spotlight_event(timezone.now() + timedelta(hours=6)))     # 7 hours after the start

    def test_an_end_time_is_respected(self):
        start = timezone.now() - timedelta(hours=10)
        event = Event.objects.create(title="Long", start_at=start, end_at=start + timedelta(hours=12),
                                     flyer="events/x.jpg", status=Event.Status.CONFIRMED)
        self.assertEqual(spotlight_event(), event)
        self.assertIsNone(spotlight_event(timezone.now() + timedelta(hours=3)))


@mock.patch("core.views.visible_sermons", return_value=(None, []))
@mock.patch("core.views.get_service", return_value=None)
class SpotlightOnHomepageTests(TestCase):
    def test_homepage_shows_the_flyer_title_and_link(self, *_):
        event = make_event("Cross Over <Service>", timedelta(days=1), location="Sample Hall")
        r = self.client.get(reverse("core:home"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'class="kp-spot"')
        self.assertContains(r, event.flyer.url)
        self.assertContains(r, "Cross Over &lt;Service&gt;")
        self.assertNotContains(r, "Cross Over <Service>")
        self.assertContains(r, "Sample Hall")
        self.assertContains(r, reverse("core:event", args=[event.pk]))

    def test_homepage_has_no_spotlight_when_there_is_no_big_event(self, *_):
        make_event("Weekly", timedelta(days=1), repeat=Event.Repeat.WEEKLY)
        r = self.client.get(reverse("core:home"))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, 'class="kp-spot"')


@mock.patch("core.views.visible_sermons", return_value=(None, []))
@mock.patch("core.views.get_service", return_value=None)
class OneOffEventsOnHomepageTests(TestCase):
    """One-off events must reach the countdown and "What's coming up" on every database."""

    def test_one_off_event_is_in_the_countdown_and_the_upcoming_list(self, *_):
        make_event("Weekly thing", timedelta(days=3), flyer="", repeat=Event.Repeat.WEEKLY)
        make_event("Cross Over Service", timedelta(days=1), flyer="")
        r = self.client.get(reverse("core:home"))
        self.assertEqual(r.context["next_event"]["title"], "Cross Over Service")
        self.assertIn("Cross Over Service", [e.title for e in r.context["events"]])

    def test_yesterdays_one_off_event_is_not_shown(self, *_):
        make_event("Old one", timedelta(days=-2), flyer="")
        r = self.client.get(reverse("core:home"))
        self.assertIsNone(r.context["next_event"])
