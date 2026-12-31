"""The pages of the alcohol journal (#78, #79). Every view is a 403 while the feature is off, and never cached."""
import calendar
import datetime as dt
import functools
import uuid
from types import SimpleNamespace
from urllib.parse import urlencode

from django.contrib import messages
from django.core.exceptions import ObjectDoesNotExist
from django.db.models import Q
from django.http import Http404, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from coach import hooks
from supplements import units
from training.views import app_view
from wellness import services as wellness
from wellness.models import DayEntry
from wellness.views import OFF

from . import services
from .estimates import GRAMS_PER_DRINK, grams, tenths
from .forms import DrinkForm, EpisodeForm
from .models import AlcoholFreeDay, Episode, Favorite

WEEKS = 12
KINDS, UNITS, TAGS = dict(Episode.KINDS), dict(Episode.UNITS), dict(Episode.TAGS)


def module_view(view):
    @functools.wraps(view)
    @never_cache
    @app_view()
    def wrapper(request, *args, **kwargs):
        if services.MODULE not in wellness.enabled(request.user):
            return HttpResponseForbidden(OFF, content_type="text/plain")
        try:
            return view(request, *args, **kwargs)
        except wellness.ModuleOff:  # turned off while this was being saved
            return HttpResponseForbidden(OFF, content_type="text/plain")
        except ObjectDoesNotExist as e:  # someone else's, or deleted meanwhile
            raise Http404 from e
    return wrapper


# ---- what the templates read ------------------------------------------------------------------------------------------------

def _date(value):
    try:
        return dt.date.fromisoformat(value or "")
    except ValueError:
        return None


def _known_day(user, value):
    """A day this journal can have, or None."""
    date = _date(value)
    return date if date and services.EARLIEST <= date <= user.profile.today() else None


def _url(date, user):
    return reverse("alcohol:day_today") if date == user.profile.today() else reverse("alcohol:day", args=[date.isoformat()])


def _label(date, today):
    return ("Today, " if date == today else "") + f"{date:%a} {date.day} {date:%b}" + (f" {date.year}" if date.year != today.year else "")


def _amount(d):
    return None if d.amount is None else f"{units.number(d.amount)} {UNITS[d.unit]}"


def _strength(d):
    return None if d.abv is None else f"{units.number(d.abv)}%"


def _clock(e, moment):
    return moment.astimezone(services.tz(e))


def _row(e):
    start, end, g = _clock(e, e.started_at), e.finished_at and _clock(e, e.finished_at), grams(e)
    return {"pk": e.pk, "url": reverse("alcohol:edit", args=[e.pk]), "time": f"{start:%H:%M}" + (f"–{end:%H:%M}" if end else ""),
            "next_day": bool(end and end.date() > e.date), "kind_label": KINDS[e.kind], "name": e.name, "amount": _amount(e), "strength": _strength(e),
            "drinks": None if g is None else tenths(g / GRAMS_PER_DRINK), "notes": e.notes, "tags": [TAGS[t] for t in e.tags if t in TAGS], "in_meal": services.in_meal(e)}


def _favorites(user, date, current=None):
    return [{"pk": f.pk, "label": ", ".join(filter(None, [f.name or KINDS[f.kind], _amount(f)])), "current": f.pk == current,
             "url": f"{reverse('alcohol:add')}?{urlencode({'date': date.isoformat(), 'fav': f.pk})}"} for f in Favorite.objects.filter(user=user)]


def _shares(user, scope):
    return hooks.flag() and scope in hooks.feature_scopes(user)


def _shared_with(user):
    """[(who, whether they also get the notes)]: everyone who may see something of the journal now, by the member's own current choices."""
    return [("AI", _shares(user, "alcohol_notes:read"))] if _shares(user, "alcohol:read") else []


def _privacy(user, notes=False):
    """Who can see the journal now, or only its notes, in a sentence for the page."""
    shared = _shared_with(user)
    if notes:
        who = " and ".join(name for name, also in shared if also)
        return "Private unless you choose to share your notes. " + (f"Right now you share them with {who}." if who else "Right now you don't.")
    what = " and ".join(f"the summary{', notes and context' if also else ''} with {name}" for name, also in shared)
    return "This journal is private unless you choose to share it. " + (f"Right now you share {what}." if what else "Right now you don't share it with anyone.")


# ---- a day ----------------------------------------------------------------------------------------------------------------------

