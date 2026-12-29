"""Recording what was drunk and when, days without alcohol, and descriptive totals (#79). See docs/ALCOHOL.md.

A tracking tool only: nothing here sets a limit or a target, judges an amount, calls one safe or plans a drink. A day without a
record is unknown. It is never counted as alcohol-free, and deleting a day's last episode doesn't make it so.

Every write takes the module's lock first (wellness.services.require_on). It also puts one member's writes in a row, which is
what keeps a day from having both an alcohol-free mark and episodes, and a form sent twice from being saved twice."""
import datetime as dt
import hashlib
from collections import defaultdict
from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone

from wellness import services as wellness
from wellness.errors import Refused
from wellness.models import DayEntry

from .estimates import Totals
from .models import AlcoholFreeDay, Episode, Favorite, Preferences

MODULE = "alcohol"
MAX_PER_DAY = 24  # technical limits, not advice
MAX_FAVORITES = 30
LONGEST = dt.timedelta(hours=24)
EARLIEST = dt.date(2000, 1, 1)
DRINK = ("kind", "name", "amount", "unit", "abv", "energy_kcal")
FIELDS = (*DRINK, "date", "timezone", "started_at", "finished_at", "notes", "tags")
NOT_RECORDED, FREE, RECORDED = "not_recorded", "alcohol_free", "recorded"


class Stale(Refused):
    """The form was about a day or an episode that has changed since."""


class NeedsConfirmation(Refused):
    """It would take away something recorded, and the member hasn't said that it may."""


CHANGED = "This changed in the meantime. Nothing was saved; check it and try again."


def tz(episode):
    return ZoneInfo(episode.timezone)


# ---- one day --------------------------------------------------------------------------------------------------------

def _mark(episodes, free):
    said = f"{free}|" + ",".join(f"{e.pk}:{e.revision}" for e in sorted(episodes, key=lambda e: e.pk))
    return hashlib.sha256(said.encode()).hexdigest()[:32]


def day(user, date):
    """{date, state, episodes, totals, over, mark}. `over` is False for today, which can still change. `mark` names exactly this
    content: a form that takes something away sends it back, and is refused when the day is no longer what the page showed."""
    episodes = list(Episode.objects.filter(user=user, date=date).select_related("meal"))
    free = AlcoholFreeDay.objects.filter(user=user, date=date).exists()
    totals = Totals()
    for e in episodes:
        totals.add(e, in_meal(e))
    return {"date": date, "state": RECORDED if episodes else FREE if free else NOT_RECORDED, "episodes": episodes, "totals": totals,
            "over": date < user.profile.today(), "mark": _mark(episodes, free)}


def _day_ok(user, date):
    if not EARLIEST <= date <= user.profile.today():
        raise Refused("Choose today or an earlier day.")


@transaction.atomic
def declare_free(user, date, seen=None):
    """Mark a day alcohol-free. When it has episodes they are deleted, and only if `seen` is the mark of the day as it is now:
    the member was shown exactly these and confirmed it. Repeating it changes nothing."""
    wellness.require_on(user, MODULE)
    _day_ok(user, date)
    episodes = list(Episode.objects.filter(user=user, date=date))
    if episodes:
        if not seen:
            raise NeedsConfirmation("This day has alcohol recorded. Confirm that those entries can be deleted.")
        if seen != _mark(episodes, False):
            raise Stale(CHANGED)
        Episode.objects.filter(user=user, pk__in=[e.pk for e in episodes]).delete()
    return AlcoholFreeDay.objects.get_or_create(user=user, date=date)[0]


@transaction.atomic
def undo_free(user, date):
    """Back to nothing recorded. True if there was a mark."""
    wellness.require_on(user, MODULE)
    return AlcoholFreeDay.objects.filter(user=user, date=date).delete()[0] > 0


# ---- episodes -------------------------------------------------------------------------------------------------------

def problem(user, fields):
    """Why an episode can't be saved, or "". The form says the same beside its fields; this holds for every other caller too."""
    start, end, now = fields["started_at"], fields["finished_at"], timezone.now()
    if fields["date"] != start.astimezone(ZoneInfo(fields["timezone"])).date():
        return "The day isn't the day it started."
    if fields["date"] < EARLIEST or start > now or (end and end > now):
        return "That time hasn't happened yet, or is too long ago."
    if end and not start < end <= start + LONGEST:
        return "It has to finish after it started, within 24 hours."
    return ""


