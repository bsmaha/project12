import datetime as dt
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from django import forms
from django.utils import timezone

from supplements import units

from . import services
from .estimates import ML
from .models import Episode

MOST_ML = 10_000


def _number(top, places, **messages):
    return forms.DecimalField(required=False, min_value=0, max_value=top, max_digits=7, decimal_places=places, error_messages={
        "invalid": "Enter a number.", "min_value": "Enter 0 or more.", "max_digits": "Use fewer digits.", "max_whole_digits": "Use fewer digits.",
        "max_decimal_places": f"Use at most {places} decimals.", **messages})


class DrinkForm(forms.Form):
    """What was in the glass. Only the type is needed: what is left empty is saved as not known."""

    kind = forms.ChoiceField(choices=Episode.KINDS, error_messages={"required": "Choose a type.", "invalid_choice": "Choose one of the types shown."})
    name = forms.CharField(max_length=80, required=False)
    amount = _number(MOST_ML, 2, max_value=f"Enter at most {MOST_ML} ml.")
    unit = forms.ChoiceField(choices=Episode.UNITS, error_messages={"required": "Choose a unit.", "invalid_choice": "Choose one of the units shown."})
    abv = _number(100, 2, max_value="Enter a percentage up to 100.")
    energy_kcal = forms.IntegerField(required=False, min_value=0, max_value=20000, error_messages={
        "invalid": "Enter a whole number.", "min_value": "Enter 0 or more.", "max_value": "Enter 20000 or less."})

    def __init__(self, *args, energy=True, saved=None, **kwargs):
        """`energy`: nutrition is on. Without it the field is gone and a value that was `saved` stays as it is."""
        super().__init__(*args, **kwargs)
        self.saved = saved
        for f in ("amount", "abv"):  # 330, not 330.00
            if self.initial.get(f) is not None:
                self.initial[f] = units.number(self.initial[f])
        if not energy:
            del self.fields["energy_kcal"]

    def clean(self):
        data = super().clean()
        amount, unit = data.get("amount"), data.get("unit")
        if amount == 0:
            self.add_error("amount", "Enter more than 0, or leave it empty if you don't know.")
        elif amount and unit and amount * ML[unit] > MOST_ML:
            self.add_error("amount", f"Enter at most {MOST_ML} ml. Check the unit too.")
        return data

    def drink(self):
        kept = getattr(self.saved, "energy_kcal", None)
        return {f: self.cleaned_data.get(f, kept) if f == "energy_kcal" else self.cleaned_data[f] for f in services.DRINK}


class EpisodeRow(DrinkForm):
    """An episode in a file, without its moments, which are exact there (wellness.exchange)."""

    notes = forms.CharField(max_length=500, required=False)
    tags = forms.MultipleChoiceField(choices=Episode.TAGS, required=False, error_messages={"invalid_choice": "Use only the ones listed."})