def _day_context(user, date):
    today = user.profile.today()
    found = services.day(user, date)
    declared = AlcoholFreeDay.objects.filter(user=user, date=date).values_list("declared_at", flat=True).first()
    return {"day": {"date": date, "label": _label(date, today), "is_today": date == today, "state": found["state"], "mark": found["mark"],
                    "declared_at": declared and declared.astimezone(user.profile.tz).replace(tzinfo=None), "totals": found["totals"].shown(services.with_energy(user))},
            "episodes": [_row(e) for e in found["episodes"]], "today": today, "energy": services.with_energy(user), "back": _url(date, user)}


@module_view
def day(request, date=None):
    user = request.user
    today = user.profile.today()
    at = today if date is None else _known_day(user, date)
    if at is None:
        raise Http404
    ctx = _day_context(user, at)
    return render(request, "project12/app/alcohol/day.html", {
        **ctx, "days": {"date": at, "label": ctx["day"]["label"], "max": today, "pick": reverse("alcohol:day_pick"),
                        "previous": _url(at - dt.timedelta(days=1), user) if at > services.EARLIEST else "", "next": _url(at + dt.timedelta(days=1), user) if at < today else ""},
        "favorites": _favorites(user, at), "full": len(ctx["episodes"]) >= services.MAX_PER_DAY, "privacy": _privacy(user)})


@module_view
def day_pick(request):
    return redirect(_url(_known_day(request.user, request.GET.get("date")) or request.user.profile.today(), request.user))


@require_POST
@module_view
def free(request):
    """Mark a day as no alcohol. A day with drinks first shows exactly what would go, and only a yes to that list deletes it."""
    user, date = request.user, _known_day(request.user, request.POST.get("date"))
    if date is None:
        raise Http404
    seen = request.POST.get("seen", "")
    try:
        services.declare_free(user, date, seen if request.POST.get("confirm") == "1" else None)
    except (services.NeedsConfirmation, services.Stale):
        ctx = _day_context(user, date)
        return render(request, "project12/app/alcohol/confirm_free.html", {**ctx, "changed": seen != ctx["day"]["mark"]})
    messages.info(request, "Saved.")
    return redirect(_url(date, user))


@require_POST
@module_view
def undo_free(request):
    date = _known_day(request.user, request.POST.get("date"))
    if date is None:
        raise Http404
    services.undo_free(request.user, date)
    return redirect(_url(date, request.user))


# ---- a drink --------------------------------------------------------------------------------------------------------------------

def _meals(user, date, episode):
    """What the form offers: the eaten meals around that day, and the one already chosen."""
    near = services.linkable(user, date).values("pk")
    found = DayEntry.objects.filter(Q(pk__in=near) | Q(pk=episode and episode.meal_id), user=user, module="nutrition").order_by("date", "time", "pk")
    return [{"pk": m.pk, "label": f"{m.date:%a} {m.date.day} {m.date:%b}: {m.title}"} for m in found]


def _form(user, *args, **kwargs):
    energy = services.with_energy(user)
    return EpisodeForm(user, *args, energy=energy, meals=DayEntry.objects.filter(user=user, module="nutrition") if energy else None, **kwargs)


def _show(request, form, date, episode=None, **extra):
    user = request.user
    return render(request, "project12/app/alcohol/episode.html", {
        "form": form, "episode": episode, "back": _url(date, user), "day_label": _label(date, user.profile.today()), "today": user.profile.today(),
        "energy": services.with_energy(user), "meals": _meals(user, date, episode), "privacy": _privacy(user, notes=True), **extra})


@module_view
def add(request):
    user = request.user
    date = _known_day(user, request.POST.get("date") or request.GET.get("date")) or user.profile.today()
    if request.method != "POST":
        initial = {"date": date, "unit": services.unit(user), "form_key": uuid.uuid4()}
        favorite = request.GET.get("fav", "")
        if favorite.isascii() and favorite.isdigit() and len(favorite) < 18:
            f = get_object_or_404(Favorite, pk=favorite, user=user)
            initial |= {x: getattr(f, x) for x in services.DRINK if getattr(f, x) not in (None, "")}
        return _show(request, _form(user, initial=initial), date, favorites=_favorites(user, date, current=favorite and int(favorite)
                                                                                      if favorite.isascii() and favorite.isdigit() else None))
    form = _form(user, request.POST)
    if form.is_valid():
        try:
            services.add(user, form.values(), form.cleaned_data["form_key"], form.replaces)
            messages.info(request, "Saved.")
            return redirect(_url(date, user))
        except services.NeedsConfirmation:
            return _show(request, form, date, problem="replace_free", replace_date=date)
        except services.Stale:
            return _show(request, form, date, problem="saved")
        except wellness.Refused as e:
            form.add_error(None, str(e))
    return _show(request, form, date, favorites=_favorites(user, date))


