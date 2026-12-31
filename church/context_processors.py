
from .services import unread_count


def _open_website_requests(user):
    """Unhandled website form messages this user may see (sidebar badge)."""
    from .views import REQUEST_TABS, website_requests

    return sum(website_requests(user, tab).filter(handled=False).count() for tab in REQUEST_TABS)


def dashboard_nav(request):
    """Server-side sidebar for the dashboards, built from the signed-in user's role."""

    user = request.user

    if not user.is_authenticated or not request.path.startswith(
        ("/portal", "/accounts/profile", "/accounts/password/change")
    ):
        return {}

    from .models import PrayerRequest, PraiseReport, WorkerApplication
    from accounts.access import branches_for

    unread = unread_count(user)

    # Shared navigation entry for Notes.
    notes_link = ("church:notes", "Notes", "file", None, "notes")

    if user.is_super_admin:
        role = "super"

        pending_prayers = PrayerRequest.objects.filter(
            status="pending"
        ).count()

        open_requests = _open_website_requests(user)

        pending_praise = PraiseReport.objects.filter(
            status="pending"
        ).count()

        groups = [
            (
                "Overview",
                [
                    (
                        "church:dashboard",
                        "Dashboard",
                        "dashboard",
                        None,
                        "dashboard",
                    ),
                    ("church:analytics", "Site analytics", "dashboard", None, "analytics"),
                    ("church:pastors", "Meet our leaders", "user", None, "pastors"),
                ],
            ),
            (
                "Church management",
                [
                    ("church:branches", "Campuses", "branch", None, "branches"),
                    ("church:members", "Members", "members", None, "members"),
                    ("church:attendance", "Attendance", "clip", None, "attendance"),
                    ("church:workers", "Workers", "worker", None, "workers"),
                    (
                        "church:ministries",
                        "Departments & Ministries",
                        "ministries",
                        None,
                        "ministries",
                    ),
                    (
                        "church:events",
                        "Events & Services",
                        "events",
                        None,
                        "events",
                    ),
                    ("church:gallery_manage", "Gallery", "stories", None, "gallery"),
                    (
                        "church:website_requests",
                        "Website Requests",
                        "clip",
                        open_requests or None,
                        "website-requests",
                    ),
                    ("church:rotas", "Service Rotas", "events", None, "rotas"),
                    (
                        "church:prayer_requests",
                        "Prayer Requests",
                        "prayer",
                        pending_prayers or None,
                        "prayer-requests",
                    ),
                    (
                        "church:giving",
                        "Giving & Offerings",
                        "giving",
                        None,
                        "giving",
                    ),
                ],
            ),
            (
                "App content",
                [
                    (
                        "church:devotionals",
                        "Devotionals",
                        "bible",
                        None,
                        "bible-devotionals",
                    ),
                    (
                        "bible:list",
                        "Bible Management",
                        "file",
                        None,
                        "bible-management",
                    ),
                    (
                        "sermons_admin:list",
                        "Sermons & Media",
                        "sermons",
                        None,
                        "sermons-media",
                    ),
                    (
                        "church:praise_reports",
                        "Praise Reports",
                        "praise",
                        pending_praise or None,
                        "praise-reports",
                    ),
                    (
                        "church:stories",
                        "Stories",
                        "stories",
                        None,
                        "stories",
                    ),
                    (
                        "church:announcements",
                        "Announcements",
                        "announce",
                        None,
                        "announcements",
                    ),
                    notes_link,
                ],
            ),
            (
                "Communication",
                [
                    (
                        "church:newsletter-compose",
                        "Compose newsletter",
                        "mail",
                        None,
                        "newsletter-compose",
                    ),
                    (
                        "church:newsletter-subscribers",
                        "Newsletter subscribers",
                        "mail",
                        None,
                        "newsletter-subscribers",
                    ),
                    (
                        "church:notifications",
                        "Notifications",
                        "notify",
                        None,
                        "notifications",
                    ),
                    (
                        "church:push-notification-admin",
                        "Push Notifications",
                        "notify",
                        None,
                        "push-notifications",
                    ),
                    (
                        "church:settings",
                        "Settings",
                        "settings",
                        None,
                        "settings",
                    ),
                ],
            ),
        ]

        sub, label = "Administration Portal", "Super admin"

    elif user.is_branch_admin:
        role = "branch"

        pending = WorkerApplication.objects.filter(
            status="pending",
            branch__in=branches_for(user),
        ).count()

        groups = [
            (
                "Overview",
                [
                    (
                        "church:branch_dashboard",
                        "Dashboard",
                        "dashboard",
                        None,
                        "branch-dashboard",
                    ),
                ],
            ),
            (
                "My campus",
                [
                    ("church:members", "Members", "members", None, "members"),
                    ("church:attendance", "Attendance", "clip", None, "attendance"),
                    ("church:workers", "Workers", "worker", None, "workers"),
                    (
                        "church:applications",
                        "Worker Applications",
                        "clip",
                        pending or None,
                        "applications",
                    ),
                    (
                        "church:website_requests",
                        "Website Requests",
                        "clip",
                        _open_website_requests(user) or None,
                        "website-requests",
                    ),
                ],
            ),
            (
                "Content",
                [
                    ("church:events", "Events", "events", None, "events"),
                    (
                        "sermons_admin:list",
                        "Sermons & Media",
                        "sermons",
                        None,
                        "sermons-media",
                    ),
                    (
                        "church:announcements",
                        "Announcements",
                        "announce",
                        None,
                        "announcements",
                    ),
                    (
                        "church:notifications",
                        "Notifications",
                        "notify",
                        None,
                        "notifications",
                    ),
                    notes_link,
                ],
            ),
        ]

        sub, label = "Campus Admin Portal", "Campus admin"

    elif user.is_worker:
        role = "worker"
        follow_up_links = [
            ("church:campus_members", "Members", "members", None, "campus-members"),
            ("church:attendance", "Attendance", "clip", None, "attendance"),
        ] if user.is_follow_up else []

        groups = [
            (
                "Serve",
                [
                    (
                        "church:worker_dashboard",
                        "Dashboard",
                        "dashboard",
                        None,
                        "worker-dashboard",
                    ),
                    *follow_up_links,
                    (
                        "church:my_notifications",
                        "Notifications",
                        "notify",
                        unread or None,
                        "my-notifications",
                    ),
                    notes_link,
                    (
                        "accounts:profile",
                        "My Profile",
                        "user",
                        None,
                        "profile",
                    ),
                ],
            ),
        ]

        sub, label = "Worker Portal", "Follow-up" if user.is_follow_up else "Worker"

    else:
        role = "member"

        groups = [
            (
                "Welcome",
                [
                    (
                        "church:member_dashboard",
                        "Home",
                        "home",
                        None,
                        "member-dashboard",
                    ),
                    (
                        "church:my_notifications",
                        "Notifications",
                        "notify",
                        unread or None,
                        "my-notifications",
                    ),
                    notes_link,
                ],
            ),
            (
                "Get involved",
                [
                    (
                        "church:apply",
                        "Apply to Become a Worker",
                        "worker",
                        None,
                        "apply-worker",
                    ),
                    (
                        "accounts:profile",
                        "My Profile",
                        "user",
                        None,
                        "profile",
                    ),
                ],
            ),
        ]

        sub, label = "Member Portal", "Member"

    return {
        "dash_groups": groups,
        "dash_role": role,
        "dash_sub": sub,
        "dash_role_label": label,
        "dash_unread": unread,
    }
