"""Public website views (standard Django views + templates)."""
from datetime import datetime, time, timedelta
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from django.contrib import messages
from django.db.models import Count, Q
from django.conf import settings
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View
from django.views.decorators.http import require_POST
from django.views.generic import TemplateView

from church.models import Branch, Devotional, Event, GalleryImage, Ministry, PraiseReport, Pastor
from sermons.views import overlay_notes, visible_sermons
from sermons.youtube import get_service

from .forms import CellSignupForm, ContactForm, PublicPrayerForm, PublicPraiseForm, ShuttleRequestForm, VisitForm
from .shuttle_pickups import pickup_groups
from .shuttle_sheet import send_booking
from .spotlight import spotlight_event


def public_events():
    return Event.objects.filter(status="confirmed").select_related("branch")


def robots_txt(request):
    """Tell search engines what to skip and where the sitemap is."""
    scheme = "http" if settings.DEBUG else "https"
    lines = [
        "User-agent: *",
        "Disallow: /portal/",
        "Disallow: /accounts/",
        "Disallow: /api/",
        "Disallow: /django-admin/",
        "",
        f"Sitemap: {scheme}://{request.get_host()}{reverse('sitemap')}",
    ]
    return HttpResponse("\n".join(lines) + "\n", content_type="text/plain; charset=utf-8")


# Google Search Console proves who runs the site by fetching a small file it names itself.
GOOGLE_VERIFICATION_FILES = ("googlef505a03572e10c45.html",)


def google_site_verification(request, filename):
    if filename not in GOOGLE_VERIFICATION_FILES:
        raise Http404
    return HttpResponse(f"google-site-verification: {filename}", content_type="text/html; charset=utf-8")


def todays_devotional():
    return Devotional.objects.filter(is_published=True, date__lte=timezone.localdate()).first()


@require_POST
def cookie_preferences(request):
    """Remember whether optional, first-party analytics may be counted."""
    choice = request.POST.get("choice")
    if choice not in {"accepted", "rejected", "reset"}:
        return redirect("core:home")

    response = redirect("core:home")
    referer = request.META.get("HTTP_REFERER", "")
    if url_has_allowed_host_and_scheme(referer, allowed_hosts={request.get_host()}):
        response = redirect(referer)
    if choice == "reset":
        response.delete_cookie("kp_cookie_consent", path="/", samesite="Lax")
    else:
        response.set_cookie(
            "kp_cookie_consent",
            choice,
            max_age=60 * 60 * 24 * 365,
            secure=request.is_secure(),
            httponly=True,
            samesite="Lax",
            path="/",
        )
    return response


class Page(TemplateView):
    nav = ""

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        ctx["nav"] = self.nav
        return ctx


class HomeView(Page):
    template_name = "website/index.html"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        # Take the same first page the Sermons page uses, then keep the newest four that may be shown.
        sermons = visible_sermons(get_service(), page_size=12)[1][:4]
        now = timezone.now()
        today = timezone.localdate()
        upcoming_events = []
        countdown_events = []
        # Compare against the start of today as a full date and time. A date-only
        # lookup (start_at__date) needs the database's time zone tables, which the
        # live MySQL server does not have, so one-off events were being left out.
        start_of_today = timezone.make_aware(datetime.combine(today, time.min))
        scheduled = public_events().filter(
            Q(start_at__gte=start_of_today) | ~Q(repeat=Event.Repeat.NONE)
        )
        for event in scheduled:
            if event.repeat == Event.Repeat.NONE and timezone.localtime(event.start_at).date() == today:
                # Keep today's scheduled event visible for the full calendar day.
                occurrence = event.start_at
            else:
                occurrence = event.next_service_occurrence(after=now)
            if not occurrence:
                continue
            event.start_at = occurrence
            event.is_weekly = event.repeat == Event.Repeat.WEEKLY
            event.is_daily = event.repeat == Event.Repeat.DAILY
            upcoming_events.append(event)
            if event.online_only:
                continue
            next_occurrence = event.next_service_occurrence(after=now)
            occurrences_to_show = (365 if event.repeat == Event.Repeat.DAILY else
                                   52 if event.repeat == Event.Repeat.WEEKLY else
                                   24 if event.repeat == Event.Repeat.MONTHLY else 1)
            for _ in range(occurrences_to_show):
                if not next_occurrence:
                    break
                countdown_events.append({
                    "title": event.title,
                    "start_at": next_occurrence.isoformat(),
                })
                if event.repeat == Event.Repeat.NONE:
                    break
                next_occurrence = event.next_service_occurrence(after=next_occurrence + timedelta(seconds=1))
        countdown_events.sort(key=lambda item: item["start_at"])

        ctx.update(
            sermons=sermons,
            events=sorted(upcoming_events, key=lambda event: event.start_at)[:4],
            weekly_events=public_events().filter(repeat=Event.Repeat.WEEKLY).order_by("start_at"),
            countdown_events=countdown_events,
            spotlight=spotlight_event(now),
            next_event=countdown_events[0] if countdown_events else None,
            site_timezone=timezone.get_current_timezone_name(),
            devotional=todays_devotional(),
            praise=PraiseReport.objects.filter(status="published")[:3],
            branches=Branch.objects.filter(is_active=True)[:3],
            branch_total=Branch.objects.filter(is_active=True).count(),
            ministries=Ministry.objects.filter(is_active=True).select_related("branch")[:6],
            campus_gallery=campus_gallery(),
        )
        return ctx


