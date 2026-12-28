"""Planning, recording and stock for supplements. The planned day itself is a wellness DayEntry; see docs/WELLNESS.md.

Deliberately absent: suggested doses, interaction checks and advice on what to do about a missed entry."""
import datetime as dt
import hashlib
import json
from decimal import Decimal

from django.db import transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone

from wellness import services as wellness  # each imports the other; used only inside functions
from wellness.models import DayEntry

from . import units
from .models import Dose, Supplement

MODULE = "supplements"
HORIZON_DAYS = 35  # covers the Plan calendar
MAX_SUPPLEMENTS = 50
KEEP = "keep"  # stock on the form was left as shown
ONE_DAY = dt.timedelta(days=1)
SCHEDULE_FIELDS = ["name", "form", "strength", "strength_unit", "quantity", "instructions", "repeat", "weekdays", "every",
                   "start_date", "end_date", "slots"]  # a change in any of these replaces the planned entries


def snapshot(s):
    """Changes whenever anything about the product, its schedule or its directions does. Not the stock or what was recorded."""
    seen = [[f, str(getattr(s, f))] for f in (*SCHEDULE_FIELDS, "notes")]
    return hashlib.sha256(json.dumps(seen).encode()).hexdigest()


# ---- planning -------------------------------------------------------------------------------------------------------

def occurs(s, day):
    if day < s.start_date or (s.end_date and day > s.end_date):
        return False
    if s.repeat == "weekdays":
        return day.weekday() in s.weekdays
    if s.repeat == "interval":
        return (day - s.start_date).days % s.every == 0
    return s.repeat == "daily" or day == s.start_date


def _origin(s, day, slot):
    return f"supplement:{s.pk}:{day.isoformat()}:{slot}"


def _fill(s, through):
    """Add the entries after planned_through, up to `through`. The caller holds the lock on `s`."""
    if s.planned_through >= through:
        return
    first = s.planned_through + ONE_DAY
    days = [first + dt.timedelta(days=i) for i in range((through - first).days + 1)]
    wanted = {_origin(s, d, slot): (d, slot) for d in days if occurs(s, d) for slot in s.slots}
    have = set(DayEntry.objects.filter(user_id=s.user_id, module=MODULE, origin__in=wanted).values_list("origin", flat=True))
    new = DayEntry.objects.bulk_create([
        DayEntry(user_id=s.user_id, module=MODULE, date=d, time=None if slot in dict(units.LABELS) else dt.time.fromisoformat(slot),
                 title=s.name, origin=origin)
        for origin, (d, slot) in wanted.items() if origin not in have])
    Dose.objects.bulk_create([
        Dose(entry=e, supplement=s, slot=wanted[e.origin][1], form=s.form, strength=s.strength, strength_unit=s.strength_unit,
             quantity=s.quantity, instructions=s.instructions) for e in new])
    s.planned_through = through
    s.save(update_fields=["planned_through"])


def extend(user):
    """Keep every schedule planned up to the horizon. Safe to call on every page view and reminder run."""
    through = user.profile.today() + dt.timedelta(days=HORIZON_DAYS)
    due = Supplement.objects.filter(user=user, planned_through__lt=through)
    if not due.exists():
        return
    try:
        with transaction.atomic():
            wellness.require_on(user, MODULE)
            for s in due.select_for_update().order_by("pk"):
                _fill(s, through)
    except wellness.ModuleOff:  # turned off since the page started loading
        pass


def _clear(s, first=None):
    """Remove what is planned and not recorded, from `first` on, or all of it. Recorded entries are never touched."""
    # Lock before deleting, so an entry being recorded right now is either seen as recorded or waits for this.
    unrecorded = DayEntry.objects.select_for_update().filter(user_id=s.user_id, module=MODULE, status="planned",
                                                             origin__startswith=f"supplement:{s.pk}:")
    if first:
        unrecorded = unrecorded.filter(date__gte=first)
    DayEntry.objects.filter(pk__in=[e.pk for e in unrecorded]).delete()


def _plan_from(s, first, today):
    s.planned_through = first - ONE_DAY
    s.save(update_fields=["planned_through"])
    _fill(s, today + dt.timedelta(days=HORIZON_DAYS))


def _recorded_slots(s, day):
    return set(Dose.objects.filter(supplement=s, entry__date=day).exclude(entry__status="planned").values_list("slot", flat=True))


def _apply(s, data):
    data = dict(data)
    stock = data.pop("stock")
    form_changed = s.pk and data["form"] != s.form
    for k, v in data.items():
        setattr(s, k, v)
    if stock is None or (stock == KEEP and form_changed):  # a count of capsules says nothing about millilitres
        s.stock = s.stock_at = None
    elif stock != KEEP:  # a new count starts from now
        s.stock, s.stock_at = stock, timezone.now()


