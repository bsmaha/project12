"""Measurements and screening results, under Progress. Every view is a 403 while the feature is off."""
import datetime as dt
import functools

from django.contrib import messages
from django.core.exceptions import ObjectDoesNotExist
from django.http import Http404, HttpResponseBadRequest, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from training.views import app_view
from wellness import services as wellness
from wellness.models import DayEntry
from wellness.views import OFF

from . import catalog, services
from .charts import trend
from .forms import CadenceForm, CustomForm, RenameForm, ValuesForm
from .models import Cadence, CustomMeasure, Reading

RANGES = [("90", "3 months"), ("365", "1 year"), ("all", "All")]


def module_view(view):
    @functools.wraps(view)
    @app_view()
    def wrapper(request, *args, **kwargs):
        if services.MODULE not in wellness.enabled(request.user):
            return HttpResponseForbidden(OFF, content_type="text/plain")
        try:
            return view(request, *args, **kwargs)
        except wellness.ModuleOff:  # turned off while this was being saved
            return HttpResponseForbidden(OFF, content_type="text/plain")
        except ObjectDoesNotExist as e:  # deleted while this was being saved
            raise Http404 from e
    return wrapper


def _series_url(s):
    return reverse("measurements:series", args=[s.metric.code]) if s.metric else reverse("measurements:custom_series", args=[s.custom.pk])


def _custom(request, pk):
    return services.Series(custom=get_object_or_404(CustomMeasure, pk=pk, user=request.user))


def _of(reading):
    return services.Series(metric=catalog.BY_CODE.get(reading.metric), custom=reading.custom)


@module_view
def home(request):
    user = request.user
    today = user.profile.today()
    body, screening, empty = services.overview(user)
    for r in body + screening:
        r["url"] = _series_url(r["series"])
    cadences = [{"c": c, "next": services.next_date(c, today)} for c in Cadence.objects.filter(user=user)]
    return render(request, "project12/app/measurements/home.html", {
        "sections": [("Body measurements", body), ("Screening results", screening)],
        "empty": [{"label": s.label, "url": _series_url(s) if s.custom else ""} for s in empty],
        "groups": list(catalog.GROUPS.items())[1:], "cadences": cadences,
        "emails_on": services.MODULE in wellness.reminder_modules(user)})


def _show(request, s):
    """One series: chart, first and latest side by side, and every value with where it came from."""
    user = request.user
    key = s.metric.unit_key if s.metric else ""
    unit = services.display_units(user)[key] if s.metric else s.custom.unit
    points, hidden = services.timeline(user, s, unit)
    chosen = request.GET.get("range")
    if chosen not in dict(RANGES):
        chosen = "365"
        if points and points[-1]["date"] < user.profile.today() - dt.timedelta(days=365):
            chosen = "all"  # nothing in the last year: show what there is instead of an empty page
    shown = points
    if chosen != "all":
        since = user.profile.today() - dt.timedelta(days=int(chosen))
        shown = [p for p in points if p["date"] >= since]
    return render(request, "project12/app/measurements/series.html", {
        "s": s, "unit": unit, "unit_key": key, "units": s.units, "points": shown[::-1], "total": len(points), "hidden": hidden,
        "ranges": RANGES, "range": chosen, "chart": trend(shown, unit, s.paired),
        "compare": {"first": shown[0], "last": shown[-1], "change": services.change(shown[0], shown[-1])} if len(shown) > 1 else None,
        "add_url": reverse("measurements:add", args=[s.metric.group]) if s.metric else reverse("measurements:custom_add", args=[s.custom.pk])})


@module_view
def series(request, metric):
    if metric not in catalog.BY_CODE:
        raise Http404
    return _show(request, services.Series(metric=catalog.BY_CODE[metric]))


@module_view
def custom_series(request, pk):
    return _show(request, _custom(request, pk))


def _reminder(request):
    """The still planned reminder these values answer, if the form was opened from one."""
    pk = request.GET.get("entry", "")
    if not pk.isascii() or not pk.isdigit() or len(pk) > 18:
        return None
    return DayEntry.objects.filter(pk=pk, user=request.user, module=services.MODULE, status="planned",
                                   date__lte=request.user.profile.today()).first()


