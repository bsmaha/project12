"""Recorded values, their timeline and the repeat reminders (#28). See docs/MEASUREMENTS.md.

Values are only stored, converted for display and subtracted. Nothing here scores, interprets or judges a value, sets a
target or shares anything, and the training engine reads none of it."""
import calendar
import datetime as dt
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from health.models import HealthSample
from wellness import services as wellness
from wellness.models import DayEntry, ModuleSetting

from . import catalog
from .models import Cadence, CustomMeasure, DisplayUnits, Reading

MODULE = "measurements"
AHEAD_DAYS = 120  # how far reminders are written ahead
TOP_UP_DAYS = 90  # they are extended once less than this is left


@dataclass(frozen=True)
class Series:
    """One thing followed over time: a catalog metric or a custom measure."""

    metric: catalog.Metric | None = None
    custom: CustomMeasure | None = None

    @property
    def key(self):
        return self.metric.code if self.metric else f"custom_{self.custom.pk}"

    @property
    def label(self):
        return self.metric.label if self.metric else self.custom.name

    @property
    def units(self):
        return self.metric.units if self.metric else [self.custom.unit]

    @property
    def paired(self):
        return self.key == "blood_pressure"

    @property
    def screening(self):
        return self.metric.group != catalog.BODY if self.metric else self.custom.screening


# ---- units ----------------------------------------------------------------------------------------------------------

def display_units(user):
    """{unit_key: unit}: what the member chose, else the unit they last entered, else the first one."""
    last = {}
    for metric, unit in Reading.objects.filter(user=user, custom=None).order_by("created_at").values_list("metric", "unit"):
        last[catalog.BY_CODE[metric].unit_key] = unit
    row = DisplayUnits.objects.filter(user=user).first()
    return {**{k: units[0] for k, units in catalog.UNIT_CHOICES.items()}, **last, **(row.units if row else {})}


@transaction.atomic
def set_display_unit(user, key, unit):
    if unit not in catalog.UNIT_CHOICES.get(key, []):
        raise ValueError(unit)
    wellness.require_on(user, MODULE)
    DisplayUnits.objects.get_or_create(user=user)
    row = DisplayUnits.objects.select_for_update().get(user=user)
    row.units = {**row.units, key: unit}
    row.save(update_fields=["units"])


# ---- timeline -------------------------------------------------------------------------------------------------------

def _synced_weights(user):
    """(samples to show, number left out). Health Connect record ids already stop one record arriving twice. When several
    apps reported the same day, only the app with the most records counts, as in health.services.nightly."""
    samples = list(HealthSample.objects.filter(user=user, kind="weight").order_by("start"))
    totals = Counter(s.source for s in samples)
    by_day = defaultdict(set)
    for s in samples:
        by_day[s.local_date].add(s.source)
    kept = [s for s in samples if s.source == max(by_day[s.local_date], key=lambda name: (totals[name], name))]
    return kept, len(samples) - len(kept)


def _value_text(value, value2, paired):
    return f"{catalog.text(value)}/{catalog.text(value2)}" if paired else catalog.text(value)


def on_day(user, day):
    """The member's own values dated that day, for the day page."""
    return [{"pk": r.pk, "label": Series(metric=catalog.BY_CODE.get(r.metric), custom=r.custom).label, "text": value_text(r), "time": r.time}
            for r in Reading.objects.filter(user=user, date=day).select_related("custom")]


def value_text(r):
    """A reading as it was entered."""
    return f"{_value_text(r.value, r.value2, r.metric == 'blood_pressure')} {r.unit}"


def _manual_point(r, series, unit):
    value, value2 = r.value, r.value2
    if series.metric:
        value, value2 = (catalog.convert(series.metric, v, r.unit, unit) for v in (value, value2))
    return {"date": r.date, "time": r.time, "value": value, "value2": value2, "text": _value_text(value, value2, series.paired),
            "original": "" if r.unit == unit else value_text(r), "synced": False,
            "source": f"Entered by you{f', {r.source}' if r.source else ''}", "note": r.note,
            "fasting": r.get_fasting_display() if r.fasting else "", "reported_range": r.reported_range, "pk": r.pk}