def _said(form):
    """{label: text} of what a form says, to compare two of them."""
    d = form.values()
    zone = SimpleNamespace(timezone=d["timezone"])
    drink = SimpleNamespace(**d)
    start, end = _clock(zone, d["started_at"]), d["finished_at"] and _clock(zone, d["finished_at"])
    out = {"Type": KINDS[d["kind"]], "Name": d["name"], "Amount": _amount(drink), "Strength": _strength(drink), "Day": f"{d['date']:%a} {d['date'].day} {d['date']:%b}",
           "Started": f"{start:%H:%M}", "Finished": end and f"{end:%H:%M}", "Notes": d["notes"], "Context": ", ".join(TAGS[t] for t in d["tags"]),
           "Energy": d["energy_kcal"] is not None and f"{d['energy_kcal']} kcal"}
    if "meal" in d:
        out["Counted in a meal"] = d["meal"].title if d["meal"] else None
    return out


def _mine(form, e):
    """What the member tried to save where it differs from the drink as it is now."""
    now = {f: getattr(e, f) for f in services.FIELDS}
    latest = SimpleNamespace(values=lambda: {**now, **({"meal": e.meal} if "meal" in form.fields else {})})
    was = _said(latest)
    return [{"label": k, "value": v or "Empty"} for k, v in _said(form).items() if (v or None) != (was[k] or None)]


@module_view
def edit(request, pk):
    user = request.user
    e = get_object_or_404(Episode.objects.select_related("meal"), pk=pk, user=user)
    if request.method != "POST":
        return _show(request, _form(user, episode=e), e.date, e)
    form = _form(user, request.POST, episode=e)
    if form.is_valid():
        try:
            saved = services.update(user, pk, form.cleaned_data["revision"], form.values(), form.replaces)
            messages.info(request, "Saved.")
            return redirect(_url(saved.date, user))
        except services.NeedsConfirmation:
            date = form.cleaned_data["date"]
            return _show(request, form, date, e, problem="replace_free", replace_date=date)
        except services.Stale:
            e = Episode.objects.select_related("meal").get(pk=pk, user=user)
            return _show(request, _form(user, episode=e), e.date, e, problem="changed", mine=_mine(form, e))
        except wellness.Refused as err:
            form.add_error(None, str(err))
    return _show(request, form, e.date, e)


@require_POST
@module_view
def delete(request, pk):
    revision = request.POST.get("revision", "")
    e = get_object_or_404(Episode, pk=pk, user=request.user)
    try:
        date = services.delete(request.user, pk, int(revision) if revision.isascii() and revision.isdigit() else None)
    except services.Stale as err:
        messages.error(request, str(err))
        return redirect("alcohol:edit", e.pk)
    messages.info(request, "Deleted.")
    return redirect(_url(date, request.user))


# ---- look back ----------------------------------------------------------------------------------------------------------------

def _week_label(start, end):
    first = f"{start.day}" if start.month == end.month else f"{start.day} {start:%b}" + (f" {start.year}" if start.year != end.year else "")
    return f"{first}–{end.day} {end:%b} {end.year}"


def _trend(user, today, kind):
    first = today - dt.timedelta(days=today.weekday() + 7 * (WEEKS - 1))
    rows = []
    for p in services.summary(user, first, today, "week", kind)["periods"]:
        t = p["totals"].shown()
        # A week of which nothing was recorded isn't a week of 0
        value = t["standard_drinks"] if t["episodes"] or p["days"][services.RECORDED] or p["days"][services.FREE] else None
        rows.append({"label": f"{p['start'].day} {p['start']:%b}", "value": value, "unknown": t["alcohol_unknown"]})
    top = max((r["value"] for r in rows if r["value"]), default=0)
    return {"rows": [{**r, "pct": round(r["value"] / top * 100) if top and r["value"] else 0} for r in rows]}


