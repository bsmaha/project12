"""Optional module settings and the entries they add to the existing Today and Plan pages.

Everything a member sees or gets emailed about goes through `day_modules`, so a module that is off disappears from
every page and reminder at once while its entries stay stored. Nothing here reads or writes workouts."""
import datetime as dt
from collections import Counter

from django.conf import settings
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from alcohol import services as alcohol
from measurements import services as measurements
from nutrition import hooks as nutrition
from supplements import services as supplements, units

from .errors import ModuleOff, Refused
from .models import DayEntry, ModuleSetting
from .modules import BY_CODE, CODES, DAY_CODES, MODULES, REMINDER_CODES

FIRST, LAST = dt.date(2000, 1, 1), dt.date(2100, 12, 31)  # the days that have a page


# ---- settings -----------------------------------------------------------------------------------------------------

def available():
    """Codes of the modules this server offers. One that isn't is off for everyone, whatever they chose before; their
    choice and entries stay stored, and they can still export and delete them."""
    offered = {"photos": settings.P12_PHOTOS, "meal_photos": settings.P12_PHOTOS, alcohol.MODULE: settings.P12_ALCOHOL}
    return [c for c in CODES if offered.get(c, True)]


def _usable(codes):
    """Without the ones that add to a module that isn't there too."""
    return [c for c in CODES if c in codes and (not BY_CODE[c].needs or BY_CODE[c].needs in codes)]


def enabled(user):
    """Codes of the modules this member has turned on and the server offers, in display order."""
    on = set(ModuleSetting.objects.filter(user=user, enabled=True).values_list("module", flat=True))
    return _usable([c for c in available() if c in on])


def day_modules(user):
    return [c for c in enabled(user) if c in DAY_CODES]


def remindable(user):
    """The modules that are on and can be counted in the daily email, for the member to choose from."""
    return [c for c in enabled(user) if c in REMINDER_CODES]


def reminder_modules(user):
    return list(ModuleSetting.objects.filter(user=user, enabled=True, reminders=True, module__in=set(REMINDER_CODES) & set(available()))
                .values_list("module", flat=True))


@transaction.atomic
def set_enabled(user, codes):
    """Turn on exactly `codes`. Turning a module off keeps its entries and clears its reminder choice, so turning it
    back on never restarts emails by itself."""
    from coach.hooks import feature_off
    on, codes = set(enabled(user)), _usable([c for c in available() if c in codes])
    for code in available():
        if (code in codes) != (code in on):
            ModuleSetting.objects.update_or_create(user=user, module=code, defaults={"enabled": code in codes, "reminders": False})
            if code == supplements.MODULE:
                supplements.switched(user, code in codes)
    if on - set(codes):
        feature_off(user, on - set(codes))
    if "strength" in on and "strength" not in codes:
        from training import planner
        planner.stop_full_body(user)


def require_on(user, code):
    """Every write to a module's data starts here, inside its transaction. The setting stays locked until the write
    commits, so turning the module off at the same moment waits for it or refuses it. Lock this before any entry."""
    if BY_CODE[code].needs:
        require_on(user, BY_CODE[code].needs)
    if code not in available() or not ModuleSetting.objects.select_for_update().filter(user=user, module=code, enabled=True).exists():
        raise ModuleOff(code)


def lock_settings(user, codes):
    """Keep these modules as they are, on or off, until the transaction ends. In the order set_enabled changes them."""
    for code in CODES:
        if code in codes:
            list(ModuleSetting.objects.select_for_update().filter(user=user, module=code))


@transaction.atomic
def set_reminders(user, codes):
    """Reminder choices for the modules that are on; others are left alone."""
    for s in ModuleSetting.objects.select_for_update().filter(user=user, enabled=True, module__in=REMINDER_CODES):
        if s.reminders != (s.module in codes):
            s.reminders = s.module in codes
            s.save(update_fields=["reminders", "updated_at"])


