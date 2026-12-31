from collections import OrderedDict
from datetime import timedelta
from pathlib import Path

from django.contrib import messages
from django.core.mail import EmailMultiAlternatives
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, Q, Sum
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils.html import strip_tags
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View
from django.views.decorators.http import require_POST, require_http_methods
from django.views.generic import CreateView, UpdateView, DeleteView, ListView
from django.forms import inlineformset_factory
from django.db import transaction, close_old_connections
from threading import Thread

from accounts.access import branches_for, can_manage_branch, member_branch_ids, scope_to_branches
from accounts.mixins import (RoleRequiredMixin, StaffRequiredMixin, SuperAdminRequiredMixin,
                             WorkerRequiredMixin)
from core.models import FontSettings, SiteSettings, SiteVisitDaily, WebsiteSection
from core.forms import FontSettingsForm, SiteSettingsForm
from push_notifications.models import DevicePushToken
from push_notifications.services import send_push_to_user
from sermons.youtube import get_service

from . import forms, services
from .attendance import attendance_summary
from .crud import ManagedDeleteView, ManagedDetailView, ManagedFormView, ManagedListView
from .forms import NoteForm, PushNotificationForm
from .models import (Announcement, Branch, Devotional, Event, GivingRecord, Member, Ministry,
                     GalleryImage, Notification, PraiseReport, PrayerRequest, Story, WorkerApplication,
                     WorkerAssignment, Note, Rota, RotaPosition, Pastor, NewsletterSubscriber,
                     ContactMessage)

User = get_user_model()


# --------------------------------------------------------------------- home
@login_required
def home(request):
    """Send each signed-in user to the dashboard for their role."""
    u = request.user
    if u.is_super_admin:
        return redirect("church:dashboard")
    if u.is_branch_admin:
        return redirect("church:branch_dashboard")
    if u.is_worker:
        return redirect("church:worker_dashboard")
    return redirect("church:member_dashboard")


def _growth_chart(qs, date_field="joined_on", months=7):
    """Return SVG path strings + labels for the 'Member growth' chart."""
    today = timezone.localdate()
    y, m = today.year, today.month
    keys = []
    for i in range(months - 1, -1, -1):
        mm, yy = m - i, y
        while mm <= 0:
            mm += 12
            yy -= 1
        keys.append((yy, mm))
    counts = {k: 0 for k in keys}
    for d in qs.values_list(date_field, flat=True):
        if d and (d.year, d.month) in counts:
            counts[(d.year, d.month)] += 1
    vals = [counts[k] for k in keys]
    top = max(vals) or 1
    xs = [30 + i * (470 / max(months - 1, 1)) for i in range(months)]
    ys = [170 - (v / top) * 140 for v in vals]
    pts = list(zip(xs, ys))
    line = "M" + " L".join(f"{x:.0f} {y_:.0f}" for x, y_ in pts)
    area = line + f" L{xs[-1]:.0f} 170 L{xs[0]:.0f} 170z"
    import calendar
    labels = [{"x": f"{x:.0f}", "t": calendar.month_abbr[k[1]]} for x, k in zip(xs, keys)]
    return {"line": line, "area": area, "labels": labels, "last": {"x": f"{pts[-1][0]:.0f}", "y": f"{pts[-1][1]:.0f}"},
            "total": sum(vals)}


class SuperDashboard(SuperAdminRequiredMixin, View):
    def get(self, request):
        now = timezone.now()
        month_start = timezone.localdate().replace(day=1)
        giving = GivingRecord.objects.filter(given_on__gte=month_start).aggregate(t=Sum("amount"))["t"] or 0
        ctx = {
            "page_id": "dashboard",
            "member_count": Member.objects.count(),
            "new_members": Member.objects.filter(joined_on__gte=month_start).count(),
            "pending_prayers": PrayerRequest.objects.filter(status="pending").count(),
            "unassigned_prayers": PrayerRequest.objects.filter(status="pending", assigned_to__isnull=True).count(),
            "branch_count": Branch.objects.filter(is_active=True).count(),
            "giving_month": giving,
            "upcoming_events": Event.objects.filter(start_at__gte=now).select_related("branch")[:3],
            "upcoming_rotas": Rota.objects.filter(Q(service_at__gte=now) | Q(service_until__gte=now))
                .select_related("event", "branch").order_by("service_at")[:3],
            "pending_praise": PraiseReport.objects.filter(status="pending").select_related("user")[:3],
            "pending_prayer_items": PrayerRequest.objects.filter(status="pending")[:3],
            "pending_members": Member.objects.filter(status="pending")[:2],
            "pending_applications": WorkerApplication.objects.filter(status="pending").count(),
            "chart": _growth_chart(Member.objects.all()),
        }
        ctx["review_count"] = (ctx["pending_praise"].count() + len(ctx["pending_prayer_items"])
                               + len(ctx["pending_members"]))
        return render(request, "dashboard/dashboard.html", ctx)


class SiteAnalyticsView(SuperAdminRequiredMixin, View):
    """Daily aggregate public page-view totals; no visitor-level data is collected."""

    def get(self, request):
        today = timezone.localdate()
        start = today - timedelta(days=29)
        rows = {
            row.day: row.page_views
            for row in SiteVisitDaily.objects.filter(day__gte=start, day__lte=today)
        }
        days = [start + timedelta(days=offset) for offset in range(30)]
        chart = [{"day": day, "views": rows.get(day, 0)} for day in days]
        peak = max((item["views"] for item in chart), default=0)
        for item in chart:
            item["width"] = round(item["views"] / peak * 100) if peak else 0

        week_start = today - timedelta(days=today.weekday())
        month_start = today.replace(day=1)
        totals = SiteVisitDaily.objects.filter(day__lte=today).aggregate(
            today=Sum("page_views", filter=Q(day=today)),
            week=Sum("page_views", filter=Q(day__gte=week_start, day__lte=today)),
            month=Sum("page_views", filter=Q(day__gte=month_start, day__lte=today)),
        )
        return render(request, "dashboard/analytics.html", {
            "page_id": "analytics",
            "today_views": totals["today"] or 0,
            "week_views": totals["week"] or 0,
            "month_views": totals["month"] or 0,
            "chart": chart,
            "tracked_since": SiteVisitDaily.objects.order_by("day").values_list("day", flat=True).first(),
        })


class BranchDashboardView(StaffRequiredMixin, View):
    """Branch dashboard. Branch admins see their branch(es); super admins can open any."""

    def get(self, request, pk=None):
        managed = branches_for(request.user)
        if pk is None and request.GET.get("branch"):
            pk = request.GET.get("branch")
        branch = get_object_or_404(managed, pk=pk) if pk else managed.first()
        if branch is None:
            return render(request, "dashboard/branch-dashboard.html", {"branch": None, "page_id": "branch-dashboard",
                                                                       "managed": managed})
        now = timezone.now()
        pending = WorkerApplication.objects.filter(branch=branch, status="pending").select_related("applicant", "ministry")
        month_start = timezone.localdate().replace(day=1)
        events = Event.objects.filter(Q(branch=branch) | Q(branch__isnull=True), start_at__gte=now)
        return render(request, "dashboard/branch-dashboard.html", {
            "branch": branch, "managed": managed, "page_id": "branch-dashboard",
            "member_count": branch.members.count(),
            "new_members": branch.members.filter(joined_on__gte=month_start).count(),
            "worker_count": branch.worker_assignments.filter(is_active=True).count(),
            "ministry_count": branch.worker_assignments.filter(is_active=True, ministry__isnull=False)
                                    .values("ministry").distinct().count(),
            "pending": pending, "pending_count": pending.count(),
            "events": events.select_related("branch")[:3], "event_count": events.count(),
            "announcements": Announcement.objects.filter(Q(branch=branch) | Q(branch__isnull=True), is_published=True)[:3],
            "review_form": forms.ApplicationReviewForm(),
        })


