"""Attendance: who may mark it, which services a campus has on a date, and the page itself.

Rules (from the church):
- Main admins, campus admins and follow-up personnel can mark attendance for their own campus.
- Follow-up personnel can finish marking a service until 12 noon the next day (campus time).
  After that, only campus admins and main admins can change it.
- Before the day of a service a member can only be "Confirmed" (or left "Not marked");
  "Present" and "Absent" are for the day itself and afterwards.
"""
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError, transaction
from django.db.models import Count, Max, Q
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views import View

from accounts.access import branches_for, can_manage_branch

from .models import Attendance, Branch, Event, Member, WorkerAssignment

WEEKDAYS = ("mon(day)?", "tue(s|sday)?", "wed(s|nesday)?", "thu(r|rs|rsday)?", "fri(day)?", "sat(urday)?", "sun(day)?")
MAX_DAYS_AHEAD = 366
MAX_DAYS_BACK = 366 * 5
# Campuses outside the site's own time zone, found by words in the campus's
# country, city or name. Anything else uses the site setting (UK time). Daylight
# saving is handled by the zone itself.
FINISH_BY_HOUR = 12  # follow-up personnel may finish yesterday's service until this hour
CAMPUS_TIME_ZONES = (("nigeria", "Africa/Lagos"), ("abuja", "Africa/Lagos"), ("lagos", "Africa/Lagos"))
S = Attendance.Status
BEFORE_SERVICE_STATUSES = (S.CONFIRMED, S.NOT_MARKED)


# ------------------------------------------------------------------ access
def marking_branches(user):
    """Campuses whose attendance this user may mark."""
    if not user.is_authenticated:
        return Branch.objects.none()
    if user.is_super_admin:
        return Branch.objects.all()
    ids = set()
    if user.is_branch_admin:
        ids.update(branches_for(user).values_list("pk", flat=True))
    if user.is_follow_up:
        ids.update(WorkerAssignment.objects.filter(user=user, is_active=True).values_list("branch_id", flat=True))
    return Branch.objects.filter(pk__in=ids)


def can_mark(user, branch):
    return marking_branches(user).filter(pk=branch.pk).exists()


def can_correct_past(user, branch):
    """Only main admins and the campus's own admins may change a past service."""
    return can_manage_branch(user, branch)


def can_change(user, branch, service_date, today=None):
    today = today or campus_today(branch)
    if service_date < today and not finishing_yesterday(branch, service_date):
        return can_correct_past(user, branch)
    return can_mark(user, branch)


def campus_now(branch):
    """The current date and time on the campus's own clock."""
    text = f"{branch.country} {branch.city} {branch.name}".lower()
    zone = next((tz for word, tz in CAMPUS_TIME_ZONES if word in text), None)
    if zone is None:
        return timezone.localtime(timezone.now())
    return timezone.now().astimezone(ZoneInfo(zone))


def campus_today(branch):
    """Today's date on the campus's own clock."""
    return campus_now(branch).date()


def finishing_yesterday(branch, service_date):
    """True while yesterday's service can still be finished by the people who mark it."""
    now = campus_now(branch)
    return service_date == now.date() - timedelta(days=1) and now.hour < FINISH_BY_HOUR


# ---------------------------------------------------------------- services
def fixed_weekdays(branch):
    """Weekday numbers (Monday = 0) named in the campus's 'service times' text."""
    text = (branch.service_times or "").lower()
    return [i for i, name in enumerate(WEEKDAYS) if re.search(rf"\b{name}s?\b", text)]


def event_occurs_on(event, day):
    start = timezone.localtime(event.start_at).date()
    if event.repeat == Event.Repeat.NONE:
        end = timezone.localtime(event.end_at).date() if event.end_at else start
        return start <= day <= end
    if day < start:
        return False
    if event.repeat == Event.Repeat.DAILY:
        return True
    if event.repeat == Event.Repeat.WEEKLY:
        return day.weekday() == start.weekday()
    if event.repeat == Event.Repeat.MONTHLY:
        return day.day == start.day
    return False


def events_on(branch, day):
    """Events from the Events list (this campus's and the all-campus ones) that fall on ``day``."""
    qs = (Event.objects.filter(Q(branch=branch) | Q(branch__isnull=True))
          .exclude(status=Event.Status.CANCELLED).order_by("start_at"))
    found = [e for e in qs if event_occurs_on(e, day)]
    found.sort(key=lambda e: (e.kind != Event.Kind.SERVICE, timezone.localtime(e.start_at).time()))
    return found


def regular_name(day):
    return f"{day:%A} service"


