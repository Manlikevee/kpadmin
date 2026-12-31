from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from church.forms import WorkerAssignmentForm
from church.models import Attendance, Member, Ministry, WorkerAssignment
from church.services import sync_branch_admin_roles
from church.tests_helpers import make_branch, make_user

User = get_user_model()
R = User.Role


class FollowUpCase(TestCase):
    def setUp(self):
        self.sa = make_user("super@example.org", R.SUPER_ADMIN)
        self.ba1 = make_user("ba1@example.org", R.BRANCH_ADMIN)
        self.ba2 = make_user("ba2@example.org", R.BRANCH_ADMIN)
        self.fu = make_user("fu@example.org", R.FOLLOW_UP)
        self.worker = make_user("worker@example.org", R.WORKER)
        self.plain = make_user("mem@example.org")
        self.luton = make_branch("Luton", self.ba1)
        self.hq = make_branch("Peterborough", self.ba2)
        self.fu_job = WorkerAssignment.objects.create(user=self.fu, branch=self.luton)
        self.worker_job = WorkerAssignment.objects.create(user=self.worker, branch=self.luton)
        self.ada = Member.objects.create(full_name="Ada Obi", branch=self.luton, phone="07000000001",
                                         cell_group="Sample cell", address="1 Sample Road", notes="Private note")
        self.gone = Member.objects.create(full_name="Gone Away", branch=self.luton, status=Member.Status.INACTIVE)
        self.hq_member = Member.objects.create(full_name="Hq Person", branch=self.hq)
        self.list_url = reverse("church:campus_members")


class RoleTests(FollowUpCase):
    def test_follow_up_counts_as_a_worker_everywhere_else(self):
        self.assertTrue(self.fu.is_worker)
        self.assertTrue(self.fu.is_follow_up)
        self.assertTrue(self.fu.has_role("worker"))
        self.assertFalse(self.fu.has_role("branch_admin"))
        self.assertFalse(self.fu.is_staff_role)
        self.assertFalse(self.worker.is_follow_up)

    def test_follow_up_lands_on_the_worker_dashboard(self):
        self.client.force_login(self.fu)
        r = self.client.get(reverse("church:home"))
        self.assertRedirects(r, reverse("church:worker_dashboard"))

    def test_menu(self):
        for user, shown in ((self.fu, True), (self.worker, False), (self.plain, False)):
            self.client.force_login(user)
            r = self.client.get(reverse("church:home"), follow=True)
            check = self.assertContains if shown else self.assertNotContains
            check(r, f'href="{self.list_url}"')
            check(r, f'href="{reverse("church:attendance")}"')

    def test_becoming_campus_admin_still_promotes_a_follow_up_person(self):
        self.luton.admins.add(self.fu)
        sync_branch_admin_roles(self.luton)
        self.fu.refresh_from_db()
        self.assertEqual(self.fu.role, R.BRANCH_ADMIN)