@transaction.atomic
def set_reminder(user, code, on):
    """One module's reminder choice, from its own page."""
    require_on(user, code)
    ModuleSetting.objects.filter(user=user, module=code).update(reminders=on, updated_at=timezone.now())


# ---- entries ------------------------------------------------------------------------------------------------------

def entries(user, start, end):
    """Entries of the modules that are on, from start to end inclusive: by day, then time, any-time ones last."""
    modules = day_modules(user)
    if supplements.MODULE in modules:
        supplements.extend(user)
    return DayEntry.objects.filter(user=user, module__in=modules, date__gte=start, date__lte=end).select_related("dose")


def lock_entry(user, pk):
    """The member's own entry, locked, with its module on. Call inside a transaction. Raises DayEntry.DoesNotExist for
    someone else's entry or one deleted meanwhile, and ModuleOff."""
    require_on(user, DayEntry.objects.values_list("module", flat=True).get(pk=pk, user=user))
    return DayEntry.objects.select_for_update().get(pk=pk, user=user)


def edit_url(e):
    """Where the module that owns an entry edits it, or "" when the short form does."""
    if e.module == "photos":
        return reverse("photos:checkin", args=[e.pk])
    if hasattr(e, "dose"):
        return reverse("supplements:log", args=[e.pk])
    return nutrition.edit_url(e) if e.module == "nutrition" else ""


@transaction.atomic
def add(user, module, happened=False, photo_key=None, **fields):
    """`happened`: the member says that this, on a day that has passed, was done. `photo_key`: a meal that a photo will be added to,
    named by the form it came from, so that sending it twice adds one."""
    if photo_key:
        from nutrition.services import add_meal
        e = add_meal(user, {**fields, "label": "Meal"}, form_key=photo_key)
    else:
        require_on(user, module)
        e = DayEntry.objects.create(user=user, module=module, **fields)
    if happened and e.status == "planned" and e.date < user.profile.today():
        e = record(user, e.pk, "done")
        at = e.time and local_moment(user.profile, e.date, e.time)
        if at:
            e.done_at = at
            e.save(update_fields=["done_at", "updated_at"])
    return e


@transaction.atomic
def delete(user, pk):
    e = lock_entry(user, pk)
    day = e.date
    if e.module == "nutrition":
        nutrition.delete(user, pk)  # refuses while it has photos: those are deleted first, on its own page
        return day
    if e.module == measurements.MODULE:
        measurements.entry_deleted(e)
    if e.module == supplements.MODULE:
        supplements.entry_deleted(e)
    e.delete()
    return day


@transaction.atomic
def record(user, pk, status):
    """Mark an entry done or skipped, or put it back to planned. Repeating a tap changes nothing, so a retry never
    moves the recorded time. Changing done to skipped (or back) goes through planned."""
    if status not in dict(DayEntry.STATUSES):
        raise ValueError(status)
    e = lock_entry(user, pk)
    if e.status == status:
        return e
    if status != "planned" and e.status != "planned":
        raise Refused(f"Already recorded as {e.get_status_display().lower()}. Undo it first to change it.")
    if status == "done" and e.date > user.profile.today():
        raise Refused("That's planned for a later day. Move it to today first, or mark it done on the day.")
    e.status = status
    e.done_at = timezone.now() if status == "done" else None
    e.save(update_fields=["status", "done_at", "updated_at"])
    if status == "planned" and e.module == "nutrition":
        nutrition.undone(e)
    if e.module == supplements.MODULE:
        supplements.recorded(e)
    return e


def local_moment(profile, day, time):
    """The moment a wall-clock time happened, or None when the clocks skipped it. A repeated time is its first pass."""
    moment = dt.datetime.combine(day, time, tzinfo=profile.tz)
    back = moment.astimezone(dt.UTC).astimezone(profile.tz)
    return moment if back.replace(tzinfo=None) == moment.replace(tzinfo=None) else None


# ---- what the pages show --------------------------------------------------------------------------------------------