class WorkerDashboard(WorkerRequiredMixin, View):
    def get(self, request):
        ctx = portal_context(request, "worker-dashboard")
        ctx["my_upcoming_rota_positions"] = RotaPosition.objects.filter(
            workers__user=request.user
        ).filter(Q(rota__service_at__gte=timezone.now()) | Q(rota__service_until__gte=timezone.now())
        ).select_related("rota__event", "rota__branch").prefetch_related("workers__user").order_by("rota__service_at")[:8]
        return render(request, "dashboard/worker-dashboard.html", ctx)


class MemberDashboard(RoleRequiredMixin, View):
    allowed_roles = ("member", "worker", "branch_admin")

    def get(self, request):
        ctx = portal_context(request, "member-dashboard")
        ctx["applications"] = request.user.worker_applications.select_related("branch", "ministry")[:5]
        ctx["branches"] = Branch.objects.filter(is_active=True)
        return render(request, "dashboard/member-dashboard.html", ctx)


def portal_context(request, page_id):
    """Shared data for the worker and member dashboards (one source of truth)."""
    user = request.user
    now = timezone.now()
    branch_ids = member_branch_ids(user)
    in_scope = Q(branch__isnull=True) | Q(branch_id__in=branch_ids)
    notes = services.notifications_for(user)
    sermons = get_service().get_sermons(page_size=3)
    today = timezone.localdate()
    return {
        "page_id": page_id,
        "announcements": Announcement.objects.filter(in_scope, is_published=True).filter(
            Q(publish_at__isnull=True) | Q(publish_at__lte=now))[:4],
        "events": Event.objects.filter(in_scope, status="confirmed", start_at__gte=now).select_related("branch")[:5],
        "devotional": Devotional.objects.filter(is_published=True, date__lte=today).first(),
        "recent_devotionals": Devotional.objects.filter(is_published=True, date__lte=today)[:4],
        "sermons": sermons["items"], "sermons_error": sermons["error"],
        "notifications": notes[:5], "unread": services.unread_count(user),
        "assignments": user.worker_assignments.filter(is_active=True).select_related("branch", "ministry"),
        "member": getattr(user, "member_record", None),
    }


# ------------------------------------------------------------ notifications
class MyNotifications(View):
    def get(self, request):
        if not request.user.is_authenticated:
            return redirect("accounts:login")
        notes = list(services.notifications_for(request.user)[:50])
        from .models import NotificationRead
        read = set(NotificationRead.objects.filter(user=request.user, notification__in=notes)
                   .values_list("notification_id", flat=True))
        for n in notes:
            n.unread = n.pk not in read
        services.mark_notifications_read(request.user, notes)
        return render(request, "dashboard/my-notifications.html", {"notes": notes, "page_id": "my-notifications"})


class NotificationsAdmin(StaffRequiredMixin, View):
    def _queryset(self, user):
        qs = Notification.objects.select_related("branch", "recipient").exclude(audience="user")
        if not user.is_super_admin:
            qs = qs.filter(Q(branch__in=branches_for(user)) | Q(created_by=user))
        return qs

    def _history(self, user):
        return self._queryset(user)[:15]

    def get(self, request, pk=None):
        note = get_object_or_404(self._queryset(request.user), pk=pk) if pk else None
        form = forms.NotificationForm(instance=note, user=request.user)
        return render(request, "dashboard/notifications.html",
                      {"form": form, "history": self._history(request.user), "editing": bool(note), "page_id": "notifications"})

    def post(self, request, pk=None):
        note = get_object_or_404(self._queryset(request.user), pk=pk) if pk else None
        form = forms.NotificationForm(request.POST, instance=note, user=request.user)
        if form.is_valid():
            saved = form.save(commit=False)
            if note is None:
                saved.created_by = request.user
            saved.save()
            if note:
                messages.success(request, "Notification updated.")
            else:
                messages.success(request, "Notification scheduled." if not saved.is_sent else "Notification sent.")
            return redirect("church:notifications")
        return render(request, "dashboard/notifications.html",
                      {"form": form, "history": self._history(request.user), "editing": bool(note), "page_id": "notifications"})


class NotificationDelete(StaffRequiredMixin, View):
    def post(self, request, pk):
        qs = Notification.objects.exclude(audience="user")
        if not request.user.is_super_admin:
            qs = qs.filter(Q(branch__in=branches_for(request.user)) | Q(created_by=request.user))
        note = get_object_or_404(qs, pk=pk)
        note.delete()
        messages.success(request, "Notification deleted.")
        return redirect("church:notifications")


# ---------------------------------------------------------------- branches
class BranchList(SuperAdminRequiredMixin, View):
    def get(self, request):
        branches = Branch.objects.annotate(member_total=Count("members", distinct=True),
                                           worker_total=Count("worker_assignments", filter=Q(worker_assignments__is_active=True), distinct=True)
                                           ).prefetch_related("admins")
        return render(request, "dashboard/branches.html", {
            "branches": branches, "page_id": "branches",
            "total": branches.count(), "active": sum(1 for b in branches if b.is_active),
            "total_members": sum(b.member_total for b in branches),
        })


class BranchSave(SuperAdminRequiredMixin, View):
    template_name = "dashboard/branch-form.html"

    def get(self, request, pk=None):
        branch = get_object_or_404(Branch, pk=pk) if pk else None
        form = forms.BranchForm(instance=branch, user=request.user)
        return render(request, self.template_name, {
            "form": form, "object": branch, "page_id": "branches", "list_url": "church:branches",
        })

    def post(self, request, pk=None):
        branch = get_object_or_404(Branch, pk=pk) if pk else None
        form = forms.BranchForm(request.POST, instance=branch, user=request.user)
        if form.is_valid():
            form.save()  # also saves the admins (many-to-many)
            messages.success(request, "Campus saved.")
            return redirect("church:branches")
        return render(request, self.template_name, {
            "form": form, "object": branch, "page_id": "branches", "list_url": "church:branches",
        })


# ----------------------------------------------------------------- members
class MemberMixin:
    model = Member
    page_id = "members"
    branch_field = "branch"
    include_global = False

    def base_queryset(self):
        return Member.objects.select_related("branch", "user")


class MemberList(MemberMixin, ManagedListView):
    template_name = "dashboard/members.html"
    context_object_name = "members"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        qs = self.get_scoped_queryset()
        ctx["counts"] = {"all": qs.count(), **{s: qs.filter(status=s).count() for s in ("active", "pending", "inactive")}}
        return ctx


class MemberDetail(MemberMixin, ManagedDetailView):
    template_name = "dashboard/member-detail.html"
    context_object_name = "member"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        ctx["attendance"] = attendance_summary(self.object, branches_for(self.request.user))
        return ctx


