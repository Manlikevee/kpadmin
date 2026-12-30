from datetime import datetime, time, timedelta
from datetime import timezone as dt_timezone
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from church.attendance import campus_today, event_occurs_on, fixed_weekdays, service_options
from church.models import Attendance, Event, Member, WorkerAssignment
from church.tests_helpers import make_branch, make_user

User = get_user_model()
S = Attendance.Status


class AttendanceCase(TestCase):
    def setUp(self):
        self.url = reverse("church:attendance")
        self.today = timezone.localdate()
        # A service that is firmly in the past (two days back, so the "finish by noon" window is over).
        self.yesterday = self.today - timedelta(days=2)
        self.tomorrow = self.today + timedelta(days=1)
        self.sa = make_user("super@example.org", User.Role.SUPER_ADMIN)
        self.ba1 = make_user("ba1@example.org", User.Role.BRANCH_ADMIN)
        self.ba2 = make_user("ba2@example.org", User.Role.BRANCH_ADMIN)
        # "worker" here is on the follow-up team; plain_worker serves at Luton but is not.
        self.worker = make_user("worker@example.org", User.Role.FOLLOW_UP)
        self.plain_worker = make_user("plain@example.org", User.Role.WORKER)
        self.plain = make_user("mem@example.org")
        self.luton = make_branch("Luton", self.ba1, service_times="Tuesday 6:30 PM\nSunday 10:00 AM")
        self.hq = make_branch("Peterborough", self.ba2)
        WorkerAssignment.objects.create(user=self.worker, branch=self.luton)
        WorkerAssignment.objects.create(user=self.plain_worker, branch=self.luton)
        self.ada = Member.objects.create(full_name="Ada Obi", branch=self.luton)
        self.ben = Member.objects.create(full_name="Ben Cole", branch=self.luton)
        self.gone = Member.objects.create(full_name="Gone Away", branch=self.luton, status=Member.Status.INACTIVE)
        self.hq_member = Member.objects.create(full_name="Hq Person", branch=self.hq)

    def post(self, user, day, statuses, branch=None, service="regular"):
        self.client.force_login(user)
        data = {"branch": (branch or self.luton).pk, "date": day.isoformat(), "service": service}
        for m, s in statuses.items():
            # What the page would have shown for this member when it loaded.
            now = Attendance.objects.filter(member=m, branch=data["branch"], service_date=day,
                                            service_key=service).values_list("status", flat=True).first()
            data[f"orig_{m.pk}"] = now or "not_marked"
            data[f"status_{m.pk}"] = s
        return self.client.post(self.url, data)

    def at(self, year, month, day, hour, minute=0):
        moment = datetime(year, month, day, hour, minute, tzinfo=dt_timezone.utc)
        return mock.patch("django.utils.timezone.now", return_value=moment)

    def record(self, member, day, service="regular"):
        return Attendance.objects.filter(member=member, service_date=day, service_key=service).first()


class AttendancePageTests(AttendanceCase):
    def test_login_required(self):
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_plain_member_is_kept_out(self):
        self.client.force_login(self.plain)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.post(self.plain, self.today, {self.ada: "present"}).status_code, 403)
        self.assertEqual(Attendance.objects.count(), 0)

    def test_plain_worker_is_kept_out(self):
        self.client.force_login(self.plain_worker)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.post(self.plain_worker, self.today, {self.ada: "present"}).status_code, 403)
        self.assertEqual(Attendance.objects.count(), 0)

    def test_page_lists_only_that_campus_active_members(self):
        self.client.force_login(self.ba1)
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Ada Obi")
        self.assertContains(r, "Ben Cole")
        self.assertNotContains(r, "Gone Away")
        self.assertNotContains(r, "Hq Person")
        self.assertNotContains(r, "Peterborough")

    def test_super_admin_can_open_any_campus(self):
        self.client.force_login(self.sa)
        r = self.client.get(self.url, {"branch": self.hq.pk})
        self.assertContains(r, "Hq Person")

    def test_worker_without_a_campus_sees_a_plain_message(self):
        loose = make_user("loose@example.org", User.Role.FOLLOW_UP)
        self.client.force_login(loose)
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "No campus to mark yet")

    def test_sidebar_link_for_staff_roles_only(self):
        for user, shown in ((self.sa, True), (self.ba1, True), (self.worker, True), (self.plain_worker, False),
                            (self.plain, False)):
            self.client.force_login(user)
            r = self.client.get(reverse("church:home"), follow=True)
            (self.assertContains if shown else self.assertNotContains)(r, f'href="{self.url}"')