def row(e, profile, today):
    """An entry as the templates read it. Missed is shown, never stored: the entry can still be recorded late."""
    module, dose = BY_CODE[e.module], getattr(e, "dose", None)
    status, label = e.status, e.get_status_display()
    if status == "planned" and e.date < today:
        status, label = "skipped", module.missed
    if e.done_at:
        at = e.done_at.astimezone(profile.tz)
        label = f"{module.done} {at:%H:%M}" if at.date() == e.date else f"{module.done} {at.day} {at:%b}, {at:%H:%M}"
    return {"pk": e.pk, "time": f"{e.time:%H:%M}" if e.time else units.short(dose.slot) if dose else "Any time",
            "title": e.title, "kind_label": e.kind_label, "done_label": module.done,
            "note": " · ".join(x for x in (dose.detail if dose else "", e.note) if x), "status": "completed" if status == "done" else status, "status_label": label,
            "open": e.status == "planned", "can_finish": e.date <= today,
            "takes_values": e.module == measurements.MODULE and e.origin != "",
            "url": reverse("wellness:edit", args=[e.pk])}


def day_url(user, day):
    """Today for today, the day page for any other day."""
    return reverse("today") if day == user.profile.today() else reverse("wellness:day", args=[day.isoformat()])


def day_nav(user, day):
    """What includes/_days.html shows: the day before and after, and any other day."""
    label, away = f"{day:%a} {day.day} {day:%b}" + (f" {day.year}" if day.year != user.profile.today().year else ""), (day - user.profile.today()).days
    near = {0: "Today", -1: "Yesterday", 1: "Tomorrow"}.get(away)
    return {"date": day, "label": f"{near}, {label}" if near else label, "pick": reverse("wellness:day_pick"),
            "previous": day_url(user, day - dt.timedelta(days=1)) if day > FIRST else "", "next": day_url(user, day + dt.timedelta(days=1)) if day < LAST else ""}


def links(user, day=None):
    """Each module's own page, for the modules that are on and have one. `day`: the past day a page is about, for those that show one."""
    on = enabled(user)
    own = {"nutrition": "nutrition:week_of", alcohol.MODULE: "alcohol:day"} if day else {}
    extra = [{"label": "Photo of a meal", "tile": "Photo of a meal", "icon": "camera", "url": reverse("nutrition:log")}] if "meal_photos" in on and not day else []
    return extra + [{"label": m.home_label, "tile": m.tile, "icon": m.icon,
                     "url": reverse(own[m.code], args=[day.isoformat()]) if m.code in own else reverse(m.home)} for m in (BY_CODE[c] for c in on) if m.home]


def agenda(user, day):
    """The day's entries for Today and the day page, or None when no module that has entries or a page for the day is on. Nothing the
    alcohol journal holds is in it, only the way there."""
    on = day_modules(user)
    if not on and alcohol.MODULE not in enabled(user):
        return None
    if "nutrition" in on:
        nutrition.prepare(user, day)
    profile = user.profile
    today = profile.today()
    found = list(entries(user, day, day))
    rows = [row(e, profile, today) for e in found]
    if "nutrition" in on:
        nutrition.describe(user, found, rows)
    return {"date": day, "days": day_nav(user, day), "rows": rows, "links": links(user, day if day < today else None), "can_add": bool(on)}


def calendar_notes(user, start, end):
    """{date: "3 more · 1 done"} for the Plan calendar, or None when no module that has entries is on."""
    on = day_modules(user)
    if not on:
        return None
    if "nutrition" in on:
        nutrition.prepare(user, end)
    counts = {}
    for day, status in entries(user, start, end).values_list("date", "status"):
        c = counts.setdefault(day, [0, 0])
        c[0] += 1
        c[1] += status == "done"
    return {day: f"{n} {'entry' if n == 1 else 'entries'}" + (f" · {done} done" if done else "")
            for day, (n, done) in counts.items()}