def campus_gallery(per_campus=5):
    """Homepage gallery strip: an "All" group, then one group per active campus that has photos,
    up to `per_campus` photos each. "All" is a mix: the newest photo from each campus first, so
    every campus is represented (up to six campuses), then their next photos in turn, then photos
    with no campus. Two queries, whatever the number of campuses."""
    from django.db.models import F, Window
    from django.db.models.functions import RowNumber

    newest = [F("uploaded_at").desc(), F("pk").desc()]
    latest = list(GalleryImage.objects.order_by("-uploaded_at", "-pk")[: per_campus * 2])
    if not latest:
        return []
    ranked = (
        GalleryImage.objects.filter(branch__is_active=True)
        .select_related("branch")
        .annotate(rank=Window(RowNumber(), partition_by=F("branch_id"), order_by=newest))
        .filter(rank__lte=per_campus)
        .order_by("branch__name", "-uploaded_at", "-pk")
    )
    campuses = {}
    for photo in ranked:
        campuses.setdefault(photo.branch.name, []).append(photo)
    size = max(per_campus, min(len(campuses), 6))
    by_recency = sorted(campuses.values(), key=lambda photos: (photos[0].uploaded_at, photos[0].pk), reverse=True)
    mixed = [photos[i] for i in range(per_campus) for photos in by_recency if i < len(photos)][:size]
    seen = {p.pk for p in mixed}
    mixed += [p for p in latest if p.pk not in seen][: size - len(mixed)]
    groups = [{"name": name, "campus": True, "photos": photos} for name, photos in campuses.items()]
    groups.sort(key=lambda g: -len(g["photos"]))  # fullest campus first; ties stay alphabetical
    return [{"name": "All", "campus": False, "photos": mixed}] + groups


class AboutView(Page):
    template_name = "website/about.html"
    nav = "about"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        ctx["pastors"] = Pastor.objects.filter(is_active=True)
        # Prayer link: the online prayer event set up in the dashboard (Events).
        ctx["prayer_event"] = public_events().filter(online_only=True, title__icontains="prayer").first()
        ctx.setdefault("cell_form", CellSignupForm())
        ctx["cell_done"] = self.request.GET.get("cell") == "thanks"
        return ctx

    def post(self, request, *args, **kwargs):
        form = CellSignupForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, "Thank you. Your details have been received and someone will be in touch about a cell near you.")
            return redirect(reverse("core:about") + "?cell=thanks#cell")
        return self.render_to_response(self.get_context_data(cell_form=form))


class EvangelismView(Page):
    template_name = "website/evangelism.html"
    nav = "evangelism"