class MemberForm(MemberMixin, ManagedFormView):
    delete_url_name = "church:member_delete"
    form_class = forms.MemberForm
    template_name = "dashboard/member-form.html"
    list_url = "church:members"
    detail_url = "church:member_detail"
    success_message = "Member saved."


class MemberDelete(MemberMixin, ManagedDeleteView):
    list_url = "church:members"
    success_message = "Member removed."


# ----------------------------------------------------------------- workers
class WorkersView(StaffRequiredMixin, View):
    tab = "all"

    def get(self, request):
        user = request.user
        branches = branches_for(user)
        tab = "apps" if (self.tab == "apps" or request.GET.get("tab") == "applications") else "all"
        assignments = scope_to_branches(WorkerAssignment.objects.select_related("user", "branch", "ministry"), user)
        apps = scope_to_branches(WorkerApplication.objects.select_related("applicant", "branch", "ministry", "reviewed_by"), user)
        branch_filter = request.GET.get("branch")
        if branch_filter and branches.filter(pk=branch_filter).exists():
            assignments = assignments.filter(branch_id=branch_filter)
            apps = apps.filter(branch_id=branch_filter)
        status = request.GET.get("status")
        if tab == "all" and status in ("active", "inactive"):
            assignments = assignments.filter(is_active=(status == "active"))
        if tab == "apps" and status in ("pending", "approved", "rejected"):
            apps = apps.filter(status=status)
        return render(request, "dashboard/workers.html", {
            "tab": tab, "assignments": assignments, "applications": apps, "branches": branches,
            "branch_filter": branch_filter or "", "status_filter": status or "",
            "pending_count": apps.filter(status="pending").count() if tab == "apps" else
            scope_to_branches(WorkerApplication.objects.filter(status="pending"), user).count(),
            "worker_total": scope_to_branches(WorkerAssignment.objects.filter(is_active=True), user).count(),
            "form": forms.WorkerAssignmentForm(acting_user=user),
            "review_form": forms.ApplicationReviewForm(),
            "page_id": "applications" if tab == "apps" and user.is_branch_admin else "workers",
        })


class WorkerAdd(StaffRequiredMixin, View):
    def post(self, request):
        form = forms.WorkerAssignmentForm(request.POST, acting_user=request.user)
        if form.is_valid():
            form.save()
            messages.success(request, "Worker assignment saved.")
        else:
            for errs in form.errors.values():
                for e in errs:
                    messages.error(request, e)
        return redirect("church:workers")


class WorkerToggle(StaffRequiredMixin, View):
    def post(self, request, pk):
        qs = scope_to_branches(WorkerAssignment.objects.all(), request.user)
        a = get_object_or_404(qs, pk=pk)
        a.is_active = not a.is_active
        a.save(update_fields=["is_active", "updated_at"])
        messages.success(request, f"{a.user.display_name} is now {'active' if a.is_active else 'inactive'}.")
        return redirect("church:workers")


class ApplicationDecision(StaffRequiredMixin, View):
    action = "approve"

    def post(self, request, pk):
        qs = scope_to_branches(WorkerApplication.objects.all(), request.user)
        app = get_object_or_404(qs, pk=pk)  # branch admins get 404 for other branches
        note = forms.ApplicationReviewForm(request.POST)
        note = note.cleaned_data["note"] if note.is_valid() else ""
        try:
            if self.action == "approve":
                services.approve_application(app, request.user, note)
                messages.success(request, f"{app.applicant.display_name} approved as a worker.")
            else:
                services.reject_application(app, request.user, note)
                messages.success(request, "Application rejected.")
        except services.ApplicationError as exc:
            messages.error(request, str(exc))
        except PermissionError:
            raise PermissionDenied
        return redirect(request.POST.get("next") if request.POST.get("next", "").startswith("/portal/") else "church:applications")


@login_required
def apply_worker(request):
    """Any signed-in non-staff user can apply and track their application status."""
    user = request.user
    # Arriving from a ministry page (?ministry=<id>) pre-selects that ministry and its branch.
    initial = {}
    wanted = request.GET.get("ministry", "")
    picked = Ministry.objects.filter(is_active=True, pk=int(wanted)).first() if wanted.isascii() and wanted.isdigit() and len(wanted) < 10 else None
    if picked and (picked.branch is None or picked.branch.is_active):
        initial = {"ministry": picked, "branch": picked.branch}
    form = forms.WorkerApplicationForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            services.submit_worker_application(user, d["branch"], d.get("ministry"), d["experience"], d.get("availability", ""))
            messages.success(request, "Application submitted. We'll notify you when it's reviewed.")
            return redirect("church:apply")
        except services.ApplicationError as exc:
            form.add_error(None, str(exc))
    return render(request, "dashboard/apply-worker.html", {
        "form": form, "page_id": "apply-worker",
        "applications": user.worker_applications.select_related("branch", "ministry", "reviewed_by"),
    })


# -------------------------------------------------------------- ministries
class MinistryMixin:
    model = Ministry
    page_id = "ministries"
    super_only = True

    def base_queryset(self):
        return Ministry.objects.select_related("branch", "leader").annotate(
            worker_total=Count("workers", filter=Q(workers__is_active=True)))


class MinistryList(MinistryMixin, ManagedListView):
    template_name = "dashboard/ministries.html"
    context_object_name = "ministries"


class MinistryDetail(MinistryMixin, ManagedDetailView):
    template_name = "dashboard/ministry-detail.html"
    context_object_name = "ministry"


class MinistryForm(MinistryMixin, ManagedFormView):
    delete_url_name = "church:ministry_delete"
    form_class = forms.MinistryForm
    template_name = "dashboard/ministry-form.html"
    list_url = "church:ministries"
    detail_url = "church:ministry_detail"


class MinistryDelete(MinistryMixin, ManagedDeleteView):
    list_url = "church:ministries"


# ------------------------------------------------------------------ events
class EventMixin:
    model = Event
    page_id = "events"
    include_global = True

    def base_queryset(self):
        return Event.objects.select_related("branch")


class EventList(EventMixin, ManagedListView):
    template_name = "dashboard/events.html"
    context_object_name = "events"

    def get_queryset(self):
        qs = super().get_queryset()
        if self.request.GET.get("past"):
            return qs.filter(start_at__lt=timezone.now()).order_by("-start_at")
        return qs.filter(start_at__gte=timezone.now().replace(hour=0, minute=0, second=0, microsecond=0))

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        ctx["recurring"] = self.get_scoped_queryset().filter(
            repeat__in=(Event.Repeat.DAILY, Event.Repeat.WEEKLY, Event.Repeat.MONTHLY),
            status=Event.Status.CONFIRMED,
        )[:6]
        ctx["showing_past"] = bool(self.request.GET.get("past"))
        return ctx


class EventDetail(EventMixin, ManagedDetailView):
    template_name = "dashboard/event-detail.html"
    context_object_name = "event"


class EventForm(EventMixin, ManagedFormView):
    delete_url_name = "church:event_delete"
    form_class = forms.EventForm
    template_name = "dashboard/event-form.html"
    list_url = "church:events"
    detail_url = "church:event_detail"
    owner_field = "created_by"
    success_message = "Event saved."


class EventDelete(EventMixin, ManagedDeleteView):
    list_url = "church:events"