class CampusMembersTests(FollowUpCase):
    def test_follow_up_sees_only_their_campus_active_members(self):
        self.client.force_login(self.fu)
        r = self.client.get(self.list_url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Ada Obi")
        self.assertContains(r, "07000000001")
        self.assertNotContains(r, "Gone Away")
        self.assertNotContains(r, "Hq Person")

    def test_everyone_else_is_kept_out(self):
        for user in (self.worker, self.plain, self.ba1, self.sa):
            self.client.force_login(user)
            self.assertEqual(self.client.get(self.list_url).status_code, 403, user.email)
            self.assertEqual(self.client.get(reverse("church:campus_member", args=[self.ada.pk])).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(self.list_url).status_code, 302)

    def test_search(self):
        Member.objects.create(full_name="Ben Cole", branch=self.luton)
        self.client.force_login(self.fu)
        r = self.client.get(self.list_url, {"q": "sample cell"})
        self.assertContains(r, "Ada Obi")
        self.assertNotContains(r, "Ben Cole")

    def test_member_page_shows_contact_and_attendance_but_not_private_details(self):
        Attendance.objects.create(member=self.ada, branch=self.luton, service_date="2026-12-27",
                                  service_name="Sunday service", status="present", marked_by=self.fu)
        self.client.force_login(self.fu)
        r = self.client.get(reverse("church:campus_member", args=[self.ada.pk]))
        self.assertContains(r, "07000000001")
        self.assertContains(r, "Sample cell")
        self.assertContains(r, "Sunday service")
        self.assertNotContains(r, "1 Sample Road")
        self.assertNotContains(r, "Private note")
        self.assertNotContains(r, "Edit")

    def test_other_campus_and_inactive_members_give_404(self):
        self.client.force_login(self.fu)
        for member in (self.hq_member, self.gone):
            self.assertEqual(self.client.get(reverse("church:campus_member", args=[member.pk])).status_code, 404)

    def test_follow_up_cannot_use_the_admin_member_pages(self):
        self.client.force_login(self.fu)
        for name, args in (("members", []), ("member_create", []), ("member_detail", [self.ada.pk]),
                           ("member_edit", [self.ada.pk])):
            self.assertEqual(self.client.get(reverse(f"church:{name}", args=args)).status_code, 403, name)
        self.assertEqual(self.client.post(reverse("church:member_delete", args=[self.ada.pk])).status_code, 403)
        self.assertTrue(Member.objects.filter(pk=self.ada.pk).exists())

    def test_access_ends_when_the_assignment_is_switched_off(self):
        WorkerAssignment.objects.filter(pk=self.fu_job.pk).update(is_active=False)
        self.client.force_login(self.fu)
        self.assertNotContains(self.client.get(self.list_url), "Ada Obi")
        self.assertEqual(self.client.get(reverse("church:campus_member", args=[self.ada.pk])).status_code, 404)

    def test_follow_up_with_no_campus_sees_a_plain_message(self):
        loose = make_user("loose@example.org", R.FOLLOW_UP)
        self.client.force_login(loose)
        self.assertContains(self.client.get(self.list_url), "No campus yet")


class TeamSwitchTests(FollowUpCase):
    def toggle(self, user, job):
        self.client.force_login(user)
        return self.client.post(reverse("church:worker_follow_up", args=[job.pk]))

    def role(self, user):
        user.refresh_from_db()
        return user.role

    def test_campus_admin_adds_and_removes(self):
        self.assertEqual(self.toggle(self.ba1, self.worker_job).status_code, 302)
        self.assertEqual(self.role(self.worker), R.FOLLOW_UP)
        self.toggle(self.ba1, self.worker_job)
        self.assertEqual(self.role(self.worker), R.WORKER)

    def test_main_admin_can(self):
        self.toggle(self.sa, self.worker_job)
        self.assertEqual(self.role(self.worker), R.FOLLOW_UP)

    def test_other_campus_admin_cannot(self):
        self.assertEqual(self.toggle(self.ba2, self.worker_job).status_code, 404)
        self.assertEqual(self.role(self.worker), R.WORKER)

    def test_workers_follow_up_and_members_cannot(self):
        for user in (self.worker, self.fu, self.plain):
            self.assertEqual(self.toggle(user, self.worker_job).status_code, 403, user.email)
        self.assertEqual(self.role(self.worker), R.WORKER)

    def test_get_changes_nothing(self):
        self.client.force_login(self.ba1)
        self.assertEqual(self.client.get(reverse("church:worker_follow_up", args=[self.worker_job.pk])).status_code, 405)
        self.assertEqual(self.role(self.worker), R.WORKER)

    def test_a_campus_admin_is_never_changed_by_the_switch(self):
        job = WorkerAssignment.objects.create(user=self.ba2, branch=self.luton)
        self.toggle(self.ba1, job)
        self.assertEqual(self.role(self.ba2), R.BRANCH_ADMIN)

    def form(self, person, **extra):
        data = {"user": person.pk, "branch": self.luton.pk, "ministry": "", "title": "", "is_active": "on"}
        data.update(extra)
        form = WorkerAssignmentForm(data, acting_user=self.ba1)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        return self.role(person)

    def test_add_worker_form_with_the_box_ticked(self):
        self.assertEqual(self.form(self.plain, follow_up="on"), R.FOLLOW_UP)

    def test_add_worker_form_without_the_box_keeps_todays_behaviour(self):
        self.assertEqual(self.form(self.plain), R.WORKER)

    def test_add_worker_form_never_takes_follow_up_away_or_touches_admins(self):
        team = Ministry.objects.create(name="Sample team", branch=self.luton)
        self.assertEqual(self.form(self.fu, ministry=team.pk), R.FOLLOW_UP)
        self.assertEqual(self.form(self.ba2, follow_up="on"), R.BRANCH_ADMIN)

    def test_workers_page_shows_the_switch_and_the_label(self):
        self.client.force_login(self.ba1)
        r = self.client.get(reverse("church:workers"))
        self.assertContains(r, "Add to follow-up")
        self.assertContains(r, "Remove from follow-up")
        self.assertContains(r, "Follow-up team (can see this campus")


class OtherCampusGuardTests(FollowUpCase):
    """The follow-up role opens every campus the person serves at, so a campus admin
    may only change it for people who serve at their own campuses alone."""

    def toggle(self, user, job):
        self.client.force_login(user)
        return self.client.post(reverse("church:worker_follow_up", args=[job.pk]), follow=True)

    def role(self, user):
        user.refresh_from_db()
        return user.role

    def test_campus_admin_cannot_give_it_to_someone_who_also_serves_elsewhere(self):
        WorkerAssignment.objects.create(user=self.worker, branch=self.hq)
        response = self.toggle(self.ba1, self.worker_job)
        self.assertEqual(self.role(self.worker), R.WORKER)
        self.assertContains(response, "only the main admin")

    def test_campus_admin_cannot_take_it_from_someone_who_also_serves_elsewhere(self):
        WorkerAssignment.objects.create(user=self.fu, branch=self.hq)
        self.toggle(self.ba1, self.fu_job)
        self.assertEqual(self.role(self.fu), R.FOLLOW_UP)

    def test_an_inactive_assignment_elsewhere_does_not_block(self):
        WorkerAssignment.objects.create(user=self.worker, branch=self.hq, is_active=False)
        self.toggle(self.ba1, self.worker_job)
        self.assertEqual(self.role(self.worker), R.FOLLOW_UP)

    def test_main_admin_still_can(self):
        WorkerAssignment.objects.create(user=self.worker, branch=self.hq)
        self.toggle(self.sa, self.worker_job)
        self.assertEqual(self.role(self.worker), R.FOLLOW_UP)

    def test_an_admin_of_both_campuses_can(self):
        self.hq.admins.add(self.ba1)
        WorkerAssignment.objects.create(user=self.worker, branch=self.hq)
        self.toggle(self.ba1, self.worker_job)
        self.assertEqual(self.role(self.worker), R.FOLLOW_UP)

    def form(self, acting, person, **extra):
        data = {"user": person.pk, "branch": self.luton.pk, "ministry": "", "title": "", "is_active": "on"}
        data.update(extra)
        return WorkerAssignmentForm(data, acting_user=acting)

    def test_add_worker_box_is_refused_for_someone_who_serves_elsewhere(self):
        other = make_user("hqworker@example.org", R.WORKER)
        WorkerAssignment.objects.create(user=other, branch=self.hq)
        form = self.form(self.ba1, other, follow_up="on")
        self.assertFalse(form.is_valid())
        self.assertIn("follow_up", form.errors)
        self.assertEqual(self.role(other), R.WORKER)
        self.assertTrue(self.form(self.ba1, other).is_valid())            # adding them as a worker is still fine
        self.assertTrue(self.form(self.sa, other, follow_up="on").is_valid())  # the main admin may


class MovedMemberHistoryTests(FollowUpCase):
    """A member who moved campus: the new campus does not see the old campus's records."""

    def setUp(self):
        super().setUp()
        import datetime
        day = datetime.date(2026, 11, 1)
        Attendance.objects.create(member=self.ada, branch=self.hq, service_date=day, service_key="regular",
                                  service_name="Old campus service", status="present", marked_by=self.ba2)
        Attendance.objects.create(member=self.ada, branch=self.luton, service_date=day, service_key="regular",
                                  service_name="New campus service", status="absent", marked_by=self.ba1)

    def test_follow_up_page_shows_only_their_campus(self):
        self.client.force_login(self.fu)
        response = self.client.get(reverse("church:campus_member", args=[self.ada.pk]))
        self.assertContains(response, "New campus service")
        self.assertNotContains(response, "Old campus service")
        self.assertEqual(response.context["attendance"]["total"], 1)

    def test_campus_admin_page_shows_only_their_campuses(self):
        self.client.force_login(self.ba1)
        response = self.client.get(reverse("church:member_detail", args=[self.ada.pk]))
        self.assertContains(response, "New campus service")
        self.assertNotContains(response, "Old campus service")

    def test_main_admin_sees_everything(self):
        self.client.force_login(self.sa)
        response = self.client.get(reverse("church:member_detail", args=[self.ada.pk]))
        self.assertContains(response, "Old campus service")
        self.assertEqual(response.context["attendance"]["total"], 2)
