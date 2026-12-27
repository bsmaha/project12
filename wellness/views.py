import datetime as dt
import functools

from django.contrib import messages
from django.core.exceptions import ObjectDoesNotExist
from django.db import transaction
from django.http import Http404, HttpResponseBadRequest, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from training.views import app_view, calendar_days

from . import services
from .forms import EntryForm, RecordedForm
from .models import DayEntry
from .modules import MODULES

OFF = "That feature is off. Turn it on in Profile, under Optional features."


def writing_view(view):
    """An app view whose writes check again, inside their transaction, that the module is on and the row still exists."""
    @app_view()
    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        try:
            return view(request, *args, **kwargs)
        except services.ModuleOff:
            return HttpResponseForbidden(OFF, content_type="text/plain")
        except ObjectDoesNotExist as err:
            raise Http404 from err
    return wrapper


def _own(request, pk):
    """(entry, None) for the member's own entry in a module that is on, else (None, 403). Someone else's is a 404."""
    e = get_object_or_404(DayEntry, pk=pk, user=request.user)
    if e.module not in services.day_modules(request.user):
        return None, HttpResponseForbidden(OFF, content_type="text/plain")
    return e, None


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
        services.set_enabled(user, request.POST.getlist("modules"))
        if before - set(services.enabled(user)):
            messages.info(request, "Saved. What you turned off is hidden and sends no reminders. Its entries are kept: "
                                   "turn it back on to see them, or delete them under Your data.")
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


@writing_view
def add(request):
    profile = request.user.profile
    modules = services.day_modules(request.user)
    if not modules or (request.method == "POST" and request.POST.get("module") not in ["", None, *modules]):
        return HttpResponseForbidden(OFF, content_type="text/plain")
    form = EntryForm(profile, modules, request.POST or None,
                     initial={"module": modules[0], "date": _day(request.GET.get("date")) or profile.today()})
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            services.lock_on(request.user, form.cleaned_data["module"])
            e = DayEntry.objects.create(user=request.user, **form.cleaned_data)
        return _back_to(request, e.date)
    return render(request, "project12/app/wellness/entry.html", {"form": form, "back": _back_url(request, _day(str(form["date"].value())))})


@writing_view
def edit(request, pk):
    e, refused = _own(request, pk)
    if refused:
        return refused
    owner = services.edit_url(e)
    if owner:
        return redirect(owner)
    profile = request.user.profile
    with transaction.atomic():
        if request.method == "POST":
            services.lock_on(request.user, e.module)
            e = get_object_or_404(DayEntry.objects.select_for_update(), pk=pk, user=request.user)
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
@writing_view
def record(request, pk):
    e, refused = _own(request, pk)
    if refused:
        return refused
    status = request.POST.get("status")
    if status not in dict(DayEntry.STATUSES):
        return HttpResponseBadRequest("Unknown status.")
    try:
        services.record(request.user, e.pk, status)
    except services.Refused as err:
        messages.info(request, str(err))
    return _back_to(request, e.date)


@require_POST
@writing_view
def delete(request, pk):
    e, refused = _own(request, pk)
    if refused:
        return refused
    services.delete(request.user, e.pk)
    return _back_to(request, e.date)


@require_POST
@app_view()
def delete_stored(request):
    """Your data → delete a module's entries. Works for modules that are off."""
    codes = [c for c, _label, _n in services.stored(request.user) if c in request.POST.getlist("modules")]
    if request.POST.get("confirm") != "delete" or not codes:
        messages.info(request, "Nothing was deleted. Choose a feature and tick the box to confirm.")
    else:
        n = sum(services.delete_entries(request.user, c) for c in codes)
        messages.info(request, f"Deleted {n} {'entry' if n == 1 else 'entries'}.")
    return redirect("data:home")