def _synced_point(s, series, unit, tz):
    kg = (Decimal(s.value) / 1000).quantize(Decimal("0.1"))
    value = kg if unit == "kg" else catalog.convert(series.metric, Decimal(s.value) / 1000, "kg", unit)
    return {"date": s.local_date, "time": s.start.astimezone(tz).time().replace(second=0, microsecond=0), "value": value,
            "value2": None, "text": catalog.text(value), "original": "" if unit == "kg" else f"{catalog.text(kg)} kg",
            "synced": True, "source": f"Health Connect, {s.source}", "note": "", "fasting": "", "reported_range": "", "pk": None}


def timeline(user, series, unit):
    """(points oldest first, synced copies left out). Manual and synced values stand side by side: neither replaces,
    averages or adds to the other, and a day without a value has no point."""
    readings = Reading.objects.filter(user=user, custom=series.custom, metric=series.metric.code if series.metric else "")
    points, hidden = [_manual_point(r, series, unit) for r in readings], 0
    if series.key == "weight":
        samples, hidden = _synced_weights(user)
        points += [_synced_point(s, series, unit, user.profile.tz) for s in samples]
    points.sort(key=lambda p: (p["date"], p["time"] or dt.time()))
    return points, hidden


def change(first, last):
    """Last minus first of the values as shown, so the numbers on the page add up. Missing on either side stays missing."""
    def signed(a, b):
        if a is None or b is None:
            return "–"
        d = b - a
        return ("+" if d > 0 else "") + catalog.text(d)
    if first["value2"] is None and last["value2"] is None:
        return signed(first["value"], last["value"])
    return f"{signed(first['value'], last['value'])}/{signed(first['value2'], last['value2'])}"


def overview(user):
    """(body rows, screening rows, series without any value) for the Measurements page."""
    units = display_units(user)
    rows, empty = {False: [], True: []}, []
    every = [Series(metric=m) for m in catalog.METRICS] + [Series(custom=c) for c in CustomMeasure.objects.filter(user=user)]
    recorded = set(Reading.objects.filter(user=user).values_list("metric", "custom_id"))
    for s in every:
        has_manual = ((s.metric.code, None) if s.metric else ("", s.custom.pk)) in recorded
        unit = units[s.metric.unit_key] if s.metric else s.custom.unit
        points = timeline(user, s, unit)[0] if has_manual or s.key == "weight" else []
        if points:
            rows[s.screening].append({"series": s, "unit": unit, "last": points[-1], "count": len(points),
                                      "previous": points[-2] if len(points) > 1 else None})
        else:
            empty.append(s)
    return rows[False], rows[True], empty


# ---- recording ------------------------------------------------------------------------------------------------------

# Every write below checks for itself that the module is on and the row is the member's own (else ModuleOff or
# DoesNotExist). The module's lock also puts one member's writes in a row, so a form sent twice at once is stored once.

AS_ENTERED = ("value", "value2", "unit", "date", "time", "source", "note", "fasting", "reported_range")


def _identical(user, fields):
    """The member's readings that say exactly the same, oldest first. Call with the module's lock held."""
    return Reading.objects.filter(user=user, **{k: fields[k] for k in ("metric", "custom", *AS_ENTERED)}).order_by("pk")


def _store(user, fields, entry):
    """The reading that says this: the one already there, or a new one. `entry` is linked to it. A reading answers one
    reminder at most, so one that already answers another is refused, not moved."""
    same = list(_identical(user, fields).select_related("entry"))
    if not same:
        return Reading.objects.create(user=user, entry=entry, **fields)
    if entry is None:
        return same[0]
    free = next((r for r in same if r.entry_id is None), None)
    if free is None:
        other = same[0].entry
        raise wellness.Refused(f"Exactly this value is already saved for “{other.title}” on {other.date.day} {other.date:%b}. "
                               "Add a time or a note if this is another measurement, or mark this reminder as done without values.")
    Reading.objects.filter(pk=free.pk).update(entry=entry)  # only the link: the value and its history stay as they are
    free.entry = entry
    return free


@transaction.atomic
def save_new(user, values, common, entry_pk=None):
    """Store the values of one form. Sending the same form twice stores them once. With `entry_pk`, the values answer
    that reminder and mark it done; after an undo, what it already has is neither stored again nor replaced."""
    wellness.require_on(user, MODULE)
    for v in values:
        if v["custom"]:
            CustomMeasure.objects.get(pk=v["custom"].pk, user=user)
    entry = None
    if entry_pk:  # deleted or recorded somewhere else meanwhile: the values still count, on their own
        entry = DayEntry.objects.select_for_update().filter(pk=entry_pk, user=user, module=MODULE, status="planned").first()
    if entry and any((r.metric, r.custom_id) in {(v["metric"], v["custom"] and v["custom"].pk) for v in values}
                     for r in entry.readings.all()):
        raise wellness.Refused("This reminder already has that value. Correct it instead of adding it again.")
    saved = [_store(user, {**v, **common}, entry) for v in values]
    if entry:
        wellness.record(user, entry.pk, "done")
    return saved