class MarkingTests(AttendanceCase):
    def test_campus_admin_marks_and_name_is_saved(self):
        r = self.post(self.ba1, self.today, {self.ada: "present", self.ben: "absent"})
        self.assertEqual(r.status_code, 302)
        ada = self.record(self.ada, self.today)
        self.assertEqual((ada.status, ada.marked_by, ada.branch), (S.PRESENT, self.ba1, self.luton))
        self.assertEqual(ada.service_name, f"{self.today:%A} service")
        self.assertEqual(self.record(self.ben, self.today).status, S.ABSENT)

    def test_worker_marks_own_campus_today(self):
        self.post(self.worker, self.today, {self.ada: "present"})
        self.assertEqual(self.record(self.ada, self.today).marked_by, self.worker)

    def test_not_marked_leaves_no_row(self):
        self.post(self.ba1, self.today, {self.ada: "not_marked", self.ben: "present"})
        self.assertIsNone(self.record(self.ada, self.today))
        self.assertEqual(Attendance.objects.count(), 1)

    def test_unchanged_rows_keep_their_first_marker(self):
        self.post(self.worker, self.today, {self.ada: "present"})
        self.post(self.ba1, self.today, {self.ada: "present", self.ben: "present"})
        self.assertEqual(self.record(self.ada, self.today).marked_by, self.worker)
        self.assertEqual(self.record(self.ben, self.today).marked_by, self.ba1)

    def test_other_campus_is_refused(self):
        for user in (self.ba1, self.worker):
            r = self.post(user, self.today, {self.hq_member: "present"}, branch=self.hq)
            self.assertEqual(r.status_code, 403)
            self.client.force_login(user)
            self.assertEqual(self.client.get(self.url, {"branch": self.hq.pk}).status_code, 403)
        self.assertEqual(Attendance.objects.count(), 0)

    def test_member_of_another_campus_cannot_be_slipped_in(self):
        self.post(self.ba1, self.today, {self.hq_member: "present", self.gone: "present"})
        self.assertEqual(Attendance.objects.count(), 0)

    def test_invalid_status_is_ignored(self):
        self.post(self.ba1, self.today, {self.ada: "late"})
        self.assertEqual(Attendance.objects.count(), 0)

    def test_confirmed_before_the_service_then_present(self):
        self.post(self.worker, self.tomorrow, {self.ada: "confirmed"})
        self.assertEqual(self.record(self.ada, self.tomorrow).status, S.CONFIRMED)

    def test_present_and_absent_refused_before_the_service(self):
        r = self.post(self.ba1, self.tomorrow, {self.ada: "present", self.ben: "absent"})
        self.assertEqual(Attendance.objects.count(), 0)
        self.assertContains(self.client.get(r.url), "only be set on the day")


