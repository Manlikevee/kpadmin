from django.urls import path

from . import views as v
from .attendance import AttendanceView
from .followup import CampusMemberDetail, CampusMembers, FollowUpToggle

app_name = "church"

urlpatterns = [
    path("", v.home, name="home"),
    # dashboards (one per role)
    path("dashboard/", v.SuperDashboard.as_view(), name="dashboard"),
    path("analytics/", v.SiteAnalyticsView.as_view(), name="analytics"),
    path("branch-dashboard/", v.BranchDashboardView.as_view(), name="branch_dashboard"),
    path("branches/<int:pk>/dashboard/", v.BranchDashboardView.as_view(), name="branch_detail"),
    path("worker/", v.WorkerDashboard.as_view(), name="worker_dashboard"),
    path("member/", v.MemberDashboard.as_view(), name="member_dashboard"),
    path("my-notifications/", v.MyNotifications.as_view(), name="my_notifications"),
    # branches
    path("branches/", v.BranchList.as_view(), name="branches"),
    path("branches/new/", v.BranchSave.as_view(), name="branch_create"),
    path("branches/<int:pk>/edit/", v.BranchSave.as_view(), name="branch_edit"),
    # members
    path("members/", v.MemberList.as_view(), name="members"),
    path("members/new/", v.MemberForm.as_view(), name="member_create"),
    path("members/<int:pk>/", v.MemberDetail.as_view(), name="member_detail"),
    path("members/<int:pk>/edit/", v.MemberForm.as_view(), name="member_edit"),
    path("members/<int:pk>/delete/", v.MemberDelete.as_view(), name="member_delete"),
    # attendance
    path("attendance/", AttendanceView.as_view(), name="attendance"),
    # follow-up personnel
    path("campus-members/", CampusMembers.as_view(), name="campus_members"),
    path("campus-members/<int:pk>/", CampusMemberDetail.as_view(), name="campus_member"),
    path("workers/<int:pk>/follow-up/", FollowUpToggle.as_view(), name="worker_follow_up"),
    # workers + applications
    path("workers/", v.WorkersView.as_view(), name="workers"),
    path("workers/applications/", v.WorkersView.as_view(tab="apps"), name="applications"),
    path("workers/add/", v.WorkerAdd.as_view(), name="worker_add"),
    path("workers/<int:pk>/toggle/", v.WorkerToggle.as_view(), name="worker_toggle"),
    path("applications/<int:pk>/approve/", v.ApplicationDecision.as_view(action="approve"), name="application_approve"),
    path("applications/<int:pk>/reject/", v.ApplicationDecision.as_view(action="reject"), name="application_reject"),
    path("apply/", v.apply_worker, name="apply"),
    # ministries
    path("ministries/", v.MinistryList.as_view(), name="ministries"),
    path("ministries/new/", v.MinistryForm.as_view(), name="ministry_create"),
    path("ministries/<int:pk>/", v.MinistryDetail.as_view(), name="ministry_detail"),
    path("ministries/<int:pk>/edit/", v.MinistryForm.as_view(), name="ministry_edit"),
    path("ministries/<int:pk>/delete/", v.MinistryDelete.as_view(), name="ministry_delete"),
    # events
    path("events/", v.EventList.as_view(), name="events"),
    path("events/new/", v.EventForm.as_view(), name="event_create"),
    path("events/<int:pk>/", v.EventDetail.as_view(), name="event_detail"),
    path("events/<int:pk>/edit/", v.EventForm.as_view(), name="event_edit"),
    path("events/<int:pk>/delete/", v.EventDelete.as_view(), name="event_delete"),
    path("events/<int:pk>/cancel/", v.event_cancel, name="event_cancel"),
    # rotas
    path("rotas/", v.RotaListView.as_view(), name="rotas"),
    path("rotas/new/", v.RotaFormView.as_view(), name="rota_create"),
    path("rotas/<int:pk>/edit/", v.RotaFormView.as_view(), name="rota_edit"),
    path("rotas/<int:pk>/delete/", v.RotaDeleteView.as_view(), name="rota_delete"),
    # pastors / Meet our leaders
    path("pastors/", v.PastorAdminList.as_view(), name="pastors"),
    path("pastors/new/", v.PastorAdminForm.as_view(), name="pastor_create"),
    path("pastors/<int:pk>/edit/", v.PastorAdminForm.as_view(), name="pastor_edit"),
    path("pastors/<int:pk>/delete/", v.PastorAdminDelete.as_view(), name="pastor_delete"),
    # announcements
    path("announcements/", v.AnnouncementList.as_view(), name="announcements"),
    path("announcements/new/", v.AnnouncementForm.as_view(), name="announcement_create"),
    path("announcements/<int:pk>/", v.AnnouncementDetail.as_view(), name="announcement_detail"),
    path("announcements/<int:pk>/edit/", v.AnnouncementForm.as_view(), name="announcement_edit"),
    path("announcements/<int:pk>/delete/", v.AnnouncementDelete.as_view(), name="announcement_delete"),
    # devotionals
    path("devotionals/", v.DevotionalList.as_view(), name="devotionals"),
    path("devotionals/new/", v.DevotionalForm.as_view(), name="devotional_create"),
    path("devotionals/<int:pk>/", v.DevotionalDetail.as_view(), name="devotional_detail"),
    path("devotionals/<int:pk>/edit/", v.DevotionalForm.as_view(), name="devotional_edit"),
    path("devotionals/<int:pk>/delete/", v.DevotionalDelete.as_view(), name="devotional_delete"),
    # prayer + praise
    path("prayer-requests/", v.PrayerBoard.as_view(), name="prayer_requests"),
    path("prayer-requests/<int:pk>/", v.PrayerDetail.as_view(), name="prayer_detail"),
    path("prayer-requests/<int:pk>/update/", v.PrayerUpdate.as_view(), name="prayer_update"),
    path("praise-reports/", v.PraiseList.as_view(), name="praise_reports"),
    path("praise-reports/new/", v.PraiseForm.as_view(), name="praise_create"),
    path("praise-reports/<int:pk>/", v.PraiseDetail.as_view(), name="praise_detail"),
    path("praise-reports/<int:pk>/edit/", v.PraiseForm.as_view(), name="praise_edit"),
    path("praise-reports/<int:pk>/delete/", v.PraiseDelete.as_view(), name="praise_delete"),
    path("praise-reports/<int:pk>/approve/", v.PraiseDecision.as_view(status="published"), name="praise_approve"),
    path("praise-reports/<int:pk>/decline/", v.PraiseDecision.as_view(status="declined"), name="praise_decline"),
    # giving, stories, notifications, settings
    path("giving/", v.GivingList.as_view(), name="giving"),
    path("giving/new/", v.GivingForm.as_view(), name="giving_create"),
    path("giving/<int:pk>/edit/", v.GivingForm.as_view(), name="giving_edit"),
    path("giving/<int:pk>/delete/", v.GivingDelete.as_view(), name="giving_delete"),
    path("stories/", v.StoryList.as_view(), name="stories"),
    path("stories/new/", v.StoryForm.as_view(), name="story_create"),
    path("stories/<int:pk>/edit/", v.StoryForm.as_view(), name="story_edit"),
    path("stories/<int:pk>/delete/", v.StoryDelete.as_view(), name="story_delete"),
    path("notifications/", v.NotificationsAdmin.as_view(), name="notifications"),
    path("notifications/<int:pk>/edit/", v.NotificationsAdmin.as_view(), name="notification_edit"),
    path("notifications/<int:pk>/delete/", v.NotificationDelete.as_view(), name="notification_delete"),
    path("settings/", v.SettingsView.as_view(), name="settings"),
    path("settings/website-content/", v.WebsiteContentView.as_view(), name="website_content"),
    path("gallery/", v.GalleryManagementView.as_view(), name="gallery_manage"),
    path("gallery/bulk-delete/", v.GalleryImageBulkDeleteView.as_view(), name="gallery_bulk_delete"),
    path("gallery/<int:pk>/delete/", v.GalleryImageDeleteView.as_view(), name="gallery_delete"),
    path("notes/", v.NoteListView.as_view(), name="notes"),
    path("notes/new/", v.NoteCreateView.as_view(), name="note-create"),
    path(
        "notes/<int:pk>/edit/",
        v.NoteUpdateView.as_view(),
        name="note-update",
    ),
    path(
        "notes/<int:pk>/delete/",
        v.NoteDeleteView.as_view(),
        name="note-delete",
    ),
    path(
        "push-notifications/",
        v.push_notification_admin,
        name="push-notification-admin",
    ),
    path("requests/", v.WebsiteRequestsView.as_view(), name="website_requests"),
    path("requests/<int:pk>/handled/", v.WebsiteRequestHandled.as_view(), name="website_request_handled"),
    path("newsletter-subscribers/", v.NewsletterSubscribersView.as_view(), name="newsletter-subscribers"),
    path("newsletter/compose/", v.NewsletterComposeView.as_view(), name="newsletter-compose"),
    path("newsletter/preview/", v.NewsletterPreviewView.as_view(), name="newsletter-preview"),
    path("newsletter-subscribers/<int:pk>/edit/", v.NewsletterSubscriberEditView.as_view(), name="newsletter-subscriber-edit"),
    path("newsletter-subscribers/<int:pk>/delete/", v.NewsletterSubscriberDeleteView.as_view(), name="newsletter-subscriber-delete"),
]
