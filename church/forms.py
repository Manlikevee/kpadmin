import re
from django import forms
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import UploadedFile
from django.db.models import Q
from django.utils import timezone
from django.utils.html import format_html

from accounts.access import branches_for
from push_notifications.models import DevicePushToken

from . import services
from .gallery import SUPPORTED_IMAGE_HINT
from .models import (Announcement, Branch, Devotional, Event, GivingRecord, Member, Ministry,
                     Notification, PraiseReport, Story, WorkerApplication, WorkerAssignment, Note, Rota, RotaPosition, Pastor,
                     GalleryImage, NewsletterSubscriber)

User = get_user_model()

DT_FORMAT = "%Y-%m-%dT%H:%M"
DT_ATTRS = {"type": "datetime-local"}


def dt_field(required=False, label=None):
    return forms.DateTimeField(
        required=required, label=label,
        widget=forms.DateTimeInput(attrs=DT_ATTRS, format=DT_FORMAT),
        input_formats=[DT_FORMAT, "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M"],
    )


def date_field(required=True, label=None):
    return forms.DateField(required=required, label=label,
                           widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))


class ScopedForm(forms.ModelForm):
    """Limits the ``branch`` choices to what the signed-in user may manage.

    Because the queryset is restricted, a tampered POST naming another branch
    fails normal ModelChoiceField validation.
    """

    side_fields = ()  # rendered in the sidebar card of the form template

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        if "branch" in self.fields and user is not None:
            field = self.fields["branch"]
            field.queryset = branches_for(user)
            if user.is_super_admin:
                field.empty_label = "All campuses"
                field.required = False
            else:
                field.empty_label = None
                field.required = True

    @property
    def main_fields(self):
        return [self[n] for n in self.fields if n not in self.side_fields]

    @property
    def side_bound_fields(self):
        return [self[n] for n in self.side_fields if n in self.fields]