@transaction.atomic
def create(user, key, data):
    """Add a supplement and plan it from today. The same form sent twice returns the first one."""
    wellness.require_on(user, MODULE)  # also makes a second copy of the same form wait for the first
    old = Supplement.objects.filter(user=user, key=key).first()
    if old:
        return old
    today = user.profile.today()
    s = Supplement(user=user, key=key, planned_through=today - ONE_DAY)
    _apply(s, data)
    s.save()
    _fill(s, today + dt.timedelta(days=HORIZON_DAYS))
    return s


@transaction.atomic
def change(user, pk, data):
    """Save the supplement. Returns the first day the new schedule applies to, or None when the schedule is the same.
    Everything before that day, and everything recorded, stays as it was."""
    wellness.require_on(user, MODULE)
    s = Supplement.objects.select_for_update().get(pk=pk, user=user)
    replan = any(getattr(s, k) != data[k] for k in SCHEDULE_FIELDS)
    _apply(s, data)
    s.save()
    if not replan:
        return None
    today = user.profile.today()
    # Replacing the rest of a day that has something recorded or deleted could plan the same thing twice.
    first = today + ONE_DAY if s.deleted_on == today or _recorded_slots(s, today) else today
    _clear(s, first)
    _plan_from(s, first, today)
    return first


@transaction.atomic
def restore(user, data, stock_at=None, refill=False, today_too=True):
    """Import: add a supplement from a file and plan it from today, or from tomorrow when today already has it recorded."""
    wellness.require_on(user, MODULE)
    today = user.profile.today()
    s = Supplement(user=user, refill=refill, planned_through=today if not today_too else today - ONE_DAY)
    _apply(s, data)
    if s.stock is not None and stock_at:
        s.stock_at = min(stock_at, s.stock_at)
    s.save()
    _fill(s, today + dt.timedelta(days=HORIZON_DAYS))
    return s


@transaction.atomic
def retime(user, pk, slots):
    """Move a supplement to other times of the day: as many as it has now, so what is taken in a day stays the same.
    The one change to an existing supplement that an import or an AI draft can make, once the member approves it."""
    s = Supplement.objects.get(pk=pk, user=user)
    if len(slots) != len(s.slots) or len(set(slots)) != len(slots):
        raise ValueError("another number of times a day")
    return change(user, pk, {**{k: getattr(s, k) for k in SCHEDULE_FIELDS}, "slots": slots, "stock": KEEP})


@transaction.atomic
def remove(user, pk):
    """Delete the product and every entry with nothing recorded. What was recorded stays, with the details it was planned with."""
    wellness.require_on(user, MODULE)
    s = Supplement.objects.select_for_update().get(pk=pk, user=user)
    _clear(s)
    s.delete()


@transaction.atomic
def set_refill(user, pk, on):
    wellness.require_on(user, MODULE)
    s = Supplement.objects.select_for_update().get(pk=pk, user=user)
    s.refill = on
    s.save(update_fields=["refill"])


@transaction.atomic
def switched(user, on):
    """The module was turned on or off. Days while it is off are not planned, so they never show up as not logged."""
    today = user.profile.today()
    for s in Supplement.objects.select_for_update().filter(user=user).order_by("pk"):
        _clear(s, today)
        if on:
            # Off and on again brings back the rest of today, unless something was deleted today or was recorded under
            # an earlier schedule: then today could be planned twice.
            whole = s.deleted_on != today and _recorded_slots(s, today) <= set(s.slots)
            _plan_from(s, today if whole else today + ONE_DAY, today)


# ---- recording --------------------------------------------------------------------------------------------------------

def recorded(entry):
    """Called after an entry's status changed with one tap: taken means the planned quantity."""
    dose = Dose.objects.filter(entry=entry).first()
    if dose:
        dose.taken = dose.quantity if entry.status == "done" else None
        dose.save(update_fields=["taken"])


class Changed(Exception):
    """The entry was recorded, undone or skipped since the page was opened."""


@transaction.atomic
def log(user, pk, was, status, done_at=None, taken=None, note=""):
    """Record or correct what happened with one dose. `was` is the status the page showed, so a stale or repeated form
    changes nothing. What was planned is never touched."""
    wellness.require_on(user, MODULE)
    e = DayEntry.objects.select_for_update(of=("self",)).select_related("dose").get(pk=pk, user=user, dose__isnull=False)
    if e.status != was:
        raise Changed
    if status not in dict(DayEntry.STATUSES) or (status == "done") != (done_at is not None):
        raise ValueError(status)
    if status == "done" and (done_at > timezone.now() or e.date > user.profile.today() or (taken is not None and taken <= 0)):
        raise ValueError("not something that has happened")
    e.status, e.done_at, e.note = status, done_at, note
    e.save(update_fields=["status", "done_at", "note", "updated_at"])
    e.dose.taken = taken if status == "done" else None
    e.dose.save(update_fields=["taken"])
    return e