class PastServiceTests(AttendanceCase):
    def setUp(self):
        super().setUp()
        Attendance.objects.create(member=self.ada, branch=self.luton, service_date=self.yesterday,
                                  service_name="Service", status=S.ABSENT, marked_by=self.worker)

    def test_worker_cannot_change_a_past_service(self):
        r = self.post(self.worker, self.yesterday, {self.ada: "present", self.ben: "present"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.record(self.ada, self.yesterday).status, S.ABSENT)
        self.assertIsNone(self.record(self.ben, self.yesterday))

    def test_worker_sees_a_past_service_read_only(self):
        self.client.force_login(self.worker)
        r = self.client.get(self.url, {"branch": self.luton.pk, "date": self.yesterday.isoformat()})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "to read only")
        self.assertNotContains(r, "Save attendance")

    def test_campus_admin_corrects_own_past_service(self):
        self.post(self.ba1, self.yesterday, {self.ada: "present"})
        rec = self.record(self.ada, self.yesterday)
        self.assertEqual((rec.status, rec.marked_by), (S.PRESENT, self.ba1))

    def test_super_admin_corrects_any_past_service(self):
        self.post(self.sa, self.yesterday, {self.ada: "present"})
        self.assertEqual(self.record(self.ada, self.yesterday).marked_by, self.sa)

    def test_other_campus_admin_cannot_correct(self):
        self.assertEqual(self.post(self.ba2, self.yesterday, {self.ada: "present"}).status_code, 403)
        self.assertEqual(self.record(self.ada, self.yesterday).status, S.ABSENT)

    def test_campus_admin_who_only_serves_elsewhere_has_no_access_there(self):
        WorkerAssignment.objects.create(user=self.ba2, branch=self.luton)
        self.assertEqual(self.post(self.ba2, self.today, {self.ben: "present"}).status_code, 403)
        self.assertEqual(self.post(self.ba2, self.yesterday, {self.ada: "present"}).status_code, 403)

    def test_a_mark_can_be_cleared_back_to_not_marked(self):
        self.post(self.ba1, self.yesterday, {self.ada: "not_marked"})
        rec = self.record(self.ada, self.yesterday)
        self.assertEqual((rec.status, rec.marked_by), (S.NOT_MARKED, self.ba1))


class ServiceChoiceTests(AttendanceCase):
    def make_event(self, title, day, repeat=Event.Repeat.NONE, branch="luton", **extra):
        start = timezone.make_aware(datetime.combine(day, time(10, 0)))
        extra.setdefault("status", Event.Status.CONFIRMED)
        return Event.objects.create(title=title, start_at=start, repeat=repeat,
                                    branch=self.luton if branch == "luton" else branch, **extra)

    def test_fixed_days_come_from_service_times(self):
        self.assertEqual(fixed_weekdays(self.luton), [1, 6])
        self.assertEqual(fixed_weekdays(self.hq), [])

    def test_event_repeat_rules(self):
        weekly = self.make_event("Sunday Service", self.today - timedelta(days=14), Event.Repeat.WEEKLY)
        self.assertTrue(event_occurs_on(weekly, self.today))
        self.assertFalse(event_occurs_on(weekly, self.today + timedelta(days=1)))
        self.assertFalse(event_occurs_on(weekly, self.today - timedelta(days=21)))
        once = self.make_event("Cross Over", self.today)
        self.assertTrue(event_occurs_on(once, self.today))
        self.assertFalse(event_occurs_on(once, self.tomorrow))

    def test_options_offer_events_and_the_regular_service(self):
        mine = self.make_event("Thanksgiving", self.today)
        everyone = self.make_event("All campuses", self.today, branch=None)
        self.make_event("Elsewhere", self.today, branch=self.hq)
        self.make_event("Called off", self.today, status=Event.Status.CANCELLED)
        keys = [o["key"] for o in service_options(self.luton, self.today)]
        self.assertCountEqual(keys, [f"event-{mine.pk}", f"event-{everyone.pk}", "regular"])

    def test_event_and_regular_service_are_kept_apart(self):
        event = self.make_event("Thanksgiving", self.today)
        self.post(self.ba1, self.today, {self.ada: "present"}, service=f"event-{event.pk}")
        self.post(self.ba1, self.today, {self.ada: "absent"}, service="regular")
        by_event = self.record(self.ada, self.today, f"event-{event.pk}")
        self.assertEqual((by_event.status, by_event.event, by_event.service_name), (S.PRESENT, event, "Thanksgiving"))
        self.assertEqual(self.record(self.ada, self.today).status, S.ABSENT)

    def test_another_campus_event_cannot_be_used(self):
        other = self.make_event("Elsewhere", self.today, branch=self.hq)
        r = self.post(self.ba1, self.today, {self.ada: "present"}, service=f"event-{other.pk}")
        self.assertEqual(Attendance.objects.count(), 0)
        self.assertContains(self.client.get(r.url), "no longer available")

    def test_saving_against_a_cancelled_or_unknown_service_saves_nothing(self):
        event = self.make_event("Thanksgiving", self.today)
        key = f"event-{event.pk}"
        event.status = Event.Status.CANCELLED
        event.save()
        for bad in (key, "event-999999", "made-up", "x" * 5000, ""):
            self.post(self.ba1, self.today, {self.ada: "present"}, service=bad)
        self.assertEqual(Attendance.objects.count(), 0)

    def test_history_survives_a_deleted_event(self):
        event = self.make_event("Thanksgiving", self.today)
        key = f"event-{event.pk}"
        self.post(self.ba1, self.today, {self.ada: "present"}, service=key)
        event.delete()
        rec = self.record(self.ada, self.today, key)
        self.assertEqual((rec.event, rec.service_name), (None, "Thanksgiving"))
        self.client.force_login(self.ba1)
        r = self.client.get(self.url, {"branch": self.luton.pk, "date": self.today.isoformat(), "service": key})
        self.assertContains(r, "Thanksgiving")

    def test_one_row_per_member_per_service(self):
        Attendance.objects.create(member=self.ada, branch=self.luton, service_date=self.today)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Attendance.objects.create(member=self.ada, branch=self.luton, service_date=self.today)


