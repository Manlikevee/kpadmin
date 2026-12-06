import re
from django import forms

from church.models import ContactMessage, PrayerRequest, PraiseReport

from .models import FontSettings, SiteSettings
from .shuttle_pickups import OTHER as SHUTTLE_OTHER, pickup_groups, pickup_values


class SiteSettingsForm(forms.ModelForm):
    class Meta:
        model = SiteSettings
        fields = ("church_name", "tagline", "contact_email", "contact_phone", "address", "give_instructions")
        widgets = {"give_instructions": forms.Textarea(attrs={"rows": 4})}


class FontSettingsForm(forms.ModelForm):
    class Meta:
        model = FontSettings
        fields = ("font_family",)
        help_texts = {
            "font_family": "Example: EB Garamond",
        }

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.google_font_url = {
            "Bricolage Grotesque": "https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:opsz,wght@12..96,500;600;700;800&display=swap",
            "Instrument Sans": "https://fonts.googleapis.com/css2?family=Instrument+Sans:wght@400;500;600;700&display=swap",
            "EB Garamond": "https://fonts.googleapis.com/css2?family=EB+Garamond:wght@400;500;600;700&display=swap",
        }[obj.font_family]
        if commit:
            obj.save()
        return obj


class ContactForm(forms.ModelForm):
    class Meta:
        model = ContactMessage
        fields = ("name", "email", "phone", "subject", "message")

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fields["message"].required = True


class VisitForm(forms.ModelForm):
    class Meta:
        model = ContactMessage
        fields = ("name", "email", "phone", "branch", "message")
        labels = {"message": "Anything we should know? (optional)"}


class ShuttleRequestForm(forms.ModelForm):
    pickup = forms.CharField(label="Pickup point", required=False, max_length=120, widget=forms.Select())
    passengers = forms.TypedChoiceField(
        label="Number of passengers",
        choices=[(n, str(n)) for n in range(1, 11)],
        coerce=int,
        initial=1,
    )
    pickup_other = forms.CharField(
        label="Where would you need picking up?",
        required=False,
        max_length=120,
        widget=forms.TextInput(attrs={"placeholder": "Area, street or postcode", "autocomplete": "off"}),
    )

    class Meta:
        model = ContactMessage
        fields = ("name", "email", "phone", "branch")
        labels = {"name": "Full name", "email": "Email address", "phone": "Phone number", "branch": "Your campus"}
        widgets = {
            "name": forms.TextInput(attrs={"autocomplete": "name", "placeholder": "Your name"}),
            "email": forms.EmailInput(attrs={"autocomplete": "email", "placeholder": "you@example.com"}),
            "phone": forms.TelInput(attrs={"autocomplete": "tel", "placeholder": "+44 …"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["branch"].queryset = self.fields["branch"].queryset.filter(is_active=True)
        self.fields["branch"].required = True
        self.fields["branch"].empty_label = "Select your campus"
        self.fields["phone"].required = True

    def pickup_data(self):
        """Pickup points per campus id, for the page script and the no-JavaScript list."""
        return {str(branch.pk): pickup_groups(branch) for branch in self.fields["branch"].queryset}

    def clean(self):
        cleaned = super().clean()
        branch = cleaned.get("branch")
        if branch is None:
            return cleaned
        pickup = (cleaned.get("pickup") or "").strip()
        other = (cleaned.get("pickup_other") or "").strip()
        allowed = pickup_values(branch)
        if pickup in allowed:
            cleaned["pickup_summary"] = pickup
        elif not allowed or pickup == SHUTTLE_OTHER:
            if not other:
                self.add_error("pickup_other", "Tell us where you would need picking up.")
            cleaned["pickup_summary"] = f"Other: {other}"
        else:
            self.add_error("pickup", "Choose a pickup point for this campus, or choose Other.")
        return cleaned

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.message = (
            f"Pickup point: {self.cleaned_data.get('pickup_summary', '')}\n"
            f"Passengers: {self.cleaned_data.get('passengers', 1)}"
        )
        if commit:
            obj.save()
        return obj


class CellSignupForm(forms.ModelForm):
    """About page: sign up for a cell group with a name, phone number, campus and postcode area."""

    postcode = forms.CharField(
        label="Postcode area",
        max_length=10,
        widget=forms.TextInput(attrs={"placeholder": "e.g. LU1, PE1", "autocomplete": "postal-code", "autocapitalize": "characters"}),
    )

    class Meta:
        model = ContactMessage
        fields = ("name", "phone", "branch")
        labels = {"name": "Full name", "phone": "Phone number", "branch": "Nearest campus"}
        widgets = {
            "name": forms.TextInput(attrs={"autocomplete": "name", "placeholder": "Your name"}),
            "phone": forms.TelInput(attrs={"autocomplete": "tel", "placeholder": "+44 …"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["phone"].required = True
        # Campus is optional: it only helps route the sign-up to the right cell coordinator.
        self.fields["branch"].queryset = self.fields["branch"].queryset.filter(is_active=True)
        self.fields["branch"].required = False
        self.fields["branch"].empty_label = "Not sure yet"

    def clean_postcode(self):
        value = " ".join((self.cleaned_data.get("postcode") or "").upper().split())
        if len(value) < 2 or not all(ch.isalnum() or ch == " " for ch in value):
            raise forms.ValidationError("Enter the first part of your postcode, for example LU1 or PE1.")
        return value

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.kind = ContactMessage.Kind.CONTACT
        obj.subject = "Cell group sign-up"
        obj.message = f"Postcode area: {self.cleaned_data['postcode']}"
        if commit:
            obj.save()
        return obj


class PublicPrayerForm(forms.ModelForm):
    class Meta:
        model = PrayerRequest
        fields = ("name", "email", "title", "request", "branch", "is_public")
        labels = {"request": "Your prayer request", "is_public": "Share with the prayer wall (public)"}


class PublicPraiseForm(forms.ModelForm):
    class Meta:
        model = PraiseReport
        fields = ("name", "category", "story", "branch")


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