def entry_deleted(entry):
    """Called just before one entry is deleted. A deleted entry of today must not come back when the schedule changes. One added by hand has no dose and no schedule."""
    if hasattr(entry, "dose") and entry.date == entry.user.profile.today():
        Supplement.objects.filter(pk=entry.dose.supplement_id).update(deleted_on=entry.date)


# ---- what the pages show ------------------------------------------------------------------------------------------------

def stock_left(s):
    """What is left of the counted stock after the quantities recorded since, or None. Never an advice to buy or take."""
    if s.stock is None:
        return None
    since = s.doses.filter(entry__status="done", entry__done_at__gte=s.stock_at, form=s.form)
    sums = since.aggregate(used=Sum("taken"), unknown=Count("pk", filter=Q(taken__isnull=True)))
    used = sums["used"] or Decimal(0)
    left = max(s.stock - used, Decimal(0))
    days = (timezone.now() - s.stock_at) / ONE_DAY
    pace = round(float(left / used) * days) if used and days >= 7 else None  # too little recorded before a week
    return {"value": left, "left": units.amount(left, s.form), "counted": units.amount(s.stock, s.form), "since": s.stock_at.astimezone(s.user.profile.tz),
            "unknown": sums["unknown"], "days": pace}


def schedule_text(s, today):
    how = {"daily": "Every day", "interval": f"Every {s.every} days" if s.every != 1 else "Every day",
           "once": f"Once, on {s.start_date:%-d %b %Y}",
           "weekdays": ", ".join("Mon Tue Wed Thu Fri Sat Sun".split()[d] for d in sorted(s.weekdays))}[s.repeat]
    parts = [how, ", ".join(units.slot_text(x) for x in s.slots)]
    if s.repeat != "once" and s.start_date > today:
        parts.append(f"from {s.start_date:%-d %b %Y}")
    if s.end_date:
        parts.append(f"{'ended' if s.end_date < today else 'until'} {s.end_date:%-d %b %Y}")
    return " · ".join(parts)


def overview(user):
    today = user.profile.today()
    counts = {}
    rows = (DayEntry.objects.filter(user=user, dose__supplement__isnull=False, date__gt=today - dt.timedelta(days=30), date__lte=today)
            .values_list("dose__supplement", "status", "date"))
    for pk, status, day in rows:
        c = counts.setdefault(pk, {"taken": 0, "skipped": 0, "unlogged": 0})
        if status != "planned":
            c["taken" if status == "done" else "skipped"] += 1
        elif day < today:
            c["unlogged"] += 1
    return [{"pk": s.pk, "name": s.name, "amount": units.amount(s.quantity, s.form), "strength": units.strength(s.strength, s.strength_unit, s.form),
             "schedule": schedule_text(s, today), "instructions": s.instructions, "notes": s.notes, "counts": counts.get(s.pk),
             "stock": stock_left(s), "refill": s.refill}
            for s in Supplement.objects.filter(user=user).select_related("user__profile")]


def refills(user):
    """[{"name", "detail"}] the member put on their refill list. A shopping list may offer these."""
    return [{"name": s.name, "detail": units.strength(s.strength, s.strength_unit, s.form)}
            for s in Supplement.objects.filter(user=user, refill=True)]


# ---- the member's own data ------------------------------------------------------------------------------------------------

def count(user):
    return Supplement.objects.filter(user=user).count()


def delete_all(user):
    """Delete every product, also while the module is off. The caller deletes the entries."""
    mine = [s.pk for s in Supplement.objects.select_for_update().filter(user=user).order_by("pk")]
    Supplement.objects.filter(pk__in=mine).delete()
    return len(mine)


def export_rows(user):
    return [{"id": s.pk, "name": s.name, "form": s.form, "strength": units.number(s.strength) or None, "strength_unit": s.strength_unit or None,
             "quantity": units.number(s.quantity), "instructions": s.instructions or None, "notes": s.notes or None,
             "repeat": s.repeat, "weekdays": s.weekdays, "every_days": s.every, "start_date": s.start_date.isoformat(),
             "end_date": s.end_date.isoformat() if s.end_date else None, "times": s.slots,
             "stock": units.number(s.stock) or None, "stock_counted_at": s.stock_at.isoformat() if s.stock_at else None, "refill": s.refill}
            for s in Supplement.objects.filter(user=user)]


def dose_row(dose):
    return {"product": dose.supplement_id, "timing": dose.slot, "form": dose.form, "strength": units.number(dose.strength) or None, "strength_unit": dose.strength_unit or None,
            "planned_quantity": units.number(dose.quantity), "taken_quantity": units.number(dose.taken) or None,
            "instructions": dose.instructions or None}
