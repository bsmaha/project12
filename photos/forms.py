import datetime as dt

from django import forms

EARLIEST = dt.date(2000, 1, 1)
AHEAD = dt.timedelta(days=366)
REPEATS = [(0, "Don't repeat"), (1, "Every week"), (2, "Every 2 weeks"), (4, "Every 4 weeks"), (12, "Every 12 weeks")]
DAY = {"required": "Choose a day.", "invalid": "Choose a day."}


class DayForm(forms.Form):
    """The day of a check-in to add photos to."""

    date = forms.DateField(error_messages=DAY)

    def __init__(self, today, *args, latest=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.today, self.latest = today, latest or today

    def clean_date(self):
        day = self.cleaned_data["date"]
        if day < EARLIEST:
            raise forms.ValidationError("Choose a day from the year 2000 on.")
        if day > self.latest:
            raise forms.ValidationError("Choose today or an earlier day." if self.latest == self.today
                                        else "Choose a day within a year of today.")
        return day


class CheckInForm(DayForm):
    title = forms.CharField(max_length=80, error_messages={"required": "Give it a short name."})
    note = forms.CharField(max_length=300, required=False)


class PhotoForm(forms.Form):
    """What photos.js says about a photo it has put in Drive."""

    view = forms.CharField(max_length=200, required=False)  # services.add_photo explains an empty one
    drive_id = forms.RegexField(r"^[A-Za-z0-9_-]{10,128}\Z")
    key = forms.UUIDField()
    width = forms.IntegerField(min_value=100, max_value=1600)
    height = forms.IntegerField(min_value=100, max_value=1600)


class MealPhotoForm(PhotoForm):
    view = None  # a meal's photos have no names


class ScheduleForm(forms.Form):
    weeks = forms.TypedChoiceField(choices=REPEATS, coerce=int, error_messages={"required": "Choose how often."})
    start = forms.DateField(error_messages=DAY)

    def __init__(self, today, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.today = today

    def clean(self):
        data = super().clean()
        start = data.get("start")
        if data.get("weeks") and start and not self.today <= start <= self.today + AHEAD:
            self.add_error("start", "Choose today or a day in the next year.")
        return data
