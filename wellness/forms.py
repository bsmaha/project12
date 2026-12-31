import datetime as dt

from django import forms
from django.utils import timezone

from . import services
from .modules import BY_CODE

RANGE_DAYS = 366


def happened_at(profile, entry, day, time):
    """The moment a member says an entry happened, or a ValidationError that says why it can't be."""
    if abs((day - entry.date).days) > RANGE_DAYS:
        raise forms.ValidationError("Choose a day within a year of the planned day.")
    before = entry.done_at.astimezone(profile.tz) if entry.done_at else None
    if before and (day, time) == (before.date(), dt.time(before.hour, before.minute)):
        return entry.done_at  # untouched: keep the exact moment, also in a repeated hour
    moment = services.local_moment(profile, day, time)
    if moment is None:
        raise forms.ValidationError("The clocks went forward and skipped that time. Choose another.")
    if moment > timezone.now():
        raise forms.ValidationError("That time hasn't happened yet.")
    return moment


class EntryForm(forms.Form):
    """Add or change a planned entry. The module can't change afterwards."""

    module = forms.ChoiceField(error_messages={"required": "Choose what to add.", "invalid_choice": "Choose one of the options shown."})
    title = forms.CharField(max_length=80, error_messages={"required": "Give it a short name."})
    date = forms.DateField(error_messages={"required": "Choose a day.", "invalid": "Choose a day."})
    time = forms.TimeField(required=False)
    note = forms.CharField(max_length=300, required=False)
    happened = forms.BooleanField(required=False)  # only counts on a day that has passed

    def __init__(self, profile, modules, *args, editing=False, photo=False, **kwargs):
        """`photo`: a meal that a photo is added to next. It needs no name, and can't be on a later day."""
        super().__init__(*args, **kwargs)
        self.today, self.photo = profile.today(), photo
        self.fields["module"].choices = [(c, BY_CODE[c].entry) for c in modules]
        if editing:
            del self.fields["module"], self.fields["happened"]
        if photo:
            self.fields["title"].required = False

    def clean_title(self):
        return self.cleaned_data["title"] or "Meal"  # empty only with a photo

    def clean_date(self):
        day = self.cleaned_data["date"]
        if abs((day - self.today).days) > RANGE_DAYS:
            raise forms.ValidationError("Choose a day within a year of today.")
        if self.photo and day > self.today:
            raise forms.ValidationError("A photo can be added today or on an earlier day. Save the meal without one for now.")
        return day


class RecordedForm(forms.Form):
    """Correct an entry that is already recorded: when it happened, and the note. What was planned stays as it was."""

    note = forms.CharField(max_length=300, required=False)
    done_date = forms.DateField(error_messages={"required": "Choose a day.", "invalid": "Choose a day."})
    done_time = forms.TimeField(error_messages={"required": "Choose a time.", "invalid": "Choose a time."})

    def __init__(self, profile, entry, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.profile, self.entry = profile, entry
        if entry.status != "done":
            del self.fields["done_date"], self.fields["done_time"]

    def clean(self):
        data = super().clean()
        if self.entry.status != "done" or not data.get("done_date") or not data.get("done_time"):
            return data
        data["done_at"] = happened_at(self.profile, self.entry, data["done_date"], data["done_time"])
        return data