class BranchForm(ScopedForm):
    side_fields = ("is_active",)

    admins = forms.ModelMultipleChoiceField(
        queryset=User.objects.none(), required=False, label="Campus administrator(s)",
        widget=forms.SelectMultiple(attrs={"size": 4}),
        help_text="Hold Ctrl/Cmd to select more than one.")

    class Meta:
        model = Branch
        fields = ("name", "address", "city", "country", "phone", "email", "description",
                  "service_times", "admins", "is_active")
        widgets = {"description": forms.Textarea(attrs={"rows": 3}), "service_times": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["admins"].queryset = User.objects.filter(is_active=True).order_by("first_name", "email")
        self.fields["admins"].label_from_instance = lambda u: f"{u.display_name} ({u.email})"

    def save(self, commit=True):
        previous = set(self.instance.admins.values_list("pk", flat=True)) if self.instance.pk else set()
        branch = super().save(commit=commit)
        if commit:
            services.sync_branch_admin_roles(branch, previous)
        return branch


class GalleryUploadForm(forms.Form):
    category = forms.ChoiceField(choices=GalleryImage.Category.choices)
    branch = forms.ModelChoiceField(
        queryset=Branch.objects.all(), required=False, empty_label="All locations"
    )


class MemberForm(ScopedForm):
    side_fields = ("status",)

    class Meta:
        model = Member
        fields = ("full_name", "email", "phone", "branch", "joined_on", "date_of_birth", "address", "cell_group",
                  "notes", "status")
        widgets = {"notes": forms.Textarea(attrs={"rows": 3})}

    joined_on = date_field(label="Joined on")
    date_of_birth = date_field(required=False, label="Birth date")

    def clean_date_of_birth(self):
        born = self.cleaned_data.get("date_of_birth")
        if born and born > timezone.localdate():
            raise forms.ValidationError("The birth date cannot be in the future.")
        return born


class MinistryForm(ScopedForm):
    side_fields = ("is_active",)

    class Meta:
        model = Ministry
        fields = ("name", "description", "branch", "leader", "is_active")
        widgets = {"description": forms.Textarea(attrs={"rows": 4})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["leader"].queryset = User.objects.filter(is_active=True).order_by("first_name", "email")
        self.fields["leader"].label_from_instance = lambda u: u.display_name


class PastorForm(forms.ModelForm):
    class Meta:
        model = Pastor
        fields = ("name", "title", "bio", "photo", "display_order", "is_active")
        widgets = {"bio": forms.Textarea(attrs={"rows": 4})}
        help_texts = {
            "photo": "Upload a pastor portrait (JPG, PNG or WebP).",
            "display_order": "Lower numbers appear first on the About page.",
        }


class EventForm(ScopedForm):
    side_fields = ("status", "kind", "repeat", "online_only", "online_url")
    start_at = dt_field(required=True, label="Starts")
    end_at = dt_field(label="Ends (optional)")

    flyer = forms.FileField(
        required=False, label="Flyer (optional)",
        widget=forms.FileInput(attrs={"accept": "image/*,.heic,.heif"}),
        help_text=f"Shown on the event page and when the link is shared. {SUPPORTED_IMAGE_HINT}, up to 20 MB.",
    )
    remove_flyer = forms.BooleanField(required=False, label="Remove the current flyer")

    class Meta:
        model = Event
        fields = ("title", "start_at", "end_at", "location", "branch", "description", "flyer", "remove_flyer", "capacity",
                  "status", "kind", "repeat", "online_only", "online_url", 'extra_note')
        widgets = {"description": forms.Textarea(attrs={"rows": 4})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        current = self.instance.flyer if self.instance and self.instance.pk else None
        if current:
            self.fields["flyer"].label = "Replace the flyer (optional)"
            self.fields["flyer"].help_text = format_html(
                'This event has a flyer: <a href="{}" target="_blank" rel="noopener">view it</a>. '
                "Choose a file only to replace it. {}, up to 20 MB.", current.url, SUPPORTED_IMAGE_HINT)
        else:
            del self.fields["remove_flyer"]

    def full_clean(self):
        super().full_clean()
        # Browsers empty a file box when a form comes back with errors. Say so, and untick "remove",
        # so a second Save cannot delete the flyer while the admin believes they replaced it.
        if self.is_bound and self.errors and self.files.get("flyer"):
            if "flyer" not in self.errors:
                self.add_error("flyer", "Please choose the flyer again after fixing the error above.")
            if "remove_flyer" in self.data:
                self.data = self.data.copy()
                del self.data["remove_flyer"]

    def clean_flyer(self):
        flyer = self.cleaned_data.get("flyer")
        self.new_flyer_chosen = isinstance(flyer, UploadedFile)
        if self.new_flyer_chosen:
            from .flyers import prepare_event_flyer

            return prepare_event_flyer(flyer)
        return flyer

    def save(self, commit=True):
        # A newly chosen file wins; the tick only removes the flyer when no new file was chosen.
        if self.cleaned_data.get("remove_flyer") and not getattr(self, "new_flyer_chosen", False):
            self.instance.flyer = ""
        return super().save(commit=commit)

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("online_only") and not cleaned.get("online_url"):
            self.add_error("online_url", "Add the link people should use to join this online event.")
        return cleaned


class RotaForm(forms.ModelForm):
    service_at = dt_field(required=True, label="Service date and time")
    service_until = dt_field(required=False, label="Rota ends (six hours later)")

    class Meta:
        model = Rota
        fields = ("event", "service_at", "service_until", "branch", "notes")
        widgets = {"notes": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        events = Event.objects.filter(kind=Event.Kind.SERVICE, status=Event.Status.CONFIRMED).filter(
            Q(start_at__gte=timezone.now()) | ~Q(repeat=Event.Repeat.NONE)
        ).select_related("branch").order_by("start_at")
        self.fields["event"].queryset = events
        def event_label(event):
            anchor = timezone.localtime(event.start_at)
            schedule = (f"{event.get_repeat_display()} · {anchor:%a %H:%M}" if event.repeat != Event.Repeat.NONE
                        else anchor.strftime("%d %b %Y %H:%M"))
            return f"{schedule} · {event.title} · {event.branch or 'All campuses'}"
        self.fields["event"].label_from_instance = event_label
        self.fields["event"].help_text = "Recurring daily, weekly and monthly service events remain selectable even when their first date has passed."
        self.fields["service_at"].label = "Rota period starts"
        self.fields["service_at"].help_text = "Choose the weekend or future period this rota will cover. Create a separate rota for each changing weekly schedule."
        self.fields["service_until"].widget.attrs["readonly"] = True
        self.fields["service_until"].help_text = "Automatically set to six hours after the rota start."
        self.fields["branch"].queryset = Branch.objects.filter(is_active=True)
        self.event_occurrences = [
            {"id": event.pk, "start_at": timezone.localtime(event.start_at).strftime(DT_FORMAT),
             "repeat": event.repeat}
            for event in events
        ]


class RotaPositionForm(forms.ModelForm):
    class Meta:
        model = RotaPosition
        fields = ("category", "name", "workers", "sort_order")
        widgets = {"workers": forms.SelectMultiple(attrs={"size": 5})}

    def __init__(self, *args, branch=None, **kwargs):
        super().__init__(*args, **kwargs)
        qs = WorkerAssignment.objects.filter(is_active=True, branch=branch).select_related("user", "branch").order_by("user__first_name", "user__last_name") if branch else WorkerAssignment.objects.none()
        self.fields["workers"].queryset = qs
        self.fields["workers"].label_from_instance = lambda a: f"{a.user.display_name} ({a.title or a.ministry or a.branch})"
        self.fields["category"].label = "Category or team"
        self.fields["category"].help_text = "Name the group, for example Choir, Media, Kids Zone or Hospitality. Add another function row for each category/task you need."
        self.fields["name"].label = "Task or position"
        self.fields["name"].help_text = "Describe the specific duty, such as Instrumentalists, Projection, Prayer or Greeters."
        self.fields["workers"].label = "Workers for this task"
        self.fields["workers"].help_text = "Choose one or more active workers from this campus. The selected names appear below."
        self.fields["sort_order"].label = "Display order"
        self.fields["sort_order"].help_text = "Optional ordering number; lower numbers appear first."


class AnnouncementForm(ScopedForm):
    side_fields = ("is_published", "is_pinned", "publish_at")
    publish_at = dt_field(label="Publish at (optional)")

    class Meta:
        model = Announcement
        fields = ("title", "body", "branch", "is_published", "is_pinned", "publish_at")
        widgets = {"body": forms.Textarea(attrs={"rows": 6})}


class DevotionalForm(forms.ModelForm):
    side_fields = ("date", "is_published")
    date = date_field(label="Date")

    class Meta:
        model = Devotional
        fields = ("title", "scripture_ref", "scripture_text", "body", "date", "is_published")
        widgets = {"scripture_text": forms.Textarea(attrs={"rows": 2}), "body": forms.Textarea(attrs={"rows": 8})}

    @property
    def main_fields(self):
        return [self[n] for n in self.fields if n not in self.side_fields]

    @property
    def side_bound_fields(self):
        return [self[n] for n in self.side_fields]


class PraiseForm(ScopedForm):
    side_fields = ("status",)

    class Meta:
        model = PraiseReport
        fields = ("name", "category", "story", "branch", "status")
        widgets = {"story": forms.Textarea(attrs={"rows": 6})}


class StoryForm(ScopedForm):
    side_fields = ("is_video", "is_published")

    class Meta:
        model = Story
        fields = ("title", "caption", "media", "branch", "is_video", "is_published")


class GivingForm(ScopedForm):
    side_fields = ("fund", "currency")
    given_on = date_field(label="Date given")

    class Meta:
        model = GivingRecord
        fields = ("donor_name", "amount", "given_on", "branch", "method", "reference", "fund", "currency")


class WorkerAssignmentForm(forms.ModelForm):
    """Super admins / branch admins add a worker directly (no application)."""

    user = forms.ModelChoiceField(queryset=User.objects.none(), label="Person")

    class Meta:
        model = WorkerAssignment
        fields = ("user", "branch", "ministry", "title", "is_active")

    def __init__(self, *args, acting_user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.acting_user = acting_user
        self.fields["user"].queryset = User.objects.filter(is_active=True).order_by("first_name", "email")
        self.fields["user"].label_from_instance = lambda u: f"{u.display_name} ({u.email})"
        self.fields["branch"].queryset = branches_for(acting_user)
        self.fields["ministry"].queryset = Ministry.objects.filter(is_active=True)
        self.fields["ministry"].required = False
        self.fields["title"].label = "Responsibility"

    follow_up = forms.BooleanField(
        required=False, label="Follow-up team (can see this campus's members and mark attendance)")

    def clean(self):
        data = super().clean()
        branch, ministry = data.get("branch"), data.get("ministry")
        if branch and ministry and ministry.branch_id not in (None, branch.pk):
            self.add_error("ministry", "That ministry belongs to a different campus.")
        person = data.get("user")
        if data.get("follow_up") and person and self.acting_user and not self.acting_user.is_super_admin:
            elsewhere = (WorkerAssignment.objects.filter(user=person, is_active=True)
                         .exclude(branch__in=branches_for(self.acting_user)).exists())
            if elsewhere:
                self.add_error("follow_up", "This person also serves at another campus, so only the "
                                            "main admin can put them on the follow-up team.")
        return data

    def save(self, commit=True):
        # update_or_create semantics: never duplicate an existing assignment
        d = self.cleaned_data
        assignment, _ = WorkerAssignment.objects.update_or_create(
            user=d["user"], branch=d["branch"], ministry=d.get("ministry"),
            defaults={"title": d.get("title", ""), "is_active": d.get("is_active", True)})
        person = d["user"]
        if d.get("follow_up") and person.role in (User.Role.MEMBER, User.Role.WORKER):
            person.role = User.Role.FOLLOW_UP
            person.save(update_fields=["role"])
        elif person.role == User.Role.MEMBER:
            person.role = User.Role.WORKER
            person.save(update_fields=["role"])
        return assignment


class WorkerApplicationForm(forms.ModelForm):
    class Meta:
        model = WorkerApplication
        fields = ("branch", "ministry", "experience", "availability")
        widgets = {"experience": forms.Textarea(attrs={"rows": 4})}
        labels = {"branch": "Preferred campus", "ministry": "Ministry or department",
                  "experience": "Skills, experience and why you'd like to serve"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["branch"].queryset = Branch.objects.filter(is_active=True)
        self.fields["ministry"].queryset = Ministry.objects.filter(is_active=True)
        self.fields["ministry"].required = False
        self.fields["ministry"].empty_label = "No preference"
        self.fields["experience"].min_length = 20


class ApplicationReviewForm(forms.Form):
    note = forms.CharField(required=False, max_length=500, widget=forms.Textarea(attrs={"rows": 2}))


class NotificationForm(forms.ModelForm):
    send_at = dt_field(label="Send at")

    class Meta:
        model = Notification
        fields = ("title", "message", "audience", "branch", "send_at")

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields["branch"].queryset = branches_for(user)
        self.fields["branch"].required = False
        self.fields["send_at"].required = False
        choices = [(v, "A campus" if v == "branch" else l) for v, l in Notification.Audience.choices if v != "user"]
        if not user.is_super_admin:
            choices = [(v, l) for v, l in choices if v != "all"]
        self.fields["audience"].choices = choices

    def clean(self):
        data = super().clean()
        audience, branch = data.get("audience"), data.get("branch")
        if audience == "branch" and not branch:
            self.add_error("branch", "Choose which campus should receive this.")
        if not self.user.is_super_admin and not branch:
            self.add_error("branch", "Choose one of your campuses.")
        if not data.get("send_at"):
            data["send_at"] = timezone.now()
        return data


class NoteForm(forms.ModelForm):
    class Meta:
        model = Note
        fields = ["title", "body", "category", "scripture", "is_pinned"]
        widgets = {
            "title": forms.TextInput(attrs={
                "placeholder": "Give your note a title",
            }),
            "body": forms.Textarea(attrs={
                "rows": 10,
                "placeholder": "Write your notes here...",
            }),
            "scripture": forms.TextInput(attrs={
                "placeholder": "e.g. Hebrews 11:1",
            }),
            "category": forms.Select(),
            "is_pinned": forms.CheckboxInput(),
        }


class PushNotificationForm(forms.Form):
    TARGET_CHOICES = (
        ("all", "All registered users"),
        ("selected", "Selected users"),
    )

    title = forms.CharField(
        max_length=100,
        strip=True,
        widget=forms.TextInput(
            attrs={
                "placeholder": "Sunday service reminder",
                "autocomplete": "off",
            }
        ),
    )

    message = forms.CharField(
        max_length=500,
        strip=True,
        widget=forms.Textarea(
            attrs={
                "rows": 4,
                "placeholder": "Write your notification message...",
            }
        ),
    )

    target = forms.ChoiceField(
        choices=TARGET_CHOICES,
        initial="selected",
        widget=forms.RadioSelect,
    )

    users = forms.ModelMultipleChoiceField(
        queryset=User.objects.none(),
        required=False,
        widget=forms.SelectMultiple(
            attrs={"size": "8"}
        ),
        help_text="Select one or more users. Hold Ctrl or Command to select multiple users.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        registered_user_ids = (
            DevicePushToken.objects
            .order_by()
            .values_list("user_id", flat=True)
            .distinct()
        )

        self.fields["users"].queryset = (
            User.objects
            .filter(pk__in=registered_user_ids)
            .order_by("username", "email")
        )

    def clean(self):
        cleaned_data = super().clean()

        target = cleaned_data.get("target")
        users = cleaned_data.get("users")

        if target == "selected" and not users:
            self.add_error(
                "users",
                "Select at least one registered user, or choose all registered users.",
            )

        return cleaned_data


class NewsletterSubscriberForm(forms.ModelForm):
    class Meta:
        model = NewsletterSubscriber
        fields = ("email",)
        widgets = {
            "email": forms.EmailInput(attrs={"autocomplete": "email", "placeholder": "name@example.com"}),
        }

    def clean_email(self):
        return self.cleaned_data["email"].strip().lower()


class NewsletterComposeForm(forms.Form):
    subject = forms.CharField(max_length=150, widget=forms.TextInput(attrs={"placeholder": "A note from KP Global"}))
    preheader = forms.CharField(max_length=180, required=False, widget=forms.TextInput(attrs={"placeholder": "A short preview shown in inboxes"}))
    heading = forms.CharField(max_length=120, widget=forms.TextInput(attrs={"placeholder": "Hello from KP Global"}))
    body_html = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 12, "spellcheck": "true", "placeholder": "Write your newsletter content using HTML…"}),
        help_text="HTML is supported. The content is inserted into the KP Global newsletter design.",
    )
    button_text = forms.CharField(max_length=40, required=False, widget=forms.TextInput(attrs={"placeholder": "Read more"}))
    button_url = forms.URLField(required=False, widget=forms.URLInput(attrs={"placeholder": "https://kpglobal.org/"}))

    def clean(self):
        cleaned = super().clean()
        if bool(cleaned.get("button_text")) != bool(cleaned.get("button_url")):
            self.add_error("button_url", "Enter a link when you add button text, or leave both fields blank.")
        return cleaned


def _use_campus_wording(namespace):
    """The church says "campus", not "branch": relabel form fields whose wording comes from the model."""
    words = {"Branches": "Campuses", "branches": "campuses", "Branch": "Campus", "branch": "campus"}
    swap = lambda text: re.sub(r"\b(Branches|branches|Branch|branch)\b", lambda m: words[m.group(1)], str(text)) if text else text
    for form in list(namespace.values()):
        if isinstance(form, type) and issubclass(form, forms.BaseForm):
            for name, field in getattr(form, "base_fields", {}).items():
                field.label, field.help_text = swap(field.label), swap(field.help_text)
                if name == "branch" and not field.label:
                    field.label = "Campus"


_use_campus_wording(globals())
