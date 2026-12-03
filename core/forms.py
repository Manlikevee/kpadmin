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
        obj.message = f"Pickup point: {self.cleaned_data.get('pickup_summary', '')}"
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

