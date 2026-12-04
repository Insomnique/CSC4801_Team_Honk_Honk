from django import forms
from .models import Job
from datetime import timedelta
from django.utils import timezone
from .models import Slot


class JobForm(forms.ModelForm):
    required_skills = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "Python, SQL"}),
        help_text="Comma-separated. Leave empty for a job requiring no specific skills.",
    )

    class Meta:
        model = Job
        fields = ("title", "description", "required_skills")
        widgets = {"description": forms.Textarea(attrs={"rows": 8})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and isinstance(self.instance.required_skills, list):
            self.initial["required_skills"] = ", ".join(self.instance.required_skills)
        # Browsers count maxlength in UTF-16 units, Django's max_length counts
        # code points, so the attribute silently truncates valid input that
        # contains emoji/CJK Extension B (issue #62). The server validates instead.
        self.fields["title"].widget.attrs.pop("maxlength", None)

    def clean_required_skills(self):
        raw = self.cleaned_data.get("required_skills") or ""
        return [p.strip() for p in raw.split(",") if p.strip()]
    
    def clean_title(self):
        title = self.cleaned_data["title"]
        # The title is single-line: the edit popup puts it in an <input>, and the
        # browser silently strips line breaks from an input's value, which would
        # rewrite the stored title on an unrelated later edit (issue #69).
        # splitlines() covers \n, \r\n, \r and the other Unicode line boundaries.
        if len(title.splitlines()) > 1:
            raise forms.ValidationError("Job title must be a single line.")
        return title

    def save(self, commit=True):
        instance = super().save(commit=False)
        instance.required_skills = self.cleaned_data["required_skills"]
        if commit:
            instance.save()
        return instance
    
class SlotForm(forms.ModelForm):
    class Meta:
        model = Slot
        fields = ("start_time",)
        widgets = {
            "start_time": forms.DateTimeInput(
                attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"
            ),
        }

    def __init__(self, *args, **kwargs):
        self.employer = kwargs.pop("employer", None)
        super().__init__(*args, **kwargs)
        self.fields["start_time"].input_formats = ["%Y-%m-%dT%H:%M"]
        self.fields["start_time"].label = "Start time (UTC)"

    def clean_start_time(self):
        start = self.cleaned_data["start_time"]
        # "Start time (UTC)" accepts UTC only (input_formats is the naive
        # "%Y-%m-%dT%H:%M"), but DateTimeField ISO-parses an explicit offset
        # before input_formats. Reject a non-UTC offset before it reaches the
        # overflow guard, the overlap query or the database (issue #52): +16:00
        # 500s in Postgres, a large negative offset near the max date stores a
        # year-10000 slot that breaks the slot list, booking, delete and seed,
        # and +01:75 is silently read as +02:15.
        if start.utcoffset() != timedelta(0):
            raise forms.ValidationError(
                "Enter the start time in UTC, without a timezone offset."
            )
        # The UI's datetime-local input is minute-granularity; reject a
        # start_time with seconds so the stored and displayed boundaries
        # always agree (issue #32).
        if start.second != 0 or start.microsecond != 0:
            raise forms.ValidationError("Slot start time must be a whole minute.")
        if start <= timezone.now():
            raise forms.ValidationError("Slot must be in the future.")

        if self.employer is not None:
            # Guard against datetime overflow: a start_time near datetime.max
            # (e.g. 9999-12-31T23:30) makes start + 30 minutes raise
            # OverflowError (issue #18).
            try:
                end = start + timedelta(minutes=30)
            except OverflowError:
                raise forms.ValidationError("Slot start time is too far in the future.")
            overlaps = Slot.objects.filter(
                employer=self.employer,
                start_time__lt=end,
                end_time__gt=start,
            ).exists()
            if overlaps:
                raise forms.ValidationError(
                    "This time overlaps with a slot you already created."
                )
        return start

    def save(self, commit=True):
        instance = super().save(commit=False)
        instance.end_time = instance.start_time + timedelta(minutes=30)
        if commit:
            instance.save()
        return instance