def service_options(branch, day):
    """Everything attendance can be taken for at this campus on this date."""
    options = [{"key": f"event-{e.pk}", "name": e.title, "event": e, "label": f"{e.title} (from Events)"}
               for e in events_on(branch, day)]
    usual = day.weekday() in fixed_weekdays(branch)
    regular = {"key": Attendance.REGULAR, "name": regular_name(day), "event": None,
               "label": f"{regular_name(day)} (regular service)"}
    # The campus's fixed day leads on its own day; otherwise events from the list lead.
    return [regular] + options if usual or not options else options + [regular]


def recent_service_dates(branch, today, count=6):
    """The campus's latest fixed service days, newest first, ending today."""
    days = fixed_weekdays(branch)
    if not days:
        return []
    out, day = [], today
    while len(out) < count:
        if day.weekday() in days:
            out.append(day)
        day -= timedelta(days=1)
    return out


def parse_day(value, default):
    try:
        return datetime.strptime(value or "", "%Y-%m-%d").date()
    except ValueError:
        return default


def attendance_summary(member, branches=None):
    """Totals and latest records for the member's page.

    ``branches`` limits it to the campuses the viewer may see, so a member who moved
    campus does not show their old campus's records to the new one.
    """
    marked = member.attendance.exclude(status=S.NOT_MARKED)
    if branches is not None:
        marked = marked.filter(branch__in=branches)
    records = marked.select_related("branch", "marked_by").order_by("-service_date", "-marked_at")
    counts = {row["status"]: row["n"] for row in marked.order_by().values("status").annotate(n=Count("pk"))}
    return {
        "records": records[:60],
        "total": sum(n for status, n in counts.items() if status != S.NOT_MARKED),
        "present": counts.get(S.PRESENT, 0),
        "absent": counts.get(S.ABSENT, 0),
        "confirmed": counts.get(S.CONFIRMED, 0),
    }


