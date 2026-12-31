from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from church.models import Member, Ministry, WorkerAssignment
from church.tests_helpers import make_branch, make_user

User = get_user_model()


class MemberDetailsTests(TestCase):
    def setUp(self):
        self.ba1 = make_user("ba1@example.org", User.Role.BRANCH_ADMIN)
        self.ba2 = make_user("ba2@example.org", User.Role.BRANCH_ADMIN)
        self.luton = make_branch("Luton", self.ba1)
        self.hq = make_branch("Peterborough", self.ba2)
        self.ada = Member.objects.create(full_name="Ada Obi", branch=self.luton)
        self.client.force_login(self.ba1)

    def form(self, **changes):
        data = {"full_name": "Ada Obi", "email": "", "phone": "", "branch": self.luton.pk,
                "joined_on": timezone.localdate().isoformat(), "date_of_birth": "", "address": "",
                "cell_group": "", "notes": "", "status": "active"}
        data.update(changes)
        return data

    def test_new_fields_are_optional(self):
        r = self.client.post(reverse("church:member_edit", args=[self.ada.pk]), self.form())
        self.assertEqual(r.status_code, 302)
        self.ada.refresh_from_db()
        self.assertEqual((self.ada.date_of_birth, self.ada.address, self.ada.cell_group), (None, "", ""))

    def test_campus_admin_saves_birth_date_address_and_cell_group(self):
        r = self.client.post(reverse("church:member_edit", args=[self.ada.pk]),
                             self.form(date_of_birth="1994-03-02", address="1 Sample Road", cell_group="Sample cell"))
        self.assertEqual(r.status_code, 302)
        self.ada.refresh_from_db()
        self.assertEqual((self.ada.date_of_birth, self.ada.address, self.ada.cell_group),
                         (date(1994, 3, 2), "1 Sample Road", "Sample cell"))

    def test_member_page_shows_them(self):
        Member.objects.filter(pk=self.ada.pk).update(date_of_birth=date(1994, 3, 2), address="1 Sample Road",
                                                     cell_group="Sample cell")
        r = self.client.get(reverse("church:member_detail", args=[self.ada.pk]))
        self.assertContains(r, "2 March 1994")
        self.assertContains(r, "1 Sample Road")
        self.assertContains(r, "Sample cell")

    def test_future_birth_date_is_refused(self):
        tomorrow = (timezone.localdate() + timedelta(days=1)).isoformat()
        r = self.client.post(reverse("church:member_edit", args=[self.ada.pk]), self.form(date_of_birth=tomorrow))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "cannot be in the future")
        self.ada.refresh_from_db()
        self.assertIsNone(self.ada.date_of_birth)

    def test_add_member_takes_the_new_fields(self):
        r = self.client.post(reverse("church:member_create"),
                             self.form(full_name="Ben Cole", date_of_birth="2000-01-15", cell_group="Sample cell"))
        self.assertEqual(r.status_code, 302)
        ben = Member.objects.get(full_name="Ben Cole")
        self.assertEqual((ben.date_of_birth, ben.cell_group, ben.branch), (date(2000, 1, 15), "Sample cell", self.luton))

    def test_other_campus_admin_cannot_edit(self):
        self.client.force_login(self.ba2)
        r = self.client.post(reverse("church:member_edit", args=[self.ada.pk]), self.form(address="Changed"))
        self.assertEqual(r.status_code, 404)
        self.ada.refresh_from_db()
        self.assertEqual(self.ada.address, "")

    def test_department_shows_for_a_worker_only_while_active(self):
        worker = make_user("worker@example.org", User.Role.WORKER)
        Member.objects.filter(pk=self.ada.pk).update(user=worker)
        ushers = Ministry.objects.create(name="Sample ushering", branch=self.luton)
        old = Ministry.objects.create(name="Sample old team", branch=self.luton)
        WorkerAssignment.objects.create(user=worker, branch=self.luton, ministry=ushers, title="Door")
        WorkerAssignment.objects.create(user=worker, branch=self.luton, ministry=old, is_active=False)
        r = self.client.get(reverse("church:member_detail", args=[self.ada.pk]))
        self.assertContains(r, "Department")
        self.assertContains(r, "Sample ushering (Door)")
        self.assertNotContains(r, "Sample old team")

    def test_no_department_row_for_a_member_who_is_not_a_worker(self):
        r = self.client.get(reverse("church:member_detail", args=[self.ada.pk]))
        self.assertNotContains(r, "<dt>Department</dt>")