def planned_for_reminder(user, day):
    """How many still-open entries the daily email may count: only modules that are on with reminders on. The alcohol journal adds
    one while the day has no record, without saying so."""
    modules = reminder_modules(user)
    if "nutrition" in modules:
        nutrition.prepare(user, day)
    if supplements.MODULE in modules:
        supplements.extend(user)
    waiting = alcohol.due(user, day) if alcohol.MODULE in modules else 0
    return waiting + DayEntry.objects.filter(user=user, date=day, status="planned", module__in=modules).count()


# ---- the member's own data: works for modules that are off too ------------------------------------------------------

def stored(user):
    """[(code, label, count)] for every module with stored entries or other data of its own, on or off."""
    from photos import services as photos
    from training import loads
    found = Counter(DayEntry.objects.filter(user=user).values_list("module", flat=True))
    found["nutrition"] += nutrition.stored(user)
    found[supplements.MODULE] += supplements.count(user)
    found[measurements.MODULE] += measurements.stored_count(user)
    found[alcohol.MODULE] += alcohol.count(user)
    for kind in photos.MODELS:
        found[kind] += photos.stored(user, kind)
    found["strength"] += loads.count(user.profile.strength_gear)  # its own data is the list of weights
    return [(m.code, m.label, found[m.code]) for m in MODULES if found[m.code]]


@transaction.atomic
def delete_entries(user, code):
    """Delete a module's entries, on or off, and return how many. Takes the same lock as every write (require_on), so
    something being added to one of these entries is either saved first and deleted too, or refused."""
    if code not in BY_CODE:
        raise ValueError(code)
    lock_settings(user, {code, "nutrition", "meal_photos"} if code in ("nutrition", "meal_photos") else {code})
    from .exchange import forget_previews
    forget_previews(user=user)  # an import waiting for an answer can hold the same data
    from coach.hooks import feature_deleted
    feature_deleted(user, code)  # and so can an AI's draft or answer
    if code == "strength":
        from training import planner
        return planner.forget_gear(user)
    from photos import services as photos
    own = {supplements.MODULE: supplements.delete_all, measurements.MODULE: measurements.delete_all, "nutrition": nutrition.delete_all,
           "photos": photos.delete_all, alcohol.MODULE: alcohol.delete_all}
    n = own[code](user) if code in own else 0
    if code in ("nutrition", "meal_photos"):  # a meal's photos can't stay without the meal
        n += photos.delete_all(user, photos.MEALS)
    if code == "nutrition":
        feature_deleted(user, "meal_photos")
    return n + DayEntry.objects.filter(user=user, module=code).delete()[1].get(DayEntry._meta.label, 0)


def export_rows(user, modules=CODES):
    """The given modules' data, on or off. wellness.exchange reads the same shape back."""
    chosen = {s.module: s for s in ModuleSetting.objects.filter(user=user, module__in=modules)}
    own = {"nutrition": nutrition.export, supplements.MODULE: supplements.export_rows, measurements.MODULE: measurements.export_rows, alcohol.MODULE: alcohol.export_rows}
    return {"modules": [{"module": c, "enabled": c in chosen and chosen[c].enabled, "reminders": c in chosen and chosen[c].reminders}
                        for c in CODES if c in modules],
            "entries": [{"module": e.module, "date": e.date.isoformat(), "time": f"{e.time:%H:%M}" if e.time else None,
                         "title": e.title, "note": e.note or None, "status": e.status,
                         "done_at": e.done_at.isoformat() if e.done_at else None, "origin": e.origin or "manual",
                         **({"supplement": supplements.dose_row(e.dose)} if hasattr(e, "dose") else {}),
                         **({"meal": nutrition.meal_row(e.meal)} if hasattr(e, "meal") else {})}
                        for e in DayEntry.objects.filter(user=user, module__in=modules).select_related("dose", "meal")],
            **{c: rows(user) for c, rows in own.items() if c in modules}}