class EpisodeForm(DrinkForm):
    """Add an episode, or correct one (`episode`). Times are wall clock where the member was when they entered it.

    `form_key` and `revision` go back as the page had them; `replace_free` is the member's yes to replacing an alcohol-free mark: the day the page named, so
    that it never counts for another day chosen afterwards."""

    date = forms.DateField(error_messages={"required": "Choose a day.", "invalid": "Choose a day."})
    start_time = forms.TimeField(error_messages={"required": "Choose a time.", "invalid": "Choose a time."})
    finish_date = forms.DateField(required=False, error_messages={"invalid": "Choose a day."})
    finish_time = forms.TimeField(required=False, error_messages={"invalid": "Choose a time."})
    notes = forms.CharField(max_length=500, required=False)
    tags = forms.MultipleChoiceField(choices=Episode.TAGS, required=False, error_messages={"invalid_choice": "Choose from the ones shown."})
    meal = forms.ModelChoiceField(queryset=None, required=False, error_messages={"invalid_choice": "Choose one of the meals shown."})
    replace_free = forms.DateField(required=False)
    form_key = forms.UUIDField(widget=forms.HiddenInput)
    revision = forms.IntegerField(widget=forms.HiddenInput)

    def __init__(self, user, *args, episode=None, meals=None, **kwargs):
        """`meals`: the ones that can be sent while nutrition is on; without it there is no such field. The service decides whether one fits."""
        self.episode, self.profile = episode, user.profile
        self.zone = services.tz(episode) if episode else user.profile.tz
        if episode:
            start, end = episode.started_at.astimezone(self.zone), episode.finished_at and episode.finished_at.astimezone(self.zone)
            kwargs["initial"] = {**{f: getattr(episode, f) for f in (*services.DRINK, "date", "notes", "tags", "meal", "revision")},
                                 "start_time": start.time(), "finish_date": end and end.date(), "finish_time": end and end.time(), **kwargs.get("initial", {})}
            # Left empty where the time alone says it, so that a drink can move to another day without a second change
            if end and self._finish(episode.started_at, episode.date, end.time(), None) == episode.finished_at:
                kwargs["initial"]["finish_date"] = None
        super().__init__(*args, saved=episode, **kwargs)
        del self.fields["form_key" if episode else "revision"]
        if meals is None:
            del self.fields["meal"]
        else:
            self.fields["meal"].queryset = meals

    def _moment(self, date, time, saved=None, after=None):
        """The moment of a wall-clock time. One that wasn't touched stays exact, also in a repeated hour. In a repeated hour the
        first pass counts, or the second when only that is `after` the start."""
        if saved and saved.astimezone(self.zone).replace(tzinfo=None, second=0, microsecond=0) == dt.datetime.combine(date, time.replace(second=0, microsecond=0)):
            return saved
        from wellness.services import local_moment
        moment = local_moment(SimpleNamespace(tz=self.zone), date, time)
        if moment is None:
            raise forms.ValidationError("The clocks went forward and skipped that time. Choose another.")
        moment = moment.astimezone(dt.UTC)
        if after and moment <= after:
            second = dt.datetime.combine(date, time, tzinfo=self.zone).replace(fold=1).astimezone(dt.UTC)
            if second > after:
                return second
        return moment

    def _finish(self, start, date, time, given):
        """Without a day, a time at or before the start means the next day."""
        saved = self.episode and self.episode.finished_at
        moment = self._moment(given or date, time, saved, after=start)
        if not given and moment <= start:
            moment = self._moment(date + dt.timedelta(days=1), time, saved)
        return moment

    def clean(self):
        data = super().clean()
        date, time, end_date, end_time = (data.get(k) for k in ("date", "start_time", "finish_date", "finish_time"))
        start = end = None
        if date and not services.EARLIEST <= date <= timezone.now().astimezone(self.zone).date():
            self.add_error("date", "Choose today or an earlier day.")
        elif date and time:
            try:
                start = self._moment(date, time, self.episode and self.episode.started_at)
            except forms.ValidationError as e:
                self.add_error("start_time", e)
            if start and start > timezone.now():
                self.add_error("start_time", "That time hasn't happened yet.")
        if end_date and not end_time and "finish_time" not in self.errors:
            self.add_error("finish_time", "Add the time it finished, or leave the day empty too.")
        elif start and end_time and not {"start_time", "finish_date"} & set(self.errors):
            try:
                end = self._finish(start, date, end_time, end_date)
            except (forms.ValidationError, OverflowError) as e:
                self.add_error("finish_time", e if isinstance(e, forms.ValidationError) else "Choose a time.")
            if end and end > timezone.now():
                self.add_error("finish_time", "That time hasn't happened yet.")
            elif end and not start < end <= start + services.LONGEST:
                self.add_error("finish_time", "It has to finish after it started, within 24 hours.")
        data["started_at"], data["finished_at"] = start, end
        return data

    @property
    def replaces(self):
        return self.cleaned_data["replace_free"] is not None and self.cleaned_data["replace_free"] == self.cleaned_data["date"]

    def values(self):
        d = self.cleaned_data
        return {**self.drink(), "date": d["date"], "timezone": str(self.zone), "started_at": d["started_at"], "finished_at": d["finished_at"],
                "notes": d["notes"], "tags": [c for c, _label in Episode.TAGS if c in d["tags"]], **({"meal": d["meal"]} if "meal" in self.fields else {})}


def zone(name):
    """A timezone a file names, or None."""
    try:
        return ZoneInfo(name) if isinstance(name, str) and len(name) <= 64 else None
    except (ValueError, OSError):  # ZoneInfoNotFoundError is a KeyError
        return None
    except KeyError:
        return None