def _place(user, fields, replace_free, moving=None):
    """Make room on the day for an episode, new or moved there. Call with the module's lock held."""
    if why := problem(user, fields):
        raise Refused(why)
    others = Episode.objects.filter(user=user, date=fields["date"])
    if moving:
        others = others.exclude(pk=moving)
    if others.count() >= MAX_PER_DAY:
        raise Refused(f"A day holds at most {MAX_PER_DAY} entries.")
    free = AlcoholFreeDay.objects.filter(user=user, date=fields["date"])
    if free.exists():
        if not replace_free:
            raise NeedsConfirmation("This day is marked as alcohol-free. Confirm that this entry replaces that.")
        free.delete()


def _lock(user, fields):
    if fields.get("meal"):
        wellness.require_on(user, "nutrition")  # before this module: see wellness.services.set_enabled
    wellness.require_on(user, MODULE)


def _link(user, fields, current=None):
    """The meal a drink is already counted in: the member's own, eaten, within a day of it. One that was linked before may stay."""
    meal = fields.get("meal")
    if meal is None or meal.pk == current:
        return
    if not linkable(user, fields["date"]).filter(pk=meal.pk).exists():
        raise Refused("Choose a meal of yours from that day that you marked as done.")


def linkable(user, date):
    """Meals a drink of this day can be counted in. The next day's too, for a drink around midnight."""
    return DayEntry.objects.filter(user=user, module="nutrition", status="done", date__gte=date - dt.timedelta(days=1), date__lte=date + dt.timedelta(days=1))


@transaction.atomic
def add(user, fields, form_key, replace_free=False):
    """Record an episode. `form_key` names the form it came from: sent again unchanged it gives back the same episode, and sent
    again with something else it is refused, so that nothing typed is lost without a word."""
    _lock(user, fields)
    sent = Episode.objects.filter(user=user, form_key=form_key).first()
    if sent:
        if sent.revision == 1 and all(getattr(sent, f) == fields[f] for f in FIELDS) and sent.meal_id == getattr(fields.get("meal"), "pk", None):
            return sent
        raise Stale("This entry was already saved. Open it from its day to change it.")
    _link(user, fields)
    _place(user, fields, replace_free)
    return Episode.objects.create(user=user, form_key=form_key, meal=fields.get("meal"), **{f: fields[f] for f in FIELDS})


@transaction.atomic
def update(user, pk, revision, fields, replace_free=False):
    """Correct an episode, also its day. `revision` is the one the form showed. Without "meal" in `fields` the link stays."""
    _lock(user, fields)
    e = Episode.objects.select_for_update().get(pk=pk, user=user)
    if e.revision != revision:
        raise Stale(CHANGED)
    _link(user, fields, current=e.meal_id)
    _place(user, fields, replace_free, moving=pk)
    for f in FIELDS:
        setattr(e, f, fields[f])
    if "meal" in fields:
        e.meal = fields["meal"]
    e.revision += 1
    e.save()
    return e


@transaction.atomic
def delete(user, pk, revision):
    """Delete one episode and return its day. When it was the last one, nothing is recorded for that day any more."""
    wellness.require_on(user, MODULE)
    e = Episode.objects.select_for_update().get(pk=pk, user=user)
    if e.revision != revision:
        raise Stale(CHANGED)
    e.delete()
    return e.date


def unit(user):
    """The unit a new form starts with."""
    return Preferences.objects.filter(user=user).values_list("unit", flat=True).first() or "ml"


@transaction.atomic
def set_unit(user, value):
    if value not in dict(Episode.UNITS):
        raise ValueError(value)
    wellness.require_on(user, MODULE)
    Preferences.objects.update_or_create(user=user, defaults={"unit": value})


# ---- favorites ------------------------------------------------------------------------------------------------------

@transaction.atomic
def save_favorite(user, fields):
    """The favorite that says this: the one already there, or a new one."""
    wellness.require_on(user, MODULE)
    fields = {f: fields[f] for f in DRINK}
    same = Favorite.objects.filter(user=user, **fields).first()
    if same:
        return same
    if Favorite.objects.filter(user=user).count() >= MAX_FAVORITES:
        raise Refused(f"You can keep up to {MAX_FAVORITES} favorites. Remove one first.")
    return Favorite.objects.create(user=user, **fields)


@transaction.atomic
def update_favorite(user, pk, fields):
    wellness.require_on(user, MODULE)
    favorite = Favorite.objects.select_for_update().get(pk=pk, user=user)
    for f in DRINK:
        setattr(favorite, f, fields[f])
    favorite.save()
    return favorite


@transaction.atomic
def delete_favorite(user, pk):
    wellness.require_on(user, MODULE)
    Favorite.objects.get(pk=pk, user=user).delete()


# ---- history and totals ---------------------------------------------------------------------------------------------

def in_meal(e):
    """Its energy is counted in the meal it is linked to, for as long as that meal is recorded as eaten."""
    return e.meal is not None and e.meal.status == "done"


