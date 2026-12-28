import datetime as dt

from django import forms

from wellness.forms import RANGE_DAYS, happened_at

from . import units
from .models import Supplement
from .services import KEEP

TIMES = ["time_1", "time_2", "time_3"]
WEEKDAYS = list(enumerate(["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]))


class SupplementForm(forms.Form):
    """Everything is typed by the member. No field is prefilled with an amount."""

    name = forms.CharField(max_length=80, error_messages={"required": "Enter the name on the label."})
    form = forms.ChoiceField(choices=units.FORMS)
    strength = forms.DecimalField(max_digits=10, decimal_places=3, min_value=0, required=False)
    strength_unit = forms.ChoiceField(choices=[("", "Unit")] + units.STRENGTHS, required=False)
    quantity = forms.DecimalField(max_digits=8, decimal_places=3, error_messages={"required": "Enter how much you take each time."})
    instructions = forms.CharField(max_length=300, required=False)
    notes = forms.CharField(max_length=300, required=False)
    repeat = forms.ChoiceField(choices=Supplement.REPEATS)
    weekdays = forms.TypedMultipleChoiceField(choices=WEEKDAYS, coerce=int, required=False)
    every = forms.IntegerField(min_value=2, max_value=90, required=False)
    start_date = forms.DateField(error_messages={"required": "Choose a start day.", "invalid": "Choose a day."})
    end_date = forms.DateField(required=False, error_messages={"invalid": "Choose a day."})
    labels = forms.MultipleChoiceField(choices=units.LABELS, required=False)
    time_1 = forms.TimeField(required=False)
    time_2 = forms.TimeField(required=False)
    time_3 = forms.TimeField(required=False)
    stock = forms.DecimalField(max_digits=10, decimal_places=3, min_value=0, required=False)
    stock_shown = forms.CharField(required=False)  # what the page showed, to tell a new count from an untouched one

    def __init__(self, today, *args, saved=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.today, self.saved = today, saved

    def clean_quantity(self):
        if self.cleaned_data["quantity"] <= 0:
            raise forms.ValidationError("Enter an amount above zero.")
        return self.cleaned_data["quantity"]

    def clean_start_date(self):
        day = self.cleaned_data["start_date"]
        if day != (self.saved and self.saved.start_date) and abs((day - self.today).days) > RANGE_DAYS:
            raise forms.ValidationError("Choose a day within a year of today.")
        return day

    def clean(self):
        d = super().clean()
        if bool(d.get("strength")) != bool(d.get("strength_unit")) and "strength" not in self.errors:
            self.add_error("strength", "Enter both the strength and its unit, or neither.")
        repeat, start, end = d.get("repeat"), d.get("start_date"), d.get("end_date")
        if repeat != "weekdays":
            d["weekdays"] = []
        elif not d.get("weekdays"):
            self.add_error("weekdays", "Choose at least one day.")
        if repeat != "interval":
            d["every"] = None
            self.errors.pop("every", None)  # a leftover in a field this choice doesn't use
        elif not d.get("every") and "every" not in self.errors:
            self.add_error("every", "Enter a number of days from 2 to 90.")
        if repeat == "once":
            d["end_date"] = None
            if start and start < self.today and not self.saved:
                self.add_error("start_date", "Choose today or a later day.")
        elif start and end and end < start:
            self.add_error("end_date", "The last day can't be before the start.")
        times = sorted({f"{d[t]:%H:%M}" for t in TIMES if d.get(t)})
        d["slots"] = times + [c for c, _label in units.LABELS if c in d.get("labels", [])]
        if not d["slots"] and not any(t in self.errors for t in TIMES):
            self.add_error("time_1", "Choose at least one time or moment.")
        d["strength_unit"] = d.get("strength_unit") or ""
        if d.get("stock") is not None and d.get("stock_shown") == units.number(d["stock"]):
            d["stock"] = KEEP
        return d

    def supplement(self):
        return {k: v for k, v in self.cleaned_data.items() if k not in ("labels", "stock_shown", *TIMES)}


def initial(s, left):
    """An existing supplement as SupplementForm shows it."""
    clock = [x for x in s.slots if x not in dict(units.LABELS)]
    shown = units.number(left["value"]) if left else ""
    return {**{k: getattr(s, k) for k in ("name", "form", "strength_unit", "instructions", "notes", "repeat", "weekdays", "every",
                                          "start_date", "end_date")},
            "strength": units.number(s.strength), "quantity": units.number(s.quantity), "labels": [x for x in s.slots if x not in clock],
            **{t: dt.time.fromisoformat(c) for t, c in zip(TIMES, clock, strict=False)}, "stock": shown, "stock_shown": shown}


class LogForm(forms.Form):
    status = forms.ChoiceField(choices=[("done", "Taken"), ("skipped", "Skipped"), ("planned", "Not logged")],
                               error_messages={"required": "Choose what happened."})
    done_date = forms.DateField(required=False, error_messages={"invalid": "Choose a day."})
    done_time = forms.TimeField(required=False, error_messages={"invalid": "Choose a time."})
    taken = forms.DecimalField(max_digits=8, decimal_places=3, required=False)
    note = forms.CharField(max_length=300, required=False)

    def __init__(self, profile, entry, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.profile, self.entry = profile, entry

    def clean(self):
        d = super().clean()
        d["done_at"] = None
        if d.get("status") != "done":
            for f in ("done_date", "done_time", "taken"):
                self.errors.pop(f, None)
            d["taken"] = None
            return d
        if self.entry.date > self.profile.today():
            raise forms.ValidationError("That's planned for a later day. Mark it taken on the day.")
        if d.get("taken") is not None and d["taken"] <= 0:
            self.add_error("taken", "Enter an amount above zero, or leave it empty if you don't know.")
        for f, text in (("done_date", "Choose a day."), ("done_time", "Choose a time.")):
            if not d.get(f) and f not in self.errors:
                self.add_error(f, text)
        if d.get("done_date") and d.get("done_time"):
            d["done_at"] = happened_at(self.profile, self.entry, d["done_date"], d["done_time"])
        return d