class GalleryView(Page):
    template_name = "website/gallery.html"
    nav = "gallery"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        # The whole gallery is rendered once; category / location / search filters and
        # the progressive reveal run client-side so filtering never reloads the page.
        ctx.update(
            photos=GalleryImage.objects.select_related("branch").order_by("-uploaded_at", "-pk"),
            # Campus chips: only campuses that have photos, the fullest first.
            branches=Branch.objects.annotate(photo_total=Count("gallery_images")).filter(photo_total__gt=0).order_by("-photo_total", "name"),
            gallery_categories=GalleryImage.Category.choices,
        )
        return ctx


class GiveView(Page):
    template_name = "website/give.html"


class LocationsView(Page):
    template_name = "website/locations.html"
    nav = "locations"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        ctx["branches"] = Branch.objects.filter(is_active=True)
        return ctx


class MinistriesView(Page):
    template_name = "website/ministries.html"
    nav = "ministries"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        ctx["ministries"] = Ministry.objects.filter(is_active=True).select_related("branch")
        return ctx


class MinistryDetailView(Page):
    template_name = "website/ministry-detail.html"
    nav = "ministries"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        ctx["ministry"] = get_object_or_404(
            Ministry.objects.filter(is_active=True).select_related("branch", "leader"),
            pk=self.kwargs["pk"],
        )
        return ctx


class EventsView(Page):
    template_name = "website/events.html"
    nav = "events"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        branch = self.request.GET.get("branch")
        now = timezone.now()
        events = public_events().filter(Q(start_at__gte=now) | ~Q(repeat=Event.Repeat.NONE))
        if branch and branch.isascii() and branch.isdigit():
            events = events.filter(Q(branch_id=branch) | Q(branch__isnull=True))

        upcoming = []
        for event in events.select_related("branch"):
            after = max(now, event.start_at) if event.repeat != Event.Repeat.NONE else now
            occurrence = event.next_service_occurrence(after=after)
            if occurrence:
                event.start_at = occurrence
                upcoming.append(event)
        upcoming.sort(key=lambda event: event.start_at)

        ctx.update(events=upcoming, branches=Branch.objects.filter(is_active=True), branch_filter=branch or "")
        return ctx


def event_detail(request, pk):
    event = get_object_or_404(public_events(), pk=pk)
    now = timezone.now()
    if event.repeat != Event.Repeat.NONE:
        anchored_start = event.start_at
        occurrence = event.next_service_occurrence(after=max(now, anchored_start))
        if occurrence:
            if event.end_at:
                event.end_at = occurrence + (event.end_at - anchored_start)
            event.start_at = occurrence

    others = public_events().filter(
        Q(start_at__gte=now) | ~Q(repeat=Event.Repeat.NONE)
    ).exclude(pk=pk).select_related("branch")
    upcoming_others = []
    for other in others:
        after = max(now, other.start_at) if other.repeat != Event.Repeat.NONE else now
        occurrence = other.next_service_occurrence(after=after)
        if occurrence:
            other.start_at = occurrence
            upcoming_others.append(other)
    upcoming_others.sort(key=lambda other: other.start_at)
    upcoming_others = upcoming_others[:3]
    is_teen_cell = "teen" in event.title.casefold() and "cell" in event.title.casefold()
    template_name = "website/teen-cell-event.html" if is_teen_cell else "website/event.html"
    return render(request, template_name, {
        "event": event,
        "others": upcoming_others,
        "nav": "events",
        "is_teen_cell": is_teen_cell,
    })


class DevotionalsView(Page):
    template_name = "website/devotionals.html"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        today = todays_devotional()
        ctx.update(today=today,
                   archive=Devotional.objects.filter(is_published=True, date__lte=timezone.localdate())
                   .exclude(pk=today.pk if today else None)[:12])
        return ctx

def DevotionalDetail(request, pk):
    devotional = get_object_or_404(
        Devotional,
        pk=pk,
        is_published=True
    )

    alldevotionals = Devotional.objects.filter(
        is_published=True
    ).exclude(
        pk=pk
    ).order_by('-date')[:20]

    return render(request, "website/devotional-detail.html", {
        "devotional": devotional,
        "alldevotionals": alldevotionals,
    })

