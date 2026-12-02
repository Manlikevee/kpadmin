from datetime import timedelta

from django.utils import timezone

from church.models import Event
from .youtube import get_service


def live_stream(request):
    """Expose scheduled online event and live broadcast banners to public pages."""
    if request.path.startswith(("/portal", "/api", "/django-admin", "/static", "/media")):
        return {}
    poll_start = poll_end = ""
    now = timezone.now()
    online_event = None
    try:
        online_candidates = []
        for event in Event.objects.filter(
            status=Event.Status.CONFIRMED,
            online_only=True,
        ).only("title", "start_at", "end_at", "repeat", "online_url"):
            duration = (event.end_at - event.start_at) if event.end_at else timedelta(hours=2)
            occurrence = (event.start_at if event.repeat == Event.Repeat.NONE else
                          event.next_service_occurrence(after=now - duration))
            if not occurrence:
                continue
            ends_at = occurrence + duration
            show_at = occurrence
            if ends_at >= now:
                online_candidates.append((occurrence, ends_at, show_at, event))
        if online_candidates:
            start, end, show_at, event = min(online_candidates, key=lambda item: item[0])
            online_event = {
                "title": event.title,
                "online_url": event.online_url,
                "start_at": start,
                "start_iso": start.isoformat(),
                "end_iso": end.isoformat(),
                "show_iso": show_at.isoformat(),
                "is_active": show_at <= now <= end,
                "has_started": start <= now,
            }

        candidates = []
        service_events = Event.objects.filter(
            status=Event.Status.CONFIRMED,
            kind=Event.Kind.SERVICE,
            online_only=False,
        ).only("start_at", "end_at", "repeat")
        for event in service_events:
            duration = (event.end_at - event.start_at) if event.end_at else timedelta(hours=3)
            occurrence = event.next_service_occurrence(after=now - duration)
            if occurrence:
                end = occurrence + duration
                if end >= now:
                    candidates.append((occurrence, end))
        if candidates:
            start, end = min(candidates, key=lambda pair: pair[0])
            poll_start = (start - timedelta(minutes=30)).isoformat()
            poll_end = end.isoformat()
    except Exception:
        # A missing event schedule should not prevent the public page rendering.
        pass
    try:
        status = get_service().get_live_status()
    except Exception:  # the banner must never break a page
        return {"online_event": online_event, "live_poll_start": poll_start, "live_poll_end": poll_end}
    upcoming = status.get("upcoming")
    return {
        "live_stream": status.get("live"),
        "upcoming_stream": upcoming,
        "online_event": online_event,
        "live_poll_start": poll_start,
        "live_poll_end": poll_end,
    }