@transaction.atomic
def update_reading(user, pk, fields):
    """Correct a reading. Refused when it would become an exact copy of another: merging the two would lose one, so the
    member decides."""
    wellness.require_on(user, MODULE)
    r = Reading.objects.select_for_update().get(pk=pk, user=user)
    new = {"metric": r.metric, "custom": r.custom, **{k: fields[k] for k in AS_ENTERED}}
    if any(getattr(r, k) != new[k] for k in AS_ENTERED) and _identical(user, new).exclude(pk=pk).exists():
        raise wellness.Refused("You already have exactly this value for that day and time. Nothing was changed. "
                               "If this one is a duplicate, delete it below; otherwise give it a time or a note.")
    for k in AS_ENTERED:
        setattr(r, k, fields[k])
    r.save()
    return r


@transaction.atomic
def delete_reading(user, pk):
    wellness.require_on(user, MODULE)
    Reading.objects.get(pk=pk, user=user).delete()


@transaction.atomic
def add_custom(user, name, unit, screening):
    """The member's measure with that name and unit: the existing one, or a new one."""
    wellness.require_on(user, MODULE)
    same = {"user": user, "unit": unit, "screening": screening}
    return CustomMeasure.objects.filter(name__iexact=name, **same).first() or CustomMeasure.objects.create(name=name, **same)


@transaction.atomic
def rename_custom(user, pk, name):
    """False when the member already has another one with that name and unit."""
    wellness.require_on(user, MODULE)
    c = CustomMeasure.objects.get(pk=pk, user=user)
    if CustomMeasure.objects.filter(user=user, name__iexact=name, unit=c.unit, screening=c.screening).exclude(pk=pk).exists():
        return False
    c.name = name
    c.save(update_fields=["name"])
    return True


@transaction.atomic
def remove_custom(user, pk):
    """False while it still has values."""
    wellness.require_on(user, MODULE)
    c = CustomMeasure.objects.get(pk=pk, user=user)
    if c.readings.exists():
        return False
    c.delete()
    return True


@transaction.atomic
def restore_readings(user, rows):
    """Import: readings from a file that the caller already checked and compared with the ones that are there."""
    wellness.require_on(user, MODULE)
    measures = {}
    for r in rows:
        c = r["custom"]
        if c is not None:
            key = (c.name.casefold(), c.unit, c.screening)
            if key not in measures:
                measures[key] = add_custom(user, c.name, c.unit, c.screening)
            r["custom"] = measures[key]
    Reading.objects.bulk_create([Reading(user=user, **r) for r in rows])


# ---- repeat reminders -----------------------------------------------------------------------------------------------

def _occurrence(c, n):
    """The n-th date, always counted from the start: monthly from 31 January is 28 February, then 31 March."""
    if c.unit != "months":
        return c.start + dt.timedelta(days=n * c.every * (7 if c.unit == "weeks" else 1))
    month = c.start.month - 1 + n * c.every
    year, month = c.start.year + month // 12, month % 12 + 1
    return dt.date(year, month, min(c.start.day, calendar.monthrange(year, month)[1]))


def occurrences(c, first, last):
    n, out = 0, []
    while (day := _occurrence(c, n)) <= last:
        if day >= first:
            out.append(day)
        n += 1
    return out


def _prefix(c):
    return f"cadence:{c.pk}:"


@transaction.atomic
def extend(user, pk, today):
    """Write planned entries up to AHEAD_DAYS from today. A date already written or removed is never written again."""
    wellness.require_on(user, MODULE)
    c = Cadence.objects.select_for_update().get(pk=pk, user=user)
    first = max(today, c.generated_to + dt.timedelta(days=1)) if c.generated_to else today
    last = today + dt.timedelta(days=AHEAD_DAYS)
    DayEntry.objects.bulk_create([
        DayEntry(user_id=c.user_id, module=MODULE, date=d, time=c.time, title=c.title, origin=f"{_prefix(c)}{d.isoformat()}")
        for d in occurrences(c, first, last) if d.isoformat() not in c.removed], ignore_conflicts=True)
    c.generated_to = max(last, c.generated_to or last)
    c.save(update_fields=["generated_to"])


