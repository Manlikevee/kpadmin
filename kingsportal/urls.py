from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.sitemaps.views import sitemap
from django.urls import include, path, re_path

from core.sitemaps import sitemaps
from core.views import google_site_verification, robots_txt

urlpatterns = [
    path("robots.txt", robots_txt, name="robots_txt"),
    re_path(r"^(?P<filename>google[0-9a-f]{16}\.html)$", google_site_verification, name="google_site_verification"),
    path("sitemap.xml", sitemap, {"sitemaps": sitemaps}, name="sitemap"),
    path("django-admin/", admin.site.urls),
    path("api/v1/", include("api.urls")),
    path("accounts/", include("accounts.urls")),
    path("portal/", include("church.urls")),
    path("portal/bible/", include("bible.urls")),
    path("portal/sermons/", include(("sermons.urls_admin", "sermons_admin"))),
    path("sermons/", include("sermons.urls")),
    path("", include("core.urls")),
]
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