# -------------------------------------------------------------------- page
class AttendanceView(LoginRequiredMixin, View):
    """Pick a campus, date and service, then mark each member."""

    template_name = "dashboard/attendance.html"

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            self.branches = marking_branches(request.user).order_by("name")
            is_staff = request.user.is_super_admin or request.user.is_branch_admin or request.user.is_follow_up
            if not is_staff:
                raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def selection(self, data, strict=False):
        """Resolve campus, date and service from the query string or form.

        ``strict`` (used when saving) never guesses: a bad date or a service that
        is no longer offered gives ``None`` instead of a fallback.
        """
        today = timezone.localdate()
        branch = None
        if data.get("branch"):
            raw = str(data["branch"])
            branch = self.branches.filter(pk=int(raw)).first() if raw.isascii() and raw.isdigit() and len(raw) < 10 else None
            if branch is None:
                raise PermissionDenied
        elif self.branches and not strict:
            branch = self.branches[0]
        if branch is not None:
            today = campus_today(branch)
        day = parse_day(data.get("date"), None if strict else today)
        if day is None:
            return today, branch, None, [], None
        options = service_options(branch, day) if branch else []
        service = next((o for o in options if o["key"] == data.get("service")), None)
        if service is None and data.get("service") and branch and len(data["service"]) <= 40:
            # A service already marked whose event was later removed or moved.
            old = Attendance.objects.filter(branch=branch, service_date=day, service_key=data["service"]).first()
            if old:
                service = {"key": old.service_key, "name": old.service_name, "event": old.event,
                           "label": old.service_name}
                options = options + [service]
        if service is None and options and not strict:
            service = options[0]
        return today, branch, day, options, service

    def page_url(self, branch, day, service):
        return f"{reverse('church:attendance')}?branch={branch.pk}&date={day:%Y-%m-%d}&service={service['key']}"

    def members(self, branch, day, service):
        """The campus's current members, plus anyone already marked for this service."""
        marked = Attendance.objects.filter(branch=branch, service_date=day, service_key=service["key"])
        current = Q(branch=branch) & ~Q(status=Member.Status.INACTIVE)
        return Member.objects.filter(current | Q(pk__in=marked.values("member_id"))).order_by("full_name")

    def get(self, request):
        today, branch, day, options, service = self.selection(request.GET)
        ctx = {"page_id": "attendance", "branches": self.branches, "branch": branch, "day": day, "today": today,
               "options": options, "service": service}
        if branch is None:
            return render(request, self.template_name, ctx)
        existing = {a.member_id: a for a in Attendance.objects.filter(
            branch=branch, service_date=day, service_key=service["key"]).select_related("marked_by")}
        rows, counts = [], {s.value: 0 for s in S}
        for member in self.members(branch, day, service):
            record = existing.get(member.pk)
            status = record.status if record else S.NOT_MARKED
            counts[status] += 1
            rows.append({"member": member, "status": status, "record": record})
        editable = can_change(request.user, branch, day, today)
        before = day > today
        choices = [(s.value, s.label) for s in S]
        ctx.update({
            "rows": rows, "counts": counts, "editable": editable, "is_past": day < today, "is_future": before,
            "finishing": editable and day < today and not can_correct_past(request.user, branch),
            "finish_by_hour": FINISH_BY_HOUR,
            "choices": choices,
            "locked_values": [S.PRESENT.value, S.ABSENT.value] if before else [],
            "quick_dates": recent_service_dates(branch, today),
            "recent": (Attendance.objects.filter(branch=branch).exclude(status=S.NOT_MARKED)
                       .order_by().values("service_date", "service_key")
                       .annotate(service_name=Max("service_name"), present=Count("pk", filter=Q(status=S.PRESENT)),
                                 absent=Count("pk", filter=Q(status=S.ABSENT)),
                                 confirmed=Count("pk", filter=Q(status=S.CONFIRMED)))
                       .order_by("-service_date", "service_name")[:8]),
        })
        return render(request, self.template_name, ctx)

    @staticmethod
    def posted_changes(data):
        """{member id: (status seen on the page, status chosen)} from the form.

        The page sends changed rows packed into one ``changes`` field
        ("id:seen:chosen,..."), so a large campus is not cut off by the limit on
        the number of form fields. Without JavaScript each row arrives as its own
        ``orig_<id>`` / ``status_<id>`` pair.
        """
        out = {}
        if data.get("changes"):
            for part in data["changes"].split(","):
                bits = part.split(":")
                if len(bits) == 3 and bits[0].isascii() and bits[0].isdigit() and len(bits[0]) < 12:
                    out[int(bits[0])] = (bits[1], bits[2])
            return out
        for key in data:
            if key.startswith("status_"):
                raw = key[7:]
                if raw.isascii() and raw.isdigit() and len(raw) < 12:
                    out[int(raw)] = (data.get(f"orig_{raw}"), data.get(key))
        return out

    def post(self, request):
        today, branch, day, options, service = self.selection(request.POST, strict=True)
        if branch is None:
            raise PermissionDenied
        back = f"{reverse('church:attendance')}?branch={branch.pk}"
        if (day is None or day > today + timedelta(days=MAX_DAYS_AHEAD)
                or day < today - timedelta(days=MAX_DAYS_BACK)):
            messages.error(request, "Choose a valid service date. Nothing was saved.")
            return redirect(back)
        if not can_change(request.user, branch, day, today):
            raise PermissionDenied
        if service is None:
            messages.error(request, "That service is no longer available for this date. Nothing was saved. "
                                    "Choose the service again.")
            return redirect(f"{back}&date={day:%Y-%m-%d}")
        allowed = BEFORE_SERVICE_STATUSES if day > today else tuple(S)
        changed = refused = clashes = 0
        posted = self.posted_changes(request.POST)
        try:
            with transaction.atomic():
                # One save at a time per campus, so two people marking together cannot collide.
                Branch.objects.select_for_update().get(pk=branch.pk)
                existing = {a.member_id: a for a in Attendance.objects.order_by().filter(
                    branch=branch, service_date=day, service_key=service["key"])}
                for member in self.members(branch, day, service):
                    # ``seen`` is what this person saw when the page loaded. Rows they did not
                    # touch, and rows sent without it, are left alone.
                    seen, value = posted.get(member.pk, (None, None))
                    if value not in S.values or seen is None:
                        continue
                    record = existing.get(member.pk)
                    current = record.status if record else S.NOT_MARKED
                    if value == seen or value == current:
                        continue
                    if seen != current:
                        clashes += 1  # someone else marked this member in the meantime
                        continue
                    if value not in allowed:
                        refused += 1
                        continue
                    if record is None:
                        record = Attendance(member=member, branch=branch, service_date=day,
                                            service_key=service["key"])
                    record.status = value
                    record.event = service["event"]
                    record.service_name = service["name"]
                    record.marked_by = request.user
                    record.marked_at = timezone.now()
                    record.save()
                    changed += 1
        except DatabaseError:
            messages.error(request, "Someone else was saving this service at the same moment, so nothing was saved "
                                    "this time. Check the list and save again.")
            return redirect(self.page_url(branch, day, service))
        if refused:
            messages.error(request, "Present and Absent can only be set on the day of the service or after it. "
                                    f"{refused} left unchanged.")
        if clashes:
            messages.error(request, f"{clashes} member{'' if clashes == 1 else 's'} had already been marked by someone "
                                    "else while this page was open, so those were left as they are. Check them below.")
        if changed:
            messages.success(request, f"Attendance saved for {changed} member{'' if changed == 1 else 's'}.")
        elif not refused and not clashes:
            messages.info(request, "Nothing changed.")
        return redirect(self.page_url(branch, day, service))
