from django.db import models


class SiteVisitDaily(models.Model):
    """Consent-based aggregate public page views, with no visitor identifiers."""

    day = models.DateField(unique=True)
    page_views = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("-day",)
        verbose_name = "daily site page view"
        verbose_name_plural = "daily site page views"

    def __str__(self):
        return f"{self.day}: {self.page_views} page views"


class SiteSettings(models.Model):
    """Single-row global settings (Super Admin only)."""

    church_name = models.CharField(max_length=120, default="KP Global")
    tagline = models.CharField(max_length=200, blank=True, default="Come as you are.")
    contact_email = models.EmailField(blank=True)
    contact_phone = models.CharField(max_length=32, blank=True)
    address = models.CharField(max_length=255, blank=True)
    give_instructions = models.TextField(blank=True, help_text="Bank details or giving instructions shown on the Give page.")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "site settings"

    def save(self, *args, **kwargs):
        self.pk = 1  # enforce a single row
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        return "Site settings"


class FontSettings(models.Model):
    """Single-row typography settings for the public website."""

    class Font(models.TextChoices):
        BRICOLAGE = "Bricolage Grotesque", "Bricolage Grotesque"
        INSTRUMENT = "Instrument Sans", "Instrument Sans"
        EB_GARAMOND = "EB Garamond", "EB Garamond"

    font_family = models.CharField(max_length=100, choices=Font.choices, default=Font.INSTRUMENT)
    google_font_url = models.URLField(
        max_length=500, blank=True,
        default="https://fonts.googleapis.com/css2?family=Instrument+Sans:wght@400;500;600;700&display=swap",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "website font settings"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class WebsiteSection(models.Model):
    """Editable copy and visibility for a homepage or about page section."""

    class Page(models.TextChoices):
        HOME = "home", "Home"
        ABOUT = "about", "About"

    page = models.CharField(max_length=12, choices=Page.choices)
    key = models.SlugField(max_length=60)
    label = models.CharField(max_length=120)
    is_visible = models.BooleanField(default=True)
    content = models.JSONField(default=dict, blank=True, help_text="Text fields keyed by name. Values are plain text.")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("page", "id")
        constraints = [models.UniqueConstraint(fields=("page", "key"), name="unique_website_section_page_key")]

    def __str__(self):
        return f"{self.get_page_display()} · {self.label}"
