import logging

from django.db import transaction
from django.db.models import F
from django.utils import timezone

logger = logging.getLogger(__name__)


class ConsentPageViewMiddleware:
    """Count consented public HTML page views as daily totals only."""

    EXCLUDED_PREFIXES = (
        "/api/", "/portal/", "/accounts/", "/django-admin/", "/admin/",
        "/static/", "/media/", "/cookie-preferences/",
    )

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)

        if (
            request.method != "GET"
            or request.COOKIES.get("kp_cookie_consent") != "accepted"
            or response.status_code >= 400
            or not response.get("Content-Type", "").lower().startswith("text/html")
            or request.path.startswith(self.EXCLUDED_PREFIXES)
        ):
            return response

        try:
            from .models import SiteVisitDaily

            today = timezone.localdate()
            with transaction.atomic():
                SiteVisitDaily.objects.get_or_create(day=today)
                SiteVisitDaily.objects.filter(day=today).update(page_views=F("page_views") + 1)
        except Exception:
            # Analytics must never make a public page unavailable.
            logger.exception("Unable to record consented site page view")

        return response