@module_view
def history(request):
    user, today = request.user, request.user.profile.today()
    by = "week" if request.GET.get("by") == "week" else "month"
    kind = request.GET.get("kind", "") if request.GET.get("kind") in KINDS else ""
    date = _known_day(user, request.GET.get("date")) or today
    if by == "week":
        start = date - dt.timedelta(days=date.weekday())
        end = start + dt.timedelta(days=6)
        label = _week_label(start, end)
    else:
        start = date.replace(day=1)
        end = date.replace(day=calendar.monthrange(date.year, date.month)[1])
        label = f"{date:%B %Y}"

    def url(at, by=by):
        return f"{reverse('alcohol:history')}?{urlencode({'by': by, 'date': at.isoformat(), **({'kind': kind} if kind else {})})}"
    found = services.summary(user, start, end, "day", kind)
    energy, states = services.with_energy(user), services.states(user, start, end)
    counts = {d: len(rows) for d, rows in services.history(user, start, end)}  # of every type, like the states
    totals = {p["start"]: p["totals"] for p in found["periods"]}

    def cell(d):
        return {"num": d.day, "label": f"{d:%a} {d.day} {d:%b}", "state": states.get(d, services.NOT_RECORDED), "n": counts.get(d, 0), "today": d == today, "outside": not start <= d <= end,
                "future": d > today, "url": _url(d, user), "totals": totals[d].shown() if d in totals else None}
    ctx = {"rows": [cell(start + dt.timedelta(days=n)) for n in range(7)]} if by == "week" else {
        "weeks": [[cell(d) for d in w] for w in calendar.Calendar().monthdatescalendar(date.year, date.month)]}
    return render(request, "project12/app/alcohol/history.html", {
        **ctx, "by": by, "kinds": Episode.KINDS, "kind": kind, "back": reverse("alcohol:day_today"),
        "period": {"label": label, "date": date, "prev_url": url(max(start - dt.timedelta(days=1), services.EARLIEST)),
                   "next_url": url(end + dt.timedelta(days=1)) if end < today else None, "week_url": url(date, "week"), "month_url": url(date, "month")},
        "counts": found["days"], "totals": found["totals"].shown(energy), "energy": energy, "trend": _trend(user, today, kind)})


# ---- settings and favorites ---------------------------------------------------------------------------------------------------

@module_view
def settings(request):
    user = request.user
    if request.method == "POST":
        try:
            services.set_unit(user, request.POST.get("unit", ""))
        except ValueError:
            messages.error(request, "Nothing was saved. Choose one of the units shown.")
        else:
            wellness.set_reminder(user, services.MODULE, request.POST.get("reminder") == "on")
            messages.info(request, "Saved.")
        return redirect("alcohol:settings")
    favorites = Favorite.objects.filter(user=user)
    return render(request, "project12/app/alcohol/settings.html", {
        "back": reverse("alcohol:day_today"), "reminder": services.MODULE in wellness.reminder_modules(user), "unit": services.unit(user),
        "favorites": [{"pk": f.pk, "label": ", ".join(filter(None, [f.name or KINDS[f.kind], _amount(f)])), "url": reverse("alcohol:favorite_edit", args=[f.pk]),
                       "detail": " · ".join(filter(None, [KINDS[f.kind], _amount(f), _strength(f)]))} for f in favorites],
        "full": len(favorites) >= services.MAX_FAVORITES, "ai_offered": hooks.flag(), "ai_on": _shares(user, "alcohol:read"), "ai_notes": _shares(user, "alcohol_notes:read"),
        "counts": {"episodes": Episode.objects.filter(user=user).count(), "free_days": AlcoholFreeDay.objects.filter(user=user).count()}})


@module_view
def favorite(request, pk=None):
    user = request.user
    f = get_object_or_404(Favorite, pk=pk, user=user) if pk else None
    initial = {x: getattr(f, x) for x in services.DRINK} if f else {"unit": services.unit(user)}
    form = DrinkForm(request.POST or None, initial=initial, energy=services.with_energy(user), saved=f)
    if request.method == "POST" and form.is_valid():
        try:
            if f:
                services.update_favorite(user, pk, form.drink())
            else:
                services.save_favorite(user, form.drink())
            messages.info(request, "Saved.")
            return redirect("alcohol:settings")
        except wellness.Refused as e:
            form.add_error(None, str(e))
    return render(request, "project12/app/alcohol/favorite.html", {"form": form, "favorite": f, "energy": services.with_energy(user)})


@require_POST
@module_view
def favorite_delete(request, pk):
    services.delete_favorite(request.user, pk)
    messages.info(request, "Deleted.")
    return redirect("alcohol:settings")
