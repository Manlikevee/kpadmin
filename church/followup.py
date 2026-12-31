"""Follow-up personnel: read-only access to the members of the campus they serve at,
and the switch campus admins use to put a worker on (or take them off) the follow-up team.

Follow-up personnel see contact details, cell group and attendance. They cannot add,
edit or delete members, and they do not see notes, addresses or birth dates.
"""
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View

from accounts.access import branches_for, scope_to_branches
from accounts.mixins import StaffRequiredMixin

from .attendance import attendance_summary
from .models import Branch, Member, WorkerAssignment

User = get_user_model()


def follow_up_branches(user):
    """Campuses where this follow-up person has an active assignment."""
    if not (user.is_authenticated and user.is_follow_up):
        return Branch.objects.none()
    ids = WorkerAssignment.objects.filter(user=user, is_active=True).values_list("branch_id", flat=True)
    return Branch.objects.filter(pk__in=ids)


class FollowUpRequiredMixin(LoginRequiredMixin):
    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not request.user.is_follow_up:
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def members(self):
        return (Member.objects.filter(branch__in=follow_up_branches(self.request.user))
                .exclude(status=Member.Status.INACTIVE).select_related("branch"))


class CampusMembers(FollowUpRequiredMixin, View):
    def get(self, request):
        q = (request.GET.get("q") or "").strip()[:100]
        members = self.members()
        if q:
            members = members.filter(Q(full_name__icontains=q) | Q(phone__icontains=q) | Q(cell_group__icontains=q))
        return render(request, "dashboard/campus-members.html", {
            "page_id": "campus-members", "members": members.order_by("full_name"), "q": q,
            "campuses": follow_up_branches(request.user).order_by("name"),
        })


class CampusMemberDetail(FollowUpRequiredMixin, View):
    def get(self, request, pk):
        member = get_object_or_404(self.members(), pk=pk)
        return render(request, "dashboard/campus-member.html", {
            "page_id": "campus-members", "member": member,
            "attendance": attendance_summary(member, follow_up_branches(request.user)),
        })


def serves_outside(acting_user, person):
    """True when ``person`` serves at a campus ``acting_user`` does not manage.

    The follow-up role opens the members of every campus the person serves at, so only
    someone who manages all of those campuses may give it or take it away.
    """
    if acting_user.is_super_admin:
        return False
    return (WorkerAssignment.objects.filter(user=person, is_active=True)
            .exclude(branch__in=branches_for(acting_user)).exists())


OUTSIDE_MESSAGE = ("{name} also serves at another campus, so only the main admin can change "
                   "their follow-up role.")


class FollowUpToggle(StaffRequiredMixin, View):
    """A main admin or the campus's own admin puts a worker on, or takes them off, the follow-up team."""

    def post(self, request, pk):
        qs = scope_to_branches(WorkerAssignment.objects.select_related("user"), request.user)
        person = get_object_or_404(qs, pk=pk).user  # other campuses' workers give 404
        if person.role in (User.Role.WORKER, User.Role.FOLLOW_UP) and serves_outside(request.user, person):
            messages.error(request, OUTSIDE_MESSAGE.format(name=person.display_name))
            return redirect("church:workers")
        if person.role == User.Role.WORKER:
            person.role = User.Role.FOLLOW_UP
            messages.success(request, f"{person.display_name} is now on the follow-up team.")
        elif person.role == User.Role.FOLLOW_UP:
            person.role = User.Role.WORKER
            messages.success(request, f"{person.display_name} is no longer on the follow-up team.")
        else:
            messages.error(request, "Only a worker can be put on the follow-up team.")
            return redirect("church:workers")
        person.save(update_fields=["role"])
        return redirect("church:workers")