# --------------------------------------------------------------------- rotas
RotaPositionSet = inlineformset_factory(Rota, RotaPosition, form=forms.RotaPositionForm,
                                        extra=2, can_delete=True)


class RotaListView(LoginRequiredMixin, View):
    def get(self, request):
        qs = Rota.objects.select_related("event", "branch").prefetch_related("positions__workers__user").order_by("service_at")
        if not request.user.is_super_admin:
            branch_ids = set(member_branch_ids(request.user))
            branch_ids.update(branches_for(request.user).values_list("pk", flat=True))
            qs = qs.filter(branch_id__in=branch_ids)
        return render(request, "dashboard/rotas.html", {"rotas": qs, "page_id": "rotas", "can_manage": request.user.is_super_admin})


class RotaFormView(SuperAdminRequiredMixin, View):
    template_name = "dashboard/rota-form.html"

    def get_object(self):
        return get_object_or_404(Rota.objects.select_related("branch", "event"), pk=self.kwargs["pk"]) if self.kwargs.get("pk") else None

    def get_forms(self, request, obj, data=None):
        form = forms.RotaForm(data, instance=obj)
        branch = obj.branch if obj else None
        if not obj and request.GET.get("branch"):
            branch = Branch.objects.filter(pk=request.GET.get("branch")).first()
            if branch:
                form.initial["branch"] = branch.pk
        if data and data.get("branch"):
            branch = Branch.objects.filter(pk=data.get("branch")).first()
        formset = RotaPositionSet(data, instance=obj, prefix="positions", form_kwargs={"branch": branch})
        return form, formset

    def render(self, request, obj, form, formset):
        return render(request, self.template_name, {"object": obj, "form": form, "formset": formset,
                                                     "event_occurrences": form.event_occurrences, "page_id": "rotas"})

    def get(self, request, *args, **kwargs):
        obj = self.get_object()
        form, formset = self.get_forms(request, obj)
        return self.render(request, obj, form, formset)

    def post(self, request, *args, **kwargs):
        obj = self.get_object()
        form, formset = self.get_forms(request, obj, request.POST)
        if form.is_valid() and formset.is_valid():
            rota = form.save(commit=False)
            event, branch = form.cleaned_data["event"], form.cleaned_data["branch"]
            if event.branch_id and event.branch_id != branch.pk:
                form.add_error("branch", "The selected service is for a different campus.")
            else:
                previous_workers = set(obj.positions.values_list("workers__user_id", flat=True)) if obj else set()
                rota.created_by = rota.created_by or request.user
                rota.save()
                formset.instance = rota
                formset.save()
                current_workers = set(rota.positions.values_list("workers__user_id", flat=True)) - {None}
                added_worker_ids = current_workers - previous_workers
                if added_worker_ids:
                    worker_users = list(User.objects.filter(pk__in=added_worker_ids, is_active=True))
                    title = "You’re on the service rota"
                    period = rota.service_at.strftime("%d %b %Y")
                    if rota.service_until.date() != rota.service_at.date():
                        period = f"{period}–{rota.service_until:%d %b %Y}"
                    message = f"You’ve been assigned to {event.title} at {branch.name} for {period}."
                    for worker in worker_users:
                        Notification.objects.create(title=title, message=message[:140], audience=Notification.Audience.USER,
                                                    recipient=worker, created_by=request.user)
                    def send_rota_pushes(ids, push_title, push_message, rota_id):
                        close_old_connections()
                        try:
                            for worker in User.objects.filter(pk__in=ids, is_active=True):
                                send_push_to_user(worker, push_title, push_message,
                                                  {"type": "rota", "rota_id": rota_id})
                        finally:
                            close_old_connections()
                    transaction.on_commit(lambda: Thread(
                        target=send_rota_pushes,
                        args=(list(added_worker_ids), title, message[:140], rota.pk),
                        daemon=True,
                    ).start())
                messages.success(request, "Rota saved.")
                return redirect("church:rotas")
        return self.render(request, obj, form, formset)


class RotaDeleteView(SuperAdminRequiredMixin, View):
    def post(self, request, pk):
        get_object_or_404(Rota, pk=pk).delete()
        messages.success(request, "Rota deleted.")
        return redirect("church:rotas")


# -------------------------------------------------------------------- pastors
class PastorAdminList(SuperAdminRequiredMixin, View):
    def get(self, request):
        return render(request, "dashboard/pastors.html", {
            "pastors": Pastor.objects.all(), "page_id": "pastors",
        })


class PastorAdminForm(SuperAdminRequiredMixin, View):
    def get_object(self):
        return get_object_or_404(Pastor, pk=self.kwargs["pk"]) if self.kwargs.get("pk") else None

    def get(self, request, *args, **kwargs):
        obj = self.get_object()
        return render(request, "dashboard/pastor-form.html", {
            "form": forms.PastorForm(instance=obj), "object": obj, "page_id": "pastors",
        })

    def post(self, request, *args, **kwargs):
        obj = self.get_object()
        form = forms.PastorForm(request.POST, request.FILES, instance=obj)
        if form.is_valid():
            form.save()
            messages.success(request, "Pastor saved.")
            return redirect("church:pastors")
        return render(request, "dashboard/pastor-form.html", {
            "form": form, "object": obj, "page_id": "pastors",
        })


class PastorAdminDelete(SuperAdminRequiredMixin, View):
    def post(self, request, pk):
        get_object_or_404(Pastor, pk=pk).delete()
        messages.success(request, "Pastor deleted.")
        return redirect("church:pastors")


@login_required
@require_POST
def event_cancel(request, pk):
    if not request.user.is_staff_role:
        raise PermissionDenied
    qs = scope_to_branches(Event.objects.all(), request.user)
    event = get_object_or_404(qs, pk=pk)
    event.status = Event.Status.CANCELLED
    event.save(update_fields=["status", "updated_at"])
    messages.success(request, "Event cancelled.")
    return redirect("church:event_detail", pk=pk)


# ----------------------------------------------------------- announcements
class AnnouncementMixin:
    model = Announcement
    page_id = "announcements"
    include_global = True

    def base_queryset(self):
        return Announcement.objects.select_related("branch", "author")


class AnnouncementList(AnnouncementMixin, ManagedListView):
    template_name = "dashboard/announcements.html"
    context_object_name = "announcements"


class AnnouncementDetail(AnnouncementMixin, ManagedDetailView):
    template_name = "dashboard/announcement-detail.html"
    context_object_name = "announcement"


class AnnouncementForm(AnnouncementMixin, ManagedFormView):
    delete_url_name = "church:announcement_delete"
    form_class = forms.AnnouncementForm
    template_name = "dashboard/announcement-form.html"
    list_url = "church:announcements"
    detail_url = "church:announcement_detail"
    owner_field = "author"


class AnnouncementDelete(AnnouncementMixin, ManagedDeleteView):
    list_url = "church:announcements"


# -------------------------------------------------------------- devotionals
class DevotionalMixin:
    model = Devotional
    page_id = "bible-devotionals"
    super_only = True
    branch_field = None


class DevotionalList(DevotionalMixin, ManagedListView):
    template_name = "dashboard/bible-devotionals.html"
    context_object_name = "devotionals"


