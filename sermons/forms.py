from django import forms

from .models import SermonNote


class SermonNoteForm(forms.ModelForm):
    class Meta:
        model = SermonNote
        fields = ("speaker", "series", "notes", "is_featured", "is_hidden", "show_live_recording")
        widgets = {"notes": forms.Textarea(attrs={"rows": 4})}
        labels = {"show_live_recording": "Show this live recording on the website and app"}

    side_fields = ("is_featured", "is_hidden", "show_live_recording")

    @property
    def main_fields(self):
        return [self[n] for n in self.fields if n not in self.side_fields]

    @property
    def side_bound_fields(self):
        return [self[n] for n in self.side_fields if n in self.fields]