class MemberHistoryTests(AttendanceCase):
    def test_member_page_shows_history_and_totals(self):
        self.post(self.ba1, self.today, {self.ada: "present"})
        Attendance.objects.create(member=self.ada, branch=self.luton, service_date=self.yesterday,
                                  service_name="Tuesday service", status=S.ABSENT, marked_by=self.worker)
        self.client.force_login(self.ba1)
        r = self.client.get(reverse("church:member_detail", args=[self.ada.pk]))
        self.assertContains(r, "2 services recorded")
        Attendance.objects.create(member=self.ada, branch=self.luton, service_date=self.today - timedelta(days=7),
                                  service_name="Older service", status=S.PRESENT, marked_by=self.ba1)
        r2 = self.client.get(reverse("church:member_detail", args=[self.ada.pk]))
        self.assertContains(r2, "3 services recorded")
        self.assertContains(r2, "Present 2")
        self.assertContains(r, "Present 1")
        self.assertContains(r, "Absent 1")
        self.assertContains(r, "Tuesday service")
        self.assertContains(r, self.worker.display_name)

    def test_member_page_with_no_history(self):
        self.client.force_login(self.ba1)
        r = self.client.get(reverse("church:member_detail", args=[self.ben.pk]))
        self.assertContains(r, "No attendance has been marked")

    def test_other_campus_admin_still_cannot_open_the_member(self):
        self.client.force_login(self.ba2)
        self.assertEqual(self.client.get(reverse("church:member_detail", args=[self.ada.pk])).status_code, 404)