class DevotionalDetail(DevotionalMixin, ManagedDetailView):
    template_name = "dashboard/devotional-detail.html"
    context_object_name = "devotional"


class DevotionalForm(DevotionalMixin, ManagedFormView):
    delete_url_name = "church:devotional_delete"
    form_class = forms.DevotionalForm
    template_name = "dashboard/devotional-form.html"
    list_url = "church:devotionals"
    detail_url = "church:devotional_detail"
    owner_field = "author"

    def get_form(self, data=None, files=None, instance=None):
        return self.form_class(data, files, instance=instance)


class DevotionalDelete(DevotionalMixin, ManagedDeleteView):
    list_url = "church:devotionals"


# ------------------------------------------------------------------ prayer
class PrayerMixin:
    model = PrayerRequest
    page_id = "prayer-requests"
    super_only = True

    def base_queryset(self):
        return PrayerRequest.objects.select_related("user", "branch", "assigned_to")


class PrayerBoard(PrayerMixin, ManagedListView):
    template_name = "dashboard/prayer-requests.html"
    context_object_name = "requests"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        qs = self.get_scoped_queryset()
        ctx["columns"] = [
            ("Pending", "", "pending", qs.filter(status="pending")),
            ("In progress", "ip", "in_progress", qs.filter(status="in_progress")),
            ("Answered", "an", "answered", qs.filter(status="answered")),
        ]
        ctx["columns"] = [(t, c, s, q.count(), q[:8]) for t, c, s, q in ctx["columns"]]
        return ctx


class PrayerDetail(PrayerMixin, ManagedDetailView):
    template_name = "dashboard/prayer-detail.html"
    context_object_name = "prayer"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        ctx["team"] = User.objects.filter(is_active=True).exclude(role="member").order_by("first_name")
        return ctx


class PrayerUpdate(SuperAdminRequiredMixin, View):
    def post(self, request, pk):
        prayer = get_object_or_404(PrayerRequest, pk=pk)
        status = request.POST.get("status")
        if status in PrayerRequest.Status.values:
            prayer.status = status
        assignee = request.POST.get("assigned_to")
        if assignee == "":
            prayer.assigned_to = None
        elif assignee:
            prayer.assigned_to = get_object_or_404(User, pk=assignee, is_active=True)
            if prayer.status == "pending":
                prayer.status = "in_progress"
        prayer.save()
        messages.success(request, "Prayer request updated.")
        return redirect("church:prayer_detail", pk=pk)


# ------------------------------------------------------------------ praise
class PraiseMixin:
    model = PraiseReport
    page_id = "praise-reports"
    super_only = True

    def base_queryset(self):
        return PraiseReport.objects.select_related("user", "branch")


class PraiseList(PraiseMixin, ManagedListView):
    template_name = "dashboard/praise-reports.html"
    context_object_name = "reports"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        qs = self.get_scoped_queryset()
        ctx["counts"] = {"all": qs.count(), "pending": qs.filter(status="pending").count(),
                         "published": qs.filter(status="published").count()}
        return ctx


class PraiseDetail(PraiseMixin, ManagedDetailView):
    template_name = "dashboard/praise-detail.html"
    context_object_name = "report"


class PraiseForm(PraiseMixin, ManagedFormView):
    delete_url_name = "church:praise_delete"
    form_class = forms.PraiseForm
    template_name = "dashboard/praise-form.html"
    list_url = "church:praise_reports"
    detail_url = "church:praise_detail"


class PraiseDelete(PraiseMixin, ManagedDeleteView):
    list_url = "church:praise_reports"


class PraiseDecision(SuperAdminRequiredMixin, View):
    status = "published"

    def post(self, request, pk):
        report = get_object_or_404(PraiseReport, pk=pk)
        report.status = self.status
        report.save(update_fields=["status", "updated_at"])
        messages.success(request, "Praise report " + ("approved." if self.status == "published" else "declined."))
        return redirect(request.POST.get("next") if request.POST.get("next", "").startswith("/portal/") else "church:praise_reports")


# ------------------------------------------------------------------ giving
class GivingMixin:
    model = GivingRecord
    page_id = "giving"
    super_only = True

    def base_queryset(self):
        return GivingRecord.objects.select_related("user", "branch")


class GivingList(GivingMixin, ManagedListView):
    template_name = "dashboard/giving.html"
    context_object_name = "records"

    def get_queryset(self):
        return super().get_queryset()[:15]

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        month_start = timezone.localdate().replace(day=1)
        month = GivingRecord.objects.filter(given_on__gte=month_start)
        total = month.aggregate(t=Sum("amount"))["t"] or 0
        by_fund = []
        labels = dict(GivingRecord.Fund.choices)
        for row in month.values("fund").annotate(t=Sum("amount")).order_by("-t"):
            pct = round(float(row["t"]) / float(total) * 100) if total else 0
            by_fund.append({"label": labels.get(row["fund"], row["fund"]), "total": row["t"], "pct": pct})
        ctx.update(month_total=total, month_count=month.count(), by_fund=by_fund)
        return ctx


class GivingForm(GivingMixin, ManagedFormView):
    delete_url_name = "church:giving_delete"
    form_class = forms.GivingForm
    template_name = "dashboard/giving-form.html"
    list_url = "church:giving"


class GivingDelete(GivingMixin, ManagedDeleteView):
    list_url = "church:giving"


# ----------------------------------------------------------------- stories
class StoryMixin:
    model = Story
    page_id = "stories"
    super_only = True

    def base_queryset(self):
        return Story.objects.select_related("branch")


class StoryList(StoryMixin, ManagedListView):
    template_name = "dashboard/stories.html"
    context_object_name = "stories"


class StoryForm(StoryMixin, ManagedFormView):
    delete_url_name = "church:story_delete"
    form_class = forms.StoryForm
    template_name = "dashboard/story-form.html"
    list_url = "church:stories"

    def before_save(self, obj, created):
        if obj.is_published and not obj.published_at:
            obj.published_at = timezone.now()
        if not obj.is_published:
            obj.published_at = None


class StoryDelete(StoryMixin, ManagedDeleteView):
    list_url = "church:stories"


# ---------------------------------------------------------------- settings
class SettingsView(SuperAdminRequiredMixin, View):
    def get(self, request):
        return render(request, "dashboard/settings.html",
                      {"form": SiteSettingsForm(instance=SiteSettings.load()),
                       "font_form": FontSettingsForm(instance=FontSettings.load()), "page_id": "settings"})

    def post(self, request):
        form = SiteSettingsForm(request.POST, instance=SiteSettings.load())
        if form.is_valid():
            form.save()
            font_form = FontSettingsForm(request.POST, instance=FontSettings.load())
            if font_form.is_valid():
                font_form.save()
            messages.success(request, "Settings saved.")
            return redirect("church:settings")
        return render(request, "dashboard/settings.html", {"form": form,
                      "font_form": FontSettingsForm(request.POST, instance=FontSettings.load()), "page_id": "settings"})


