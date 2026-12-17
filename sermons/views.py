"""Public sermon pages (uses the cached YouTube service)."""
from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET

from .models import SermonNote
from .youtube import get_service


def is_live_recording(video):
    """True for the recording YouTube keeps after a live stream has ended.

    These are usually the whole unedited service, so they stay off the website and app
    until an admin chooses to show one. A stream that is live or scheduled is not a recording.
    """
    return bool(video.get("actual_start")) and video.get("live_status", "none") == "none"


def hidden_as_recording(video, note):
    return is_live_recording(video) and not (note and note.show_live_recording)


def overlay_notes(videos):
    """Attach local metadata and drop videos hidden by an admin or kept back as live recordings."""
    notes = {n.video_id: n for n in SermonNote.objects.filter(video_id__in=[v["video_id"] for v in videos])}
    out = []
    for v in videos:
        note = notes.get(v["video_id"])
        if note and note.is_hidden:
            continue
        if hidden_as_recording(v, note):
            continue
        v = dict(v, speaker=note.speaker if note else "", series=note.series if note else "",
                 featured=bool(note and note.is_featured))
        out.append(v)
    return out


def visible_sermons(svc, page_token="", page_size=12, extra_pages=3):
    """One page of sermons the public may see, as ``(page, items)``.

    When every video on the page is hidden or held back, look at the next few pages too,
    so a run of live-stream recordings never leaves the page empty.
    """
    page = svc.get_sermons(page_token=page_token, page_size=page_size)
    items = overlay_notes(page["items"])
    newer = page.get("prev_page_token", "")
    while not items and page.get("next_page_token") and extra_pages > 0:
        page = svc.get_sermons(page_token=page["next_page_token"], page_size=page_size)
        items = overlay_notes(page["items"])
        extra_pages -= 1
    # "Newer" must lead back from where the visitor asked to be, not into the pages just skipped.
    return {**page, "prev_page_token": newer}, items


def sermon_list(request):
    svc = get_service()
    page, items = visible_sermons(svc, page_token=request.GET.get("page_token", ""), page_size=12)
    return render(request, "website/sermons.html", {
        "sermons": items, "page": page,
        "featured": items[0] if items and not request.GET.get("page_token") else None,
        "nav": "sermons",
    })


def sermon_detail(request, video_id):
    video = get_service().get_video(video_id)
    if not video:
        raise Http404("Sermon not found")
    video = overlay_notes([video])
    if not video:
        raise Http404("Sermon not found")
    related = overlay_notes(get_service().get_sermons(page_size=7)["items"])
    related = [v for v in related if v["video_id"] != video_id][:4]
    return render(request, "website/sermon.html", {"video": video[0], "related": related, "nav": "sermons"})


@require_GET
def live_status(request):
    """Polled by the navbar banner so it disappears when the broadcast ends."""
    status = get_service().get_live_status()
    live = status.get("live")
    upcoming = status.get("upcoming")
    return JsonResponse({
        "live": {"title": live["title"], "watch_url": live["watch_url"], "video_id": live["video_id"]} if live else None,
        "upcoming": {
            "title": upcoming["title"],
            "scheduled_start": upcoming["scheduled_start"],
            "watch_url": upcoming["watch_url"],
            "video_id": upcoming["video_id"],
        } if upcoming else None,
    })