def with_energy(user):
    """Energy is part of nutrition: without that feature it isn't shown."""
    return "nutrition" in wellness.enabled(user)


def states(user, start, end):
    """{date: state} for the days in the range that have a record."""
    out = dict.fromkeys(AlcoholFreeDay.objects.filter(user=user, date__gte=start, date__lte=end).values_list("date", flat=True), FREE)
    return out | dict.fromkeys(Episode.objects.filter(user=user, date__gte=start, date__lte=end).values_list("date", flat=True), RECORDED)


def _period(date, by):
    return date if by == "day" else date - dt.timedelta(days=date.weekday()) if by == "week" else date.replace(day=1)


def summary(user, start, end, by="day", kind=""):
    """What was recorded from start to end, inclusive, and per day, week (from Monday) or month.

    `days` always counts every kind of drink. Today isn't over: it is counted once it has a drink, and until then `today` says
    what it has so far, so that it is neither an alcohol-free nor an unrecorded day yet. Later days aren't counted at all.
    `kind` narrows the totals to one type of drink. A week or month at an edge has only its days within the range."""
    today = user.profile.today()
    end = min(end, today)
    found = states(user, start, end)
    periods, totals = {}, Totals()
    for n in range((end - start).days + 1):
        date = start + dt.timedelta(days=n)
        p = periods.setdefault(_period(date, by), {"days": dict.fromkeys((RECORDED, FREE, NOT_RECORDED), 0), "totals": Totals()})
        state = found.get(date, NOT_RECORDED)
        if date < today or state == RECORDED:
            p["days"][state] += 1
    rows = Episode.objects.filter(user=user, date__gte=start, date__lte=end, **({"kind": kind} if kind else {})).select_related("meal")
    for e in rows:
        periods[_period(e.date, by)]["totals"].add(e, in_meal(e))
        totals.add(e, in_meal(e))
    return {"start": start, "end": end, "by": by, "kind": kind, "totals": totals,
            "days": {s: sum(p["days"][s] for p in periods.values()) for s in (RECORDED, FREE, NOT_RECORDED)},
            "today": found.get(today, NOT_RECORDED) if start <= today <= end else None,
            "periods": [{"start": p, **v} for p, v in sorted(periods.items())]}


def history(user, start, end, kind=""):
    """[(date, [episodes])], newest day first and each day from its first drink on."""
    days = defaultdict(list)
    for e in Episode.objects.filter(user=user, date__gte=start, date__lte=end, **({"kind": kind} if kind else {})):
        days[e.date].append(e)
    return sorted(days.items(), reverse=True)


def due(user, date):
    """1 while the day has no record, for the count in the daily email. The email never says what it is about."""
    return int(date not in states(user, date, date))


# ---- the member's own data (called by wellness.services and wellness.exchange) -----------------------------------------

def count(user):
    return sum(model.objects.filter(user=user).count() for model in (Episode, AlcoholFreeDay, Favorite))


@transaction.atomic
def delete_all(user):
    n = count(user)
    for model in (Episode, AlcoholFreeDay, Favorite, Preferences):
        model.objects.filter(user=user).delete()
    return n


def drink_row(d):
    def plain(value):
        return None if value is None else f"{value.normalize():f}"
    return {"type": d.kind, "name": d.name or None, "amount": plain(d.amount), "unit": d.unit, "abv_percent": plain(d.abv), "energy_kcal": d.energy_kcal}


def export_rows(user):
    return {"episodes": [{**drink_row(e), "date": e.date.isoformat(), "timezone": e.timezone, "started_at": e.started_at.astimezone(tz(e)).isoformat(),
                          "finished_at": e.finished_at.astimezone(tz(e)).isoformat() if e.finished_at else None,
                          "notes": e.notes or None, "context": e.tags, "counted_in_meal": in_meal(e)}
                         for e in Episode.objects.filter(user=user).select_related("meal")],
            "alcohol_free_days": [d.isoformat() for d in AlcoholFreeDay.objects.filter(user=user).values_list("date", flat=True)],
            "favorites": [drink_row(f) for f in Favorite.objects.filter(user=user)]}


@transaction.atomic
def restore(user, todo):
    """Import: rows from a file that the caller already checked and compared with the ones that are there."""
    wellness.require_on(user, MODULE)
    Episode.objects.bulk_create([Episode(user=user, **e) for e in todo["episodes"]])
    AlcoholFreeDay.objects.bulk_create([AlcoholFreeDay(user=user, date=d) for d in todo["free"]])
    Favorite.objects.bulk_create([Favorite(user=user, **f) for f in todo["favorites"]])
