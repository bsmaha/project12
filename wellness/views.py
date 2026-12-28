import datetime as dt
import functools

from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpResponseBadRequest, HttpResponseForbidden
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from training.stages import full_body_released
from training.views import app_view, calendar_days

from . import services
from .forms import EntryForm, RecordedForm
from .models import DayEntry
from .modules import MODULES

OFF = "That feature is off. Turn it on in Profile, under Optional features."


def entry_view(view):
    """Turns the services' answers into responses: someone else's or a deleted entry is a 404, a module that is off a 403."""
    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        try:
            return view(request, *args, **kwargs)
        except DayEntry.DoesNotExist:
            raise Http404
        except services.ModuleOff:
            return HttpResponseForbidden(OFF, content_type="text/plain")
    return wrapper


def _back_url(request, day):
    if day is None or day == request.user.profile.today():
        return reverse("today")
    return reverse("wellness:day", args=[day.isoformat()])


def _back_to(request, day):
    return redirect(_back_url(request, day))


def _day(value):
    try:
        day = dt.date.fromisoformat(value or "")
    except ValueError:
        return None
    return day if 2000 <= day.year <= 2100 else None


@app_view()
def features(request):
    user = request.user
    if request.method == "POST":
        before = set(services.enabled(user))
        replanned = user.profile.full_body and "strength" not in request.POST.getlist("modules")
        services.set_enabled(user, request.POST.getlist("modules"))
        if before - set(services.enabled(user)):
            messages.info(request, "Saved. What you turned off is hidden and sends no reminders. Its entries are kept: "
                                   "turn it back on to see them, or delete them under Your data." +
                          (" Your plan is back to pull-ups from today." if replanned else ""))
        elif "strength" in set(services.enabled(user)) - before:
            messages.info(request, "Saved. Your plan hasn't changed: choose it under Training, Full-body training." if full_body_released()
                          else "Saved. Full-body training isn't available yet, so your plan stays on pull-ups.")
        else:
            messages.info(request, "Saved.")
        return redirect("profile")
    return render(request, "project12/app/settings/features.html", {"modules": MODULES, "on": services.enabled(user)})


@app_view()
def day(request, day):
    """Everything on one day of the Plan calendar: the workout or rest, then the entries of the modules that are on."""
    date = _day(day)
    if date is None:
        raise Http404
    agenda = services.agenda(request.user, date)
    if agenda is None:
        return redirect("plan")
    training = calendar_days(request.user, date, date + dt.timedelta(days=1))[0]
    if training["url"].startswith("#"):
        training["url"] = ""
    return render(request, "project12/app/wellness/day.html", {
        "agenda": agenda, "training": training, "previous": date - dt.timedelta(days=1), "next": date + dt.timedelta(days=1)})


@app_view()
@entry_view
def add(request):
    profile = request.user.profile
    modules = services.day_modules(request.user)
    if not modules or (request.method == "POST" and request.POST.get("module") not in ["", None, *modules]):
        return HttpResponseForbidden(OFF, content_type="text/plain")
    form = EntryForm(profile, modules, request.POST or None,
                     initial={"module": modules[0], "date": _day(request.GET.get("date")) or profile.today()})
    if request.method == "POST" and form.is_valid():
        e = services.add(request.user, **form.cleaned_data)
        return _back_to(request, e.date)
    return render(request, "project12/app/wellness/entry.html", {"form": form, "back": _back_url(request, _day(str(form["date"].value())))})


@app_view()
@entry_view
def edit(request, pk):
    profile = request.user.profile
    with transaction.atomic():
        e = services.lock_entry(request.user, pk)
        if services.edit_url(e):
            return redirect(services.edit_url(e))
        if request.method == "POST":
            if request.POST.get("status") != e.status:  # recorded or undone somewhere else since this form was opened
                messages.info(request, "That entry changed in the meantime. Nothing was saved; check it and try again.")
                return redirect("wellness:edit", e.pk)
        if e.status == "planned":
            form = EntryForm(profile, [], request.POST or None, editing=True,
                             initial={"title": e.title, "date": e.date, "time": e.time, "note": e.note})
        else:
            at = e.done_at.astimezone(profile.tz) if e.done_at else None
            form = RecordedForm(profile, e, request.POST or None,
                                initial={"note": e.note, "done_date": at and at.date(), "done_time": at and at.time()})
        if request.method == "POST" and form.is_valid():
            for k, v in form.cleaned_data.items():
                if k not in ("done_date", "done_time"):
                    setattr(e, k, v)
            e.save()
            return _back_to(request, e.date)
    return render(request, "project12/app/wellness/entry.html", {
        "form": form, "entry": e, "row": services.row(e, profile, profile.today()), "back": _back_url(request, e.date)})


@require_POST
@app_view()
@entry_view
def record(request, pk):
    e = DayEntry.objects.get(pk=pk, user=request.user)
    try:
        services.record(request.user, pk, request.POST.get("status"))
    except ValueError:
        return HttpResponseBadRequest("Unknown status.")
    except services.Refused as err:
        messages.info(request, str(err))
    return _back_to(request, e.date)


@require_POST
@app_view()
@entry_view
def delete(request, pk):
    if DayEntry.objects.filter(pk=pk, user=request.user, module="photos").exists():  # deleted there, where its photos are shown
        return redirect("photos:checkin", pk)
    return _back_to(request, services.delete(request.user, pk))


@require_POST
@app_view()
def delete_stored(request):
    """Your data → delete a module's entries. Works for modules that are off."""
    codes = [c for c, _label, _n in services.stored(request.user) if c in request.POST.getlist("modules")]
    if request.POST.get("confirm") != "delete" or not codes:
        messages.info(request, "Nothing was deleted. Choose a feature and tick the box to confirm.")
    else:
        n = sum(services.delete_entries(request.user, c) for c in codes)
        messages.info(request, f"Deleted {n} saved {'item' if n == 1 else 'items'}.")
    return redirect("data:home")