class FormPage(View):
    """Public form -> save -> message -> redirect (post/redirect/get)."""

    template_name = ""
    form_class = None
    success_message = "Thank you!"
    success_url = ""
    nav = ""
    extra = None

    def get_form(self, data=None):
        return self.form_class(data)

    def ctx(self, form):
        return {"form": form, "nav": self.nav, **(self.extra() if self.extra else {})}

    def get(self, request):
        return render(request, self.template_name, self.ctx(self.get_form()))

    def save(self, request, form):
        obj = form.save(commit=False)
        self.prepare(request, obj)
        obj.save()
        return obj

    def prepare(self, request, obj):
        pass

    def post(self, request):
        form = self.get_form(request.POST)
        if form.is_valid():
            self.save(request, form)
            messages.success(request, self.success_message)
            return redirect(self.success_url)
        return render(request, self.template_name, self.ctx(form))


class ContactView(FormPage):
    template_name = "website/contact.html"
    form_class = ContactForm
    success_message = "Thanks for reaching out. We'll get back to you soon."
    success_url = "core:contact"
    nav = "contact"


class NewHereView(FormPage):
    template_name = "website/new-here.html"
    form_class = VisitForm
    success_message = "We can't wait to meet you! Someone from the church will be in touch."
    success_url = "core:new_here"

    def prepare(self, request, obj):
        obj.kind = "visit"
        obj.subject = "Plan a visit"


class ShuttleView(FormPage):
    template_name = "website/shuttle.html"
    form_class = ShuttleRequestForm
    success_message = "Thanks — your shuttle request has been received. Our team will be in touch."
    success_url = "core:shuttle"
    nav = "shuttle"

    def ctx(self, form):
        branches = list(Branch.objects.filter(is_active=True))
        for branch in branches:
            branch.pickup_groups = pickup_groups(branch)
        return {**super().ctx(form), "branches": branches, "pickup_data": form.pickup_data()}

    def prepare(self, request, obj):
        obj.kind = "shuttle"
        obj.subject = "Shuttle request"

    def save(self, request, form):
        obj = super().save(request, form)
        send_booking(obj, form.cleaned_data.get("pickup_summary", ""), form.cleaned_data.get("passengers", 1))
        return obj


class PrayerView(FormPage):
    template_name = "website/prayer.html"
    form_class = PublicPrayerForm
    success_message = "Your request has been received. Our prayer team is standing with you."
    success_url = "core:prayer"

    def prepare(self, request, obj):
        if request.user.is_authenticated:
            obj.user = request.user
            obj.name = obj.name or request.user.display_name


class PraiseView(FormPage):
    template_name = "website/praise.html"
    form_class = PublicPraiseForm
    success_message = "Thank you for sharing! Your praise report will appear once it has been reviewed."
    success_url = "core:praise"

    def extra(self):
        return {"reports": PraiseReport.objects.filter(status="published")[:12]}

    def prepare(self, request, obj):
        if request.user.is_authenticated:
            obj.user = request.user
            obj.name = obj.name or request.user.display_name


def subscribe(request):
    """Subscribe once and return inline-friendly feedback to the footer form."""
    from django.core.validators import validate_email
    from django.core.exceptions import ValidationError
    from django.db import transaction
    from django.utils.http import url_has_allowed_host_and_scheme
    from church.models import ContactMessage, NewsletterSubscriber

    wants_json = "application/json" in request.headers.get("Accept", "")

    def finish(result, message, status=200):
        if wants_json:
            return JsonResponse({"result": result, "message": message}, status=status)

        target = request.META.get("HTTP_REFERER", "")
        if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
            parts = urlsplit(target)
            query = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
                     if key != "newsletter"]
            query.append(("newsletter", result))
            return redirect(urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), "newsletter")))
        return redirect("core:home")

    if request.method != "POST":
        return redirect("core:home")
    email = (request.POST.get("email") or "").strip().lower()
    try:
        validate_email(email)
    except ValidationError:
        return finish("invalid", "Please enter a valid email address.", status=400)

    with transaction.atomic():
        subscriber, created = NewsletterSubscriber.objects.get_or_create(email=email)
        if created:
            ContactMessage.objects.create(kind=ContactMessage.Kind.SUBSCRIBE, email=email, name="Subscriber")

    if created:
        return finish("subscribed", "Thanks — you’re on the list.")
    return finish("already-subscribed", "You’re already subscribed with this email.")