class WebsiteContentView(SuperAdminRequiredMixin, View):
    template_name = "dashboard/website-content.html"

    def get(self, request):
        sections = list(WebsiteSection.objects.all())
        for section in sections:
            section.content_fields = [
                (key, key.replace("_", " ").capitalize(), value)
                for key, value in (section.content or {}).items()
            ]
        return render(request, self.template_name, {"sections": sections, "page_id": "website-content"})

    def post(self, request):
        section = get_object_or_404(WebsiteSection, pk=request.POST.get("section_id"))
        section.is_visible = request.POST.get("is_visible") == "on"
        section.label = request.POST.get("label", section.label).strip()[:120]
        content = {}
        for form_key, value in request.POST.items():
            if form_key.startswith("content_") and value.strip():
                content[form_key.removeprefix("content_")] = value.strip()
        section.content = content
        section.save()
        messages.success(request, f"{section.label} saved.")
        return redirect("church:website_content")


GALLERY_PAGE_SIZE = 15


def _gallery_return_url(request):
    """Send the admin back to the page/filters they acted from, safely."""
    candidate = request.POST.get("next") or request.GET.get("next") or ""
    if candidate and url_has_allowed_host_and_scheme(
        candidate, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return candidate
    return reverse("church:gallery_manage")


CELL_SIGNUP_SUBJECT = "Cell group sign-up"


REQUEST_TABS = ("shuttle", "cell", "visit", "contact")
REQUEST_TAB_FILES = {
    "shuttle": "shuttle-requests",
    "cell": "cell-sign-ups",
    "visit": "plan-a-visit",
    "contact": "contact-messages",
}


def request_tab(value):
    return value if value in REQUEST_TABS else "shuttle"


def website_requests(user, tab):
    """Messages from the website forms, one kind per tab, limited to the campuses this user manages.

    Super admins see everything. Branch admins only see requests for their own campuses, so anything
    sent with no campus chosen (every Contact page message) is visible to super admins only.
    """
    if tab == "cell":
        qs = ContactMessage.objects.filter(kind=ContactMessage.Kind.CONTACT, subject=CELL_SIGNUP_SUBJECT)
    elif tab == "visit":
        qs = ContactMessage.objects.filter(kind=ContactMessage.Kind.VISIT)
    elif tab == "contact":
        qs = ContactMessage.objects.filter(kind=ContactMessage.Kind.CONTACT).exclude(subject=CELL_SIGNUP_SUBJECT)
    else:
        qs = ContactMessage.objects.filter(kind=ContactMessage.Kind.SHUTTLE)
    return scope_to_branches(qs.select_related("branch"), user).order_by("-created_at")


def _request_details(item):
    """Read the 'Label: value' lines the website forms save in the message."""
    details = {}
    for line in (item.message or "").splitlines():
        label, sep, value = line.partition(":")
        if sep:
            details[label.strip().lower()] = value.strip()
    item.pickup = details.get("pickup point", "")
    item.passengers = details.get("passengers", "")
    item.postcode = details.get("postcode area", "")
    return item


def _csv_safe(value):
    """Stop a spreadsheet treating visitor-typed text as a formula."""
    value = "" if value is None else str(value)
    return "'" + value if value.lstrip()[:1] in ("=", "+", "-", "@") else value


class WebsiteRequestsView(StaffRequiredMixin, View):
    """Dashboard list of what visitors send from the website forms: shuttle, cell, visit and contact."""

    template_name = "dashboard/website-requests.html"

    def get(self, request):
        import csv

        user = request.user
        tab = request_tab(request.GET.get("tab"))
        branches = branches_for(user)
        requests_qs = website_requests(user, tab)
        open_total = requests_qs.filter(handled=False).count()
        branch_filter = request.GET.get("branch", "")
        if tab != "contact" and branch_filter.isascii() and branch_filter.isdigit() and branches.filter(pk=branch_filter).exists():
            requests_qs = requests_qs.filter(branch_id=branch_filter)
        else:
            branch_filter = ""
        status = request.GET.get("status", "")
        if status == "open":
            requests_qs = requests_qs.filter(handled=False)
        elif status == "handled":
            requests_qs = requests_qs.filter(handled=True)
        else:
            status = ""

        if request.GET.get("export") == "csv":
            response = HttpResponse(content_type="text/csv; charset=utf-8")
            name = REQUEST_TAB_FILES[tab]
            response["Content-Disposition"] = f'attachment; filename="{name}-{timezone.localdate():%Y-%m-%d}.csv"'
            response.write("\ufeff")
            writer = csv.writer(response)
            if tab == "cell":
                writer.writerow(["Received", "Name", "Phone", "Campus", "Postcode area", "Handled"])
            elif tab == "visit":
                writer.writerow(["Received", "Name", "Phone", "Email", "Campus", "Message", "Handled"])
            elif tab == "contact":
                writer.writerow(["Received", "Name", "Phone", "Email", "Subject", "Message", "Handled"])
            else:
                writer.writerow(["Received", "Name", "Phone", "Email", "Campus", "Pickup point", "Passengers", "Handled"])
            for item in requests_qs.iterator():
                _request_details(item)
                received = timezone.localtime(item.created_at).strftime("%Y-%m-%d %H:%M")
                campus = item.branch.name if item.branch else ""
                done = "Yes" if item.handled else "No"
                if tab == "cell":
                    row = [received, item.name, item.phone, campus, item.postcode, done]
                elif tab == "visit":
                    row = [received, item.name, item.phone, item.email, campus, item.message, done]
                elif tab == "contact":
                    row = [received, item.name, item.phone, item.email, item.subject, item.message, done]
                else:
                    row = [received, item.name, item.phone, item.email, campus, item.pickup, item.passengers, done]
                writer.writerow([_csv_safe(value) for value in row])
            return response

        page_obj = Paginator(requests_qs, 30).get_page(request.GET.get("page"))
        for item in page_obj:
            _request_details(item)
        query = "&".join(f"{key}={value}" for key, value in (("tab", tab), ("branch", branch_filter), ("status", status)) if value)
        return render(request, self.template_name, {
            "tab": tab,
            "items": page_obj,
            "page_obj": page_obj,
            "branches": branches,
            "show_branch_filter": branches.count() > 1,
            "branch_filter": branch_filter,
            "status_filter": status,
            "open_total": open_total,
            "shuttle_open": website_requests(user, "shuttle").filter(handled=False).count(),
            "cell_open": website_requests(user, "cell").filter(handled=False).count(),
            "visit_open": website_requests(user, "visit").filter(handled=False).count(),
            "contact_open": website_requests(user, "contact").filter(handled=False).count(),
            "query": query,
            "page_id": "website-requests",
        })


class WebsiteRequestHandled(StaffRequiredMixin, View):
    """Tick or untick 'handled' on one request the user is allowed to see."""

    def post(self, request, pk):
        tab = request_tab(request.POST.get("tab"))
        item = get_object_or_404(website_requests(request.user, tab), pk=pk)
        item.handled = request.POST.get("handled") == "1"
        item.save(update_fields=["handled"])
        messages.success(request, "Marked as handled." if item.handled else "Marked as open again.")
        back = request.POST.get("next", "")
        if back and url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
            return redirect(back)
        return redirect(f"{reverse('church:website_requests')}?tab={tab}")


class NewsletterSubscribersView(SuperAdminRequiredMixin, View):
    template_name = "dashboard/newsletter-subscribers.html"

    def get(self, request):
        query = request.GET.get("q", "").strip()
        subscribers = NewsletterSubscriber.objects.all()
        total = subscribers.count()
        if query:
            subscribers = subscribers.filter(email__icontains=query)
        page_obj = Paginator(subscribers, 50).get_page(request.GET.get("page"))
        return render(request, self.template_name, {
            "subscribers": page_obj,
            "page_obj": page_obj,
            "total": total,
            "query": query,
            "page_id": "newsletter",
        })


class NewsletterSubscriberEditView(SuperAdminRequiredMixin, View):
    template_name = "dashboard/newsletter-subscriber-form.html"

    def get(self, request, pk):
        subscriber = get_object_or_404(NewsletterSubscriber, pk=pk)
        form = forms.NewsletterSubscriberForm(instance=subscriber)
        return render(request, self.template_name, {"form": form, "subscriber": subscriber,
                                                     "page_id": "newsletter-subscribers"})

    def post(self, request, pk):
        subscriber = get_object_or_404(NewsletterSubscriber, pk=pk)
        form = forms.NewsletterSubscriberForm(request.POST, instance=subscriber)
        if form.is_valid():
            form.save()
            messages.success(request, "Subscriber email updated.")
            return redirect("church:newsletter-subscribers")
        return render(request, self.template_name, {"form": form, "subscriber": subscriber,
                                                     "page_id": "newsletter-subscribers"})


class NewsletterSubscriberDeleteView(SuperAdminRequiredMixin, View):
    def post(self, request, pk):
        subscriber = get_object_or_404(NewsletterSubscriber, pk=pk)
        subscriber.delete()
        messages.success(request, "Subscriber removed from the newsletter list.")
        return redirect("church:newsletter-subscribers")


class NewsletterPreviewView(SuperAdminRequiredMixin, View):
    def get(self, request):
        return self.render_preview(request.GET)

    def post(self, request):
        return self.render_preview(request.POST)

    def render_preview(self, values):
        return HttpResponse(render_to_string("emails/newsletter.html", {
            "subject": values.get("subject", "").strip() or "A note from KP Global",
            "preheader": values.get("preheader", "").strip() or "News and updates from KP Global",
            "heading": values.get("heading", "").strip() or "Hello from KP Global",
            "body_html": values.get("body_html", "").strip() or "<p>Your newsletter content will appear here.</p>",
            "button_text": values.get("button_text", "").strip(),
            "button_url": values.get("button_url", "").strip(),
            "preview": True,
        }))


class NewsletterComposeView(SuperAdminRequiredMixin, View):
    template_name = "dashboard/newsletter-compose.html"

    def get(self, request):
        form = forms.NewsletterComposeForm()
        return self.render_page(request, form)

    def post(self, request):
        form = forms.NewsletterComposeForm(request.POST)
        if not form.is_valid():
            return self.render_page(request, form)

        subscribers = list(NewsletterSubscriber.objects.order_by("pk").values_list("email", flat=True))
        if not subscribers:
            messages.warning(request, "There are no subscribers to send this newsletter to yet.")
            return self.render_page(request, form)

        data = form.cleaned_data
        html_body = render_to_string("emails/newsletter.html", {
            "subject": data["subject"],
            "preheader": data["preheader"] or data["subject"],
            "heading": data["heading"],
            "body_html": data["body_html"],
            "button_text": data["button_text"],
            "button_url": data["button_url"],
            "preview": False,
        })
        text_body = strip_tags(data["body_html"]).strip()
        sent_recipients = 0
        try:
            for offset in range(0, len(subscribers), 50):
                batch = subscribers[offset:offset + 50]
                email = EmailMultiAlternatives(
                    subject=data["subject"], body=text_body, from_email=None, bcc=batch,
                )
                email.attach_alternative(html_body, "text/html")
                if not email.send():
                    raise RuntimeError("The email backend did not accept a message batch.")
                sent_recipients += len(batch)
        except Exception:
            messages.error(request, f"The newsletter could not be sent completely. {sent_recipients} recipient(s) were accepted before the error.")
            return self.render_page(request, form)

        messages.success(request, f"Newsletter sent to {len(subscribers)} subscriber(s).")
        return redirect("church:newsletter-compose")

    def render_page(self, request, form):
        return render(request, self.template_name, {
            "form": form,
            "subscriber_count": NewsletterSubscriber.objects.count(),
            "page_id": "newsletter-compose",
        })


class GalleryManagementView(SuperAdminRequiredMixin, View):
    template_name = "dashboard/gallery.html"

    def get(self, request):
        from django.db.models import Count

        images = GalleryImage.objects.select_related("branch").order_by("-uploaded_at", "-pk")
        category = request.GET.get("type", "")
        branch_id = request.GET.get("branch", "")
        query = request.GET.get("q", "").strip()
        if category in GalleryImage.Category.values:
            images = images.filter(category=category)
        if branch_id.isdigit():
            images = images.filter(branch_id=branch_id)
        if query:
            images = images.filter(Q(title__icontains=query) | Q(branch__name__icontains=query))
        totals = GalleryImage.objects.aggregate(
            count=Count("pk"), categories=Count("category", distinct=True), locations=Count("branch", distinct=True),
        )
        page_obj = Paginator(images, GALLERY_PAGE_SIZE).get_page(request.GET.get("page"))
        return render(request, self.template_name, {
            "form": forms.GalleryUploadForm(),
            "images": page_obj,
            "page_obj": page_obj,
            "total_photos": totals["count"],
            "photo_type_count": totals["categories"],
            "photo_location_count": totals["locations"],
            "branches": Branch.objects.order_by("name"),
            "gallery_categories": GalleryImage.Category.choices,
            "selected_type": category,
            "selected_branch": branch_id,
            "query": query,
            "page_id": "gallery",
        })

    def post(self, request):
        is_ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"

        def upload_error(message, status=400):
            if is_ajax:
                return JsonResponse({"error": message}, status=status)
            messages.error(request, message)
            return self.get(request)

        form = forms.GalleryUploadForm(request.POST)
        uploads = request.FILES.getlist("images")
        if not form.is_valid():
            if is_ajax:
                return upload_error("Choose a valid photo category and location.")
            for errors in form.errors.values():
                for error in errors:
                    messages.error(request, error)
            return self.get(request)
        if not uploads:
            return upload_error("Choose at least one photo to upload.")
        if len(uploads) > 30:
            return upload_error("Upload up to 30 photos at a time.")
        if sum(upload.size for upload in uploads) > 80 * 1024 * 1024:
            return upload_error("The selected photos exceed the 80 MB total upload limit. Choose fewer photos.")

        from django.core.exceptions import ValidationError
        from .gallery import save_gallery_image

        prepared = []
        try:
            for upload in uploads:
                prepared.append(save_gallery_image(
                    upload, title=Path(upload.name).stem,
                    category=form.cleaned_data["category"], branch=form.cleaned_data["branch"],
                ))
        except ValidationError as exc:
            return upload_error(" ".join(exc.messages))
        except Exception:
            import logging
            logging.getLogger(__name__).exception("Gallery photo processing failed")
            return upload_error("The server could not process one of these photos. Try JPG or PNG, or choose a smaller batch.", 500)
        try:
            for item in prepared:
                item.save()
        except Exception:
            import logging
            logging.getLogger(__name__).exception("Gallery photo save failed")
            return upload_error("The server could not save these photos. Check that the media folder is writable and try a smaller batch.", 500)
        if is_ajax:
            messages.success(request, f"Uploaded {len(prepared)} photo{'s' if len(prepared) != 1 else ''}.")
            return JsonResponse({"uploaded": len(prepared)})
        messages.success(request, f"Uploaded {len(prepared)} photo{'s' if len(prepared) != 1 else ''}.")
        return redirect("church:gallery_manage")


class GalleryImageDeleteView(SuperAdminRequiredMixin, View):
    def post(self, request, pk):
        item = get_object_or_404(GalleryImage, pk=pk)
        item.image.delete(save=False)
        item.delete()
        messages.success(request, "Gallery photo deleted.")
        return redirect(_gallery_return_url(request))


class GalleryImageBulkDeleteView(SuperAdminRequiredMixin, View):
    """Delete several selected photos in one action from the gallery grid."""

    def post(self, request):
        ids = [int(pk) for pk in request.POST.getlist("ids") if pk.isdigit()]
        return_url = _gallery_return_url(request)
        if not ids:
            messages.error(request, "Select at least one photo to delete.")
            return redirect(return_url)

        items = list(GalleryImage.objects.filter(pk__in=ids))
        for item in items:
            item.image.delete(save=False)
            item.delete()
        count = len(items)
        messages.success(request, f"Deleted {count} photo{'s' if count != 1 else ''}.")
        return redirect(return_url)


class NoteListView(LoginRequiredMixin, ListView):
    model = Note
    template_name = "dashboard/notes/list.html"
    context_object_name = "notes"

    def get_queryset(self):
        queryset = Note.objects.filter(
            user=self.request.user
        ).order_by("-is_pinned", "-updated_at")

        category = self.request.GET.get("category", "")
        query = self.request.GET.get("q", "").strip()

        if category in Note.Category.values:
            queryset = queryset.filter(category=category)

        if query:
            from django.db.models import Q

            queryset = queryset.filter(
                Q(title__icontains=query)
                | Q(body__icontains=query)
                | Q(scripture__icontains=query)
            )

        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["categories"] = Note.Category.choices
        context["selected_category"] = self.request.GET.get(
            "category", ""
        )
        context["search_query"] = self.request.GET.get("q", "")
        context["total_notes"] = Note.objects.filter(
            user=self.request.user
        ).count()
        return context


class NoteCreateView(LoginRequiredMixin, CreateView):
    model = Note
    form_class = NoteForm
    template_name = "dashboard/notes/form.html"
    success_url = reverse_lazy("church:notes")

    def form_valid(self, form):
        form.instance.user = self.request.user
        return super().form_valid(form)


class NoteUpdateView(LoginRequiredMixin, UpdateView):
    model = Note
    form_class = NoteForm
    template_name = "dashboard/notes/form.html"
    success_url = reverse_lazy("church:notes")

    def get_queryset(self):
        return Note.objects.filter(user=self.request.user)


class NoteDeleteView(LoginRequiredMixin, DeleteView):
    model = Note
    template_name = "dashboard/notes/confirm_delete.html"
    success_url = reverse_lazy("church:notes")

    def get_queryset(self):
        return Note.objects.filter(user=self.request.user)



@staff_member_required(login_url="/admin/login/")
@require_http_methods(["GET", "POST"])
def push_notification_admin(request):
    """
    Staff dashboard for sending push notifications to:
    - All users with registered push tokens
    - One or more selected registered users
    """

    if request.method == "POST":
        form = PushNotificationForm(request.POST)

        if form.is_valid():
            title = form.cleaned_data["title"]
            message = form.cleaned_data["message"]
            target = form.cleaned_data["target"]

            if target == "all":
                recipient_ids = (
                    DevicePushToken.objects
                    .order_by()
                    .values_list("user_id", flat=True)
                    .distinct()
                )
                recipients = User.objects.filter(
                    pk__in=recipient_ids
                ).order_by("pk")
            else:
                selected_users = form.cleaned_data["users"]
                recipients = selected_users.order_by("pk")

            sent_to_users = 0
            attempted_devices = 0
            failed_requests = 0
            errors = []

            # Get each user's registered device count before sending.
            for recipient in recipients.iterator():
                device_count = DevicePushToken.objects.filter(
                    user_id=recipient.pk
                ).count()

                if not device_count:
                    continue

                try:
                    results = send_push_to_user(
                        user=recipient,
                        title=title,
                        message=message,
                        data={
                            "route": "/notifications",
                        },
                    )

                    # Assumes the service returns one result per attempted
                    # device, as in the existing service implementation.
                    if results is None:
                        results = []

                    if isinstance(results, dict):
                        results = [results]

                    results = list(results)
                    attempted_devices += max(
                        device_count,
                        len(results),
                    )

                    failed = sum(
                        1
                        for result in results
                        if isinstance(result, dict)
                        and (
                            "error" in result
                            or result.get("status") == "error"
                        )
                    )
                    failed_requests += failed

                    if failed < len(results):
                        sent_to_users += 1

                except Exception:
                    # Keep sending to other users if one send fails.
                    errors.append(
                        f"Could not submit notification for user #{recipient.pk}."
                    )

            if errors:
                messages.warning(
                    request,
                    (
                        f"Notification processing finished. "
                        f"{sent_to_users} user(s) processed successfully; "
                        f"{len(errors)} user(s) encountered an error."
                    ),
                )
            elif sent_to_users:
                messages.success(
                    request,
                    (
                        f"Notification submission completed for "
                        f"{sent_to_users} user(s). "
                        f"Approximately {attempted_devices} device(s) targeted."
                    ),
                )
            else:
                messages.warning(
                    request,
                    "No notification submissions were confirmed. Check that the selected users have registered device tokens and review your server logs.",
                )

            if failed_requests:
                messages.warning(
                    request,
                    f"The service reported {failed_requests} failed push request(s).",
                )

            for error in errors[:5]:
                messages.error(request, error)

            return redirect("church:push-notification-admin")

    else:
        form = PushNotificationForm()

    # Registered devices for the dashboard table.
    devices = (
        DevicePushToken.objects
        .select_related("user")
        .order_by("-updated_at")
    )

    registered_user_ids = (
        DevicePushToken.objects
        .order_by()
        .values_list("user_id", flat=True)
        .distinct()
    )

    registered_users = User.objects.filter(
        pk__in=registered_user_ids
    ).order_by("username", "email")

    def display_name(user):
        return (
            user.get_full_name()
            or getattr(user, "email", "")
            or getattr(user, "username", "")
            or f"User #{user.pk}"
        )

    device_rows = [
        {
            "device": device,
            "display_name": display_name(device.user),
        }
        for device in devices
    ]

    recipient_rows = [
        {
            "user": user,
            "display_name": display_name(user),
        }
        for user in registered_users
    ]

    context = {
        "form": form,
        "device_rows": device_rows,
        "recipient_rows": recipient_rows,
        "total_devices": devices.count(),
        "total_users": registered_users.count(),
        "page_id": "push-notifications",
    }

    # IMPORTANT:
    # Merge your project's existing dashboard context here.
    # dashboard/base.html also expects dash_sub, dash_role,
    # dash_role_label, dash_groups, user, and possibly dash_unread.
    #
    # Use the same context helper as your other dashboard views.
    # Example, if your project has such a helper:
    # context.update(get_dashboard_context(request))

    return render(
        request,
        "dashboard/push-notifications.html",
        context,
    )