class SafeSavingTests(AttendanceCase):
    """Two people marking the same service must not undo each other."""

    def post_seen(self, user, day, seen, now, service="regular"):
        self.client.force_login(user)
        data = {"branch": self.luton.pk, "date": day.isoformat(), "service": service}
        data.update({f"orig_{m.pk}": s for m, s in seen.items()})
        data.update({f"status_{m.pk}": s for m, s in now.items()})
        return self.client.post(self.url, data)

    def test_a_stale_page_does_not_wipe_someone_elses_mark(self):
        # The campus admin's page loaded when nobody was marked.
        seen = {self.ada: "not_marked", self.ben: "not_marked"}
        self.post(self.worker, self.today, {self.ada: "present"})
        # The admin marks Ben only; Ada is still "not_marked" on the stale page.
        self.post_seen(self.ba1, self.today, seen, {self.ada: "not_marked", self.ben: "present"})
        ada = self.record(self.ada, self.today)
        self.assertEqual((ada.status, ada.marked_by), (S.PRESENT, self.worker))
        self.assertEqual(self.record(self.ben, self.today).marked_by, self.ba1)

    def test_a_clash_on_the_same_member_is_left_alone_and_reported(self):
        seen = {self.ada: "not_marked"}
        self.post(self.worker, self.today, {self.ada: "present"})
        r = self.post_seen(self.ba1, self.today, seen, {self.ada: "absent"})
        ada = self.record(self.ada, self.today)
        self.assertEqual((ada.status, ada.marked_by), (S.PRESENT, self.worker))
        self.assertContains(self.client.get(r.url), "already been marked by someone")

    def test_only_changed_rows_need_to_be_sent(self):
        self.post_seen(self.ba1, self.today, {self.ben: "not_marked"}, {self.ben: "present"})
        self.assertEqual(Attendance.objects.count(), 1)

    def test_page_carries_what_was_seen_for_each_member(self):
        self.client.force_login(self.ba1)
        r = self.client.get(self.url)
        self.assertContains(r, f'name="orig_{self.ada.pk}" value="not_marked"')

    def test_odd_campus_values_are_refused_not_crashed(self):
        self.client.force_login(self.ba1)
        for bad in ("\u00b2", "abc", "-1", "9" * 40, "1 OR 1=1"):
            self.assertEqual(self.client.get(self.url, {"branch": bad}).status_code, 403, bad)
            self.assertEqual(self.client.post(self.url, {"branch": bad, "date": self.today.isoformat(),
                                                         "service": "regular"}).status_code, 403, bad)

    def test_bad_or_far_dates_save_nothing(self):
        for bad in ("not-a-date", "", "9999-12-31", "1900-01-01", (self.today + timedelta(days=400)).isoformat()):
            self.client.force_login(self.ba1)
            r = self.client.post(self.url, {"branch": self.luton.pk, "date": bad, "service": "regular",
                                            f"orig_{self.ada.pk}": "not_marked",
                                            f"status_{self.ada.pk}": "confirmed"})
            self.assertEqual(r.status_code, 302, bad)
        self.assertEqual(Attendance.objects.count(), 0)

    def test_members_already_marked_stay_on_the_list_after_moving_or_leaving(self):
        self.post(self.ba1, self.today, {self.ada: "present", self.ben: "absent"})
        Member.objects.filter(pk=self.ada.pk).update(branch=self.hq)
        Member.objects.filter(pk=self.ben.pk).update(status=Member.Status.INACTIVE)
        r = self.client.get(self.url, {"branch": self.luton.pk, "date": self.today.isoformat()})
        self.assertContains(r, "Ada Obi")
        self.assertContains(r, "Ben Cole")
        self.assertEqual((r.context["counts"]["present"], r.context["counts"]["absent"]), (1, 1))
        # ...but they are not offered for a service they were never marked at.
        r2 = self.client.get(self.url, {"branch": self.luton.pk, "date": self.tomorrow.isoformat()})
        self.assertNotContains(r2, "Ada Obi")

    def test_recent_services_table_counts_and_order(self):
        older = self.today - timedelta(days=7)
        self.post(self.ba1, self.today, {self.ada: "present", self.ben: "absent"})
        for member, status in ((self.ada, S.PRESENT), (self.ben, S.PRESENT)):
            Attendance.objects.create(member=member, branch=self.luton, service_date=older,
                                      service_name="Old name" if member == self.ada else "New name", status=status)
        Attendance.objects.create(member=self.hq_member, branch=self.hq, service_date=self.today, status=S.PRESENT)
        recent = list(self.client.get(self.url).context["recent"])
        self.assertEqual([(r["service_date"], r["present"], r["absent"]) for r in recent],
                         [(self.today, 1, 1), (older, 2, 0)])

    def test_fixed_days_understand_short_day_names(self):
        self.luton.service_times = "Sun 9am\nTues 6pm"
        self.assertEqual(fixed_weekdays(self.luton), [1, 6])
        self.luton.service_times = "Thursdays 7pm, Weds prayer"
        self.assertEqual(fixed_weekdays(self.luton), [2, 3])

    def test_fixed_days_ignore_ordinary_words(self):
        self.luton.service_times = "Monthly prayer, Sunrise service, Wedding, Satisfaction, Friendly"
        self.assertEqual(fixed_weekdays(self.luton), [])
        self.luton.service_times = "1st Sunday of the month"
        self.assertEqual(fixed_weekdays(self.luton), [6])

    def test_packed_changes_field_is_understood(self):
        self.client.force_login(self.ba1)
        self.client.post(self.url, {"branch": self.luton.pk, "date": self.today.isoformat(), "service": "regular",
                                    "changes": f"{self.ada.pk}:not_marked:present,{self.ben.pk}:not_marked:absent,"
                                               f"{self.hq_member.pk}:not_marked:present,junk,9:x"})
        self.assertEqual(self.record(self.ada, self.today).status, S.PRESENT)
        self.assertEqual(self.record(self.ben, self.today).status, S.ABSENT)
        self.assertEqual(Attendance.objects.count(), 2)

    def test_a_row_sent_without_what_was_seen_is_left_alone(self):
        self.post(self.worker, self.today, {self.ada: "present"})
        self.client.force_login(self.ba1)
        self.client.post(self.url, {"branch": self.luton.pk, "date": self.today.isoformat(), "service": "regular",
                                    f"status_{self.ada.pk}": "absent"})
        self.assertEqual(self.record(self.ada, self.today).status, S.PRESENT)

    def test_same_value_as_seen_never_touches_the_row(self):
        self.post(self.worker, self.today, {self.ada: "present"})
        self.post_seen(self.ba1, self.today, {self.ada: "not_marked"}, {self.ada: "not_marked"})
        self.assertEqual(self.record(self.ada, self.today).status, S.PRESENT)

    def test_saving_without_a_campus_is_refused(self):
        self.client.force_login(self.sa)
        r = self.client.post(self.url, {"date": self.today.isoformat(), "service": "regular",
                                        f"orig_{self.ada.pk}": "not_marked", f"status_{self.ada.pk}": "present"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(Attendance.objects.count(), 0)

    def test_marked_members_list_is_per_campus_and_per_service(self):
        # Marked at Peterborough, and at a different Luton service: neither puts them on this Luton list.
        Attendance.objects.create(member=self.hq_member, branch=self.hq, service_date=self.today, status=S.PRESENT)
        Attendance.objects.create(member=self.gone, branch=self.luton, service_date=self.today,
                                  service_key="event-77", status=S.PRESENT)
        self.client.force_login(self.ba1)
        r = self.client.get(self.url, {"branch": self.luton.pk, "date": self.today.isoformat(), "service": "regular"})
        self.assertNotContains(r, "Hq Person")
        self.assertNotContains(r, "Gone Away")

    def test_removed_event_lookup_is_per_campus(self):
        Attendance.objects.create(member=self.hq_member, branch=self.hq, service_date=self.today,
                                  service_key="event-77", service_name="Elsewhere", status=S.PRESENT)
        self.post(self.ba1, self.today, {self.ada: "present"}, service="event-77")
        self.assertIsNone(self.record(self.ada, self.today, "event-77"))

    def test_worker_whose_assignment_ended_is_refused(self):
        WorkerAssignment.objects.filter(user=self.worker).update(is_active=False)
        self.assertEqual(self.post(self.worker, self.today, {self.ada: "present"}).status_code, 403)

    def test_recent_table_ignores_cleared_marks_and_stops_at_eight(self):
        for n in range(1, 11):
            Attendance.objects.create(member=self.ada, branch=self.luton, service_date=self.today - timedelta(days=n),
                                      status=S.PRESENT)
        Attendance.objects.create(member=self.ben, branch=self.luton, service_date=self.today, status=S.NOT_MARKED)
        self.client.force_login(self.ba1)
        recent = list(self.client.get(self.url).context["recent"])
        self.assertEqual(len(recent), 8)
        self.assertNotIn(self.today, [r["service_date"] for r in recent])

    def test_member_page_leaves_out_cleared_marks(self):
        Attendance.objects.create(member=self.ben, branch=self.luton, service_date=self.today, status=S.NOT_MARKED)
        self.client.force_login(self.ba1)
        r = self.client.get(reverse("church:member_detail", args=[self.ben.pk]))
        self.assertContains(r, "No attendance has been marked")


class CampusClockTests(AttendanceCase):
    """Each campus counts "today" on its own clock."""

    def test_nigeria_is_an_hour_ahead_of_the_uk_in_winter(self):
        abuja = make_branch("Abuja", self.ba2, country="Nigeria")
        with self.at(2027, 1, 10, 23, 30):  # 23:30 in the UK, 00:30 next day in Nigeria
            self.assertEqual(campus_today(self.luton).isoformat(), "2027-01-10")
            self.assertEqual(campus_today(abuja).isoformat(), "2027-01-11")

    def test_same_date_in_summer_when_the_uk_clock_moves(self):
        abuja = make_branch("KP Abuja", self.ba2)  # found by its name when no country is filled in
        with self.at(2027, 7, 10, 22, 30):  # 23:30 in the UK (summer time) and 23:30 in Nigeria
            self.assertEqual(campus_today(self.luton).isoformat(), "2027-07-10")
            self.assertEqual(campus_today(abuja).isoformat(), "2027-07-10")

    def test_past_rule_follows_the_campus_clock(self):
        abuja = make_branch("Abuja", self.ba2, country="Nigeria")
        person = Member.objects.create(full_name="Abuja Person", branch=abuja)
        WorkerAssignment.objects.create(user=self.worker, branch=abuja)
        the_10th = datetime(2027, 1, 10).date()
        with self.at(2027, 1, 11, 11, 30):
            # 12:30 in Abuja on the 11th: the 10th is locked for follow-up personnel there...
            self.assertEqual(self.post(self.worker, the_10th, {person: "present"}, branch=abuja).status_code, 403)
            # ...while in Luton it is 11:30, still inside the time to finish the 10th.
            self.assertEqual(self.post(self.worker, the_10th, {self.ada: "present"}).status_code, 302)
        self.assertEqual(Attendance.objects.count(), 1)


class FinishByNoonTests(AttendanceCase):
    """Follow-up personnel may finish yesterday's service until 12 noon; then it locks."""

    def setUp(self):
        super().setUp()
        self.service = datetime(2027, 1, 10).date()

    def test_just_after_midnight_they_can_still_mark_last_nights_service(self):
        with self.at(2027, 1, 11, 0, 30):
            r = self.post(self.worker, self.service, {self.ada: "present"})
            self.assertEqual(r.status_code, 302)
            self.assertContains(self.client.get(r.url), "until 12 noon today")
        self.assertEqual(self.record(self.ada, self.service).status, S.PRESENT)

    def test_at_1159_yes_at_noon_no(self):
        with self.at(2027, 1, 11, 11, 59):
            self.assertEqual(self.post(self.worker, self.service, {self.ada: "present"}).status_code, 302)
        with self.at(2027, 1, 11, 12, 0):
            self.assertEqual(self.post(self.worker, self.service, {self.ben: "present"}).status_code, 403)
            page = self.client.get(self.url, {"branch": self.luton.pk, "date": self.service.isoformat()})
            self.assertContains(page, "to read only")
        self.assertIsNone(self.record(self.ben, self.service))

    def test_two_days_back_is_locked_even_in_the_morning(self):
        with self.at(2027, 1, 12, 9, 0):
            self.assertEqual(self.post(self.worker, self.service, {self.ada: "present"}).status_code, 403)

    def test_noon_follows_the_uk_summer_clock(self):
        service = datetime(2027, 7, 10).date()
        with self.at(2027, 7, 11, 10, 30):  # 11:30 UK summer time
            self.assertEqual(self.post(self.worker, service, {self.ada: "present"}).status_code, 302)
        with self.at(2027, 7, 11, 11, 0):   # 12:00 UK summer time
            self.assertEqual(self.post(self.worker, service, {self.ben: "present"}).status_code, 403)

    def test_campus_admin_is_never_locked_and_plain_workers_never_let_in(self):
        with self.at(2027, 1, 11, 15, 0):
            self.assertEqual(self.post(self.ba1, self.service, {self.ada: "present"}).status_code, 302)
        with self.at(2027, 1, 11, 0, 30):
            self.assertEqual(self.post(self.plain_worker, self.service, {self.ben: "present"}).status_code, 403)
            self.assertEqual(self.post(self.ba2, self.service, {self.ben: "present"}).status_code, 403)
