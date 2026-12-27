import datetime as dt

from django import forms

from . import catalog
from .models import Cadence, CustomMeasure, Reading

EARLIEST = dt.date(1920, 1, 1)
WIDEST = 999_999  # custom measures: only what the column holds; negative values are allowed


def number(low, high, required=False):
    limits = f"Enter a number from {catalog.text(low)} to {catalog.text(high)}."
    return forms.DecimalField(required=required, min_value=low, max_value=high, max_digits=9, decimal_places=3, error_messages={
        "required": "Enter a number.", "invalid": "Enter a number.", "min_value": limits, "max_value": limits,
        "max_digits": "Use fewer digits.", "max_whole_digits": "Use fewer digits.", "max_decimal_places": "Use at most 3 decimals."})


def plain(value):
    """A stored number as an <input type=number> takes it."""
    return None if value is None else f"{value.normalize():f}"


class ValuesForm(forms.Form):
    """The values taken at one moment, each optional: what is left empty is simply not stored. With `reading`, corrects
    that one value. Fields per series: <key>, <key>_unit, and where they apply <key>_2 (diastolic) and <key>_range."""

    date = forms.DateField(error_messages={"required": "Choose a day.", "invalid": "Choose a day."})
    time = forms.TimeField(required=False, error_messages={"invalid": "Choose a time."})
    fasting = forms.ChoiceField(required=False, choices=Reading.FASTING)
    source = forms.CharField(max_length=80, required=False)
    note = forms.CharField(max_length=300, required=False)

    def __init__(self, profile, series, units, *args, reading=None, **kwargs):
        initial = {"date": profile.today()}
        if reading:
            key = series[0].key
            initial = {k: getattr(reading, k) for k in ("date", "time", "fasting", "source", "note")}
            initial |= {key: plain(reading.value), f"{key}_2": plain(reading.value2), f"{key}_unit": reading.unit,
                        f"{key}_range": reading.reported_range}
        super().__init__(*args, initial=initial, **kwargs)
        self.profile, self.series, self.reading = profile, series, reading
        if not any(s.metric and s.metric.group in catalog.FASTING_GROUPS for s in series):
            del self.fields["fasting"]
        for s in series:
            self.fields[s.key] = number(-WIDEST, WIDEST, required=bool(reading))
            self.fields[f"{s.key}_unit"] = forms.ChoiceField(
                choices=[(u, u) for u in s.units], initial=units[s.metric.unit_key] if s.metric else s.custom.unit,
                error_messages={"required": "Choose a unit.", "invalid_choice": "Choose one of the units shown."})
            if s.paired:
                self.fields[f"{s.key}_2"] = number(-WIDEST, WIDEST)
            if s.screening:
                self.fields[f"{s.key}_range"] = forms.CharField(max_length=80, required=False)

    def rows(self):
        """What the template loops over, one per series."""
        def field(name):
            return self[name] if name in self.fields else None
        return [{"series": s, "value": self[s.key], "unit": self[f"{s.key}_unit"], "second": field(f"{s.key}_2"),
                 "range": field(f"{s.key}_range")} for s in self.series]

    def _check_limits(self, name, metric, unit):
        value = self.cleaned_data.get(name)
        if value is not None:
            low, high = catalog.limits(metric, unit)
            if not low <= value <= high:
                self.add_error(name, f"Enter a number from {catalog.text(low)} to {catalog.text(high)} {unit}. Check the unit too.")

    def clean(self):
        data = super().clean()
        day, time = data.get("date"), data.get("time")
        now = self.profile.local_now()
        if day and not EARLIEST <= day <= now.date():
            self.add_error("date", "Choose today or an earlier day.")
        elif day == now.date() and time and time > now.time():
            self.add_error("time", "That time hasn't happened yet.")
        for s in self.series:
            unit = data.get(f"{s.key}_unit")
            if s.metric and unit:
                self._check_limits(s.key, s.metric, unit)
                self._check_limits(f"{s.key}_2", s.metric, unit)
            top, bottom = data.get(s.key), data.get(f"{s.key}_2")
            if bottom is not None and top is None and s.key not in self.errors:
                self.add_error(s.key, "Enter the systolic value too.")
            elif bottom is not None and top is not None and bottom >= top:
                self.add_error(f"{s.key}_2", "Diastolic is the lower number.")
        if not self.errors and all(data.get(s.key) is None for s in self.series):
            raise forms.ValidationError("Enter at least one value.")
        return data

    def common(self):
        return {k: self.cleaned_data[k] for k in ("date", "time", "source", "note")}

    def values(self):
        """Reading fields for every series with a value."""
        d = self.cleaned_data
        return [{"metric": s.metric.code if s.metric else "", "custom": s.custom, "value": d[s.key], "value2": d.get(f"{s.key}_2"),
                 "unit": d[f"{s.key}_unit"], "reported_range": d.get(f"{s.key}_range", ""),
                 "fasting": d.get("fasting", "") if s.metric and s.metric.group in catalog.FASTING_GROUPS else ""}
                for s in self.series if d[s.key] is not None]


class CustomForm(forms.Form):
    """Name something new to measure. Its first value is entered on the next page."""

    name = forms.CharField(max_length=60, error_messages={"required": "Give it a short name."})
    unit = forms.CharField(max_length=20, error_messages={"required": "Enter the unit, for example cm, seconds or points."})
    screening = forms.ChoiceField(choices=[("", "Body measurement"), ("yes", "Screening result")], required=False)


class RenameForm(forms.ModelForm):
    class Meta:
        model = CustomMeasure
        fields = ["name"]
        error_messages = {"name": {"required": "Give it a short name."}}


class CadenceForm(forms.ModelForm):
    every = forms.IntegerField(min_value=1, max_value=99, error_messages={
        "required": "Enter a number.", "invalid": "Enter a whole number.", "min_value": "Enter 1 or more.", "max_value": "Enter 99 or less."})

    class Meta:
        model = Cadence
        fields = ["title", "group", "every", "unit", "start", "time"]
        error_messages = {"title": {"required": "Give it a short name."}, "start": {"required": "Choose a day.", "invalid": "Choose a day."}}

    def clean_start(self):
        day, today = self.cleaned_data["start"], self.instance.user.profile.today()
        if abs((day - today).days) > 366 and day != self.instance.start:
            raise forms.ValidationError("Choose a day within a year of today.")
        return day
