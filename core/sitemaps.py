"""Sitemap for the public website, served at /sitemap.xml."""
from django.conf import settings
from django.contrib.sitemaps import Sitemap
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from church.models import Event, Ministry


class _Base(Sitemap):
    @property
    def protocol(self):
        # The live site is always served over https; keep http for local runs.
        return "http" if settings.DEBUG else "https"


class PageSitemap(_Base):
    """The fixed public pages. Sign-in, the portal and form endpoints are left out."""

    changefreq = "weekly"
    pages = [
        ("core:home", 1.0),
        ("core:new_here", 0.9),
        ("core:locations", 0.9),
        ("core:events", 0.8),
        ("sermons:list", 0.8),
        ("core:about", 0.7),
        ("core:ministries", 0.7),
        ("core:devotionals", 0.7),
        ("core:give", 0.6),
        ("core:gallery", 0.6),
        ("core:contact", 0.6),
        ("core:shuttle", 0.5),
        ("core:evangelism", 0.5),
        ("core:praise", 0.5),
    ]

    def items(self):
        return self.pages

    def location(self, item):
        return reverse(item[0])

    def priority(self, item):
        return item[1]


class MinistrySitemap(_Base):
    changefreq = "monthly"
    priority = 0.5

    def items(self):
        return Ministry.objects.filter(is_active=True).order_by("pk")

    def location(self, obj):
        return reverse("core:ministry_detail", args=[obj.pk])

    def lastmod(self, obj):
        return obj.updated_at


class EventSitemap(_Base):
    """Confirmed events that are still to come, plus repeating ones."""

    changefreq = "weekly"
    priority = 0.6

    def items(self):
        return (
            Event.objects.filter(status=Event.Status.CONFIRMED)
            .filter(Q(start_at__gte=timezone.now()) | ~Q(repeat=Event.Repeat.NONE))
            .order_by("pk")
        )

    def location(self, obj):
        return reverse("core:event", args=[obj.pk])

    def lastmod(self, obj):
        return obj.updated_at


sitemaps = {"pages": PageSitemap, "ministries": MinistrySitemap, "events": EventSitemap}