def extend_due():
    """Called by the reminder cron: top up every cadence that is running low, for members with the module on."""
    soon = timezone.now().date() + dt.timedelta(days=TOP_UP_DAYS)
    on = ModuleSetting.objects.filter(module=MODULE, enabled=True).values("user")
    for c in Cadence.objects.filter(user__in=on, generated_to__lt=soon).select_related("user__profile"):
        try:
            extend(c.user, c.pk, c.user.profile.today())
        except (wellness.ModuleOff, Cadence.DoesNotExist):  # turned off or stopped since the query
            continue


def _clear_planned(c, today):
    """Remove what is still planned from today on. Recorded entries, missed days and undone ones that have values stay."""
    DayEntry.objects.filter(user_id=c.user_id, module=MODULE, status="planned", date__gte=today, readings=None,
                            origin__startswith=_prefix(c)).delete()


@transaction.atomic
def save_cadence(user, c):
    wellness.require_on(user, MODULE)
    today = user.profile.today()
    c.user = user
    if c.pk:
        c.removed = Cadence.objects.select_for_update().get(pk=c.pk, user=user).removed
        _clear_planned(c, today)
    c.generated_to = None
    c.save()
    extend(user, c.pk, today)


@transaction.atomic
def delete_cadence(user, pk):
    wellness.require_on(user, MODULE)
    c = Cadence.objects.select_for_update().get(pk=pk, user=user)
    _clear_planned(c, user.profile.today())
    c.delete()


def _origin(entry):
    """(cadence pk, day it was written for) of an entry a cadence wrote, else (None, None)."""
    parts = entry.origin.split(":")
    return (int(parts[1]), parts[2]) if parts[0] == "cadence" else (None, None)


def entry_deleted(entry):
    """Called by wellness.services.delete, in its transaction. The day is remembered, so changing the repeat later doesn't
    bring it back. Values that answered it stay."""
    pk, day = _origin(entry)
    c = Cadence.objects.select_for_update().filter(pk=pk, user=entry.user_id).first()
    if c and day not in c.removed:
        c.removed = [*c.removed, day]
        c.save(update_fields=["removed"])


def next_date(c, today):
    """The next date a cadence falls on, for its row on the page."""
    n = 0
    while (day := _occurrence(c, n)) < today:
        n += 1
    return day


def group_of(entry):
    """The form a reminder opens, or None for an entry added by hand or whose cadence is gone."""
    return Cadence.objects.filter(pk=_origin(entry)[0], user=entry.user_id).values_list("group", flat=True).first()


# ---- the member's own data (called by wellness.services) ------------------------------------------------------------

def stored_count(user):
    return sum(model.objects.filter(user=user).count() for model in (Reading, CustomMeasure, Cadence))


@transaction.atomic
def delete_all(user):
    """Everything recorded here. Weight copied from Health Connect is deleted under Health Connect."""
    n = stored_count(user)
    for model in (Reading, CustomMeasure, Cadence, DisplayUnits):
        model.objects.filter(user=user).delete()
    return n


def export_rows(user):
    def hm(t):
        return f"{t:%H:%M}" if t else None
    row = DisplayUnits.objects.filter(user=user).first()
    return {"display_units": row.units if row else {},
            "readings": [{"metric": r.metric or None, "name": r.custom.name if r.custom else catalog.BY_CODE[r.metric].label,
                          "screening": Series(catalog.BY_CODE.get(r.metric), r.custom).screening, "value": f"{r.value.normalize():f}",
                          "diastolic": f"{r.value2.normalize():f}" if r.value2 is not None else None, "unit": r.unit,
                          "date": r.date.isoformat(), "time": hm(r.time), "source": r.source or "manual", "note": r.note or None,
                          "fasting": {"yes": True, "no": False}.get(r.fasting), "reported_range": r.reported_range or None}
                         for r in Reading.objects.filter(user=user).select_related("custom")],
            "reminders": [{"title": c.title, "group": c.group, "every": c.every, "unit": c.unit, "start": c.start.isoformat(),
                           "time": hm(c.time)} for c in Cadence.objects.filter(user=user)]}
