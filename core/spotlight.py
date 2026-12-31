"""Homepage spotlight: the next big event, shown with its flyer.

A "big event" is a confirmed one-off event (it does not repeat) that has a flyer.
Nothing needs switching on or off: add the event with a flyer and it appears;
when the event is over it drops off by itself.
"""
from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from church.models import Event

# An event with no end time stays in the spotlight this long after it starts.
SHOWN_AFTER_START = timedelta(hours=6)


def spotlight_event(now=None):
    now = now or timezone.now()
    still_on = Q(end_at__gte=now) | Q(end_at__isnull=True, start_at__gte=now - SHOWN_AFTER_START)
    return (Event.objects.filter(status=Event.Status.CONFIRMED, repeat=Event.Repeat.NONE, online_only=False)
            .exclude(flyer="").exclude(flyer__isnull=True)
            .filter(still_on).select_related("branch").order_by("start_at", "pk").first())