def _add(request, title, series_list, back):
    user = request.user
    entry = _reminder(request)
    kept = list(entry.readings.select_related("custom")) if entry else []  # left from before an undo
    done = {_of(r) for r in kept}
    form = ValuesForm(user.profile, [s for s in series_list if s not in done], services.display_units(user), request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            saved = services.save_new(user, form.values(), form.common(), entry and entry.pk)
        except wellness.Refused as err:
            form.add_error(None, str(err))  # what was typed stays on the page
        else:
            messages.info(request, "Saved.")
            if entry:
                return redirect(wellness.day_url(user, entry.date))
            return redirect(_series_url(_of(saved[0])) if len(saved) == 1 else reverse("measurements:home"))
    return render(request, "project12/app/measurements/values.html", {
        "title": title, "form": form, "entry": entry, "back": back,
        "kept": [{"label": _of(r).label, "text": services.value_text(r), "pk": r.pk} for r in kept]})


@module_view
def add(request, group):
    if group not in catalog.GROUPS:
        raise Http404
    found = [services.Series(metric=m) for m in catalog.METRICS if m.group == group]
    if group == catalog.BODY:
        found += [services.Series(custom=c) for c in CustomMeasure.objects.filter(user=request.user, screening=False)]
    return _add(request, catalog.GROUPS[group], found, reverse("measurements:home"))


@module_view
def custom_add(request, pk):
    s = _custom(request, pk)
    return _add(request, s.label, [s], _series_url(s))


@module_view
def add_for_entry(request, pk):
    """"Add values" on a reminder: opens the form its repeat was set up for."""
    entry = get_object_or_404(DayEntry, pk=pk, user=request.user, module=services.MODULE)
    group = services.group_of(entry) or catalog.BODY
    return redirect(f"{reverse('measurements:add', args=[group])}?entry={entry.pk}")


@module_view
def custom_new(request):
    form = CustomForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        found = services.add_custom(request.user, d["name"], d["unit"], bool(d["screening"]))
        return redirect("measurements:custom_add", found.pk)
    return render(request, "project12/app/measurements/custom.html", {"form": form})


@require_POST
@module_view
def custom_rename(request, pk):
    s = _custom(request, pk)
    form = RenameForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Not renamed. Use a name of up to 60 characters.")
    elif not services.rename_custom(request.user, pk, form.cleaned_data["name"]):
        messages.error(request, "Not renamed. You already have one with that name and unit.")
    return redirect(_series_url(s))


@require_POST
@module_view
def custom_remove(request, pk):
    s = _custom(request, pk)
    if not services.remove_custom(request.user, pk):
        messages.error(request, "It still has values. Delete them first.")
        return redirect(_series_url(s))
    return redirect("measurements:home")


@module_view
def edit(request, pk):
    reading = get_object_or_404(Reading.objects.select_related("custom"), pk=pk, user=request.user)
    s = _of(reading)
    from_day = "day" in request.GET  # opened from the page of its day, so back to it
    form = ValuesForm(request.user.profile, [s], services.display_units(request.user), request.POST or None, reading=reading)
    if request.method == "POST" and form.is_valid():
        try:
            services.update_reading(request.user, pk, {**form.values()[0], **form.common()})
        except wellness.Refused as err:
            form.add_error(None, str(err))
        else:
            messages.info(request, "Saved.")
            return redirect(wellness.day_url(request.user, form.cleaned_data["date"]) if from_day else _series_url(s))
    return render(request, "project12/app/measurements/values.html", {
        "title": f"Correct {s.label}", "form": form, "reading": reading,
        "back": wellness.day_url(request.user, reading.date) if from_day else _series_url(s)})


@require_POST
@module_view
def delete(request, pk):
    reading = get_object_or_404(Reading, pk=pk, user=request.user)
    s = _of(reading)
    services.delete_reading(request.user, pk)
    messages.info(request, "Deleted.")
    return redirect(_series_url(s))


@require_POST
@module_view
def units(request):
    """Change the unit shown. What was entered keeps its own unit."""
    s = catalog.BY_CODE.get(request.POST.get("metric"))
    try:
        services.set_display_unit(request.user, s.unit_key if s else "", request.POST.get("unit"))
    except ValueError:
        return HttpResponseBadRequest("Unknown unit.")
    return redirect("measurements:series", s.code)


@module_view
def cadence(request, pk=None):
    c = get_object_or_404(Cadence, pk=pk, user=request.user) if pk else Cadence(
        user=request.user, title="Body measurements", group=catalog.BODY, every=2, unit="weeks", start=request.user.profile.today())
    form = CadenceForm(request.POST or None, instance=c)
    if request.method == "POST" and form.is_valid():
        services.save_cadence(request.user, form.save(commit=False))
        messages.info(request, "Saved. The reminders are on Today and Plan.")
        return redirect("measurements:home")
    return render(request, "project12/app/measurements/cadence.html", {"form": form, "pk": pk})


@require_POST
@module_view
def cadence_delete(request, pk):
    services.delete_cadence(request.user, pk)
    messages.info(request, "Stopped. Upcoming reminders are gone; past ones are kept.")
    return redirect("measurements:home")
