import datetime as dt
import functools
import uuid

from django.contrib import messages
from django.db import transaction
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from training.views import app_view
from wellness import services as wellness
from wellness.models import DayEntry
from wellness.views import OFF, _back_url

from . import services, units
from .forms import WEEKDAYS, LogForm, SupplementForm, initial
from .models import Supplement

HISTORY_DAYS = 60


def supplement_view(view):
    """A signed-in member's page, refused while their supplement module is off."""
    @app_view()
    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        if services.MODULE not in wellness.enabled(request.user):
            return HttpResponseForbidden(OFF, content_type="text/plain")
        return view(request, *args, **kwargs)
    return wrapper


@supplement_view
def home(request):
    rows = services.overview(request.user)
    return render(request, "project12/app/supplements/home.html", {
        "supplements": rows, "refills": [r for r in rows if r["refill"]], "full": len(rows) >= services.MAX_SUPPLEMENTS})


def _key(value):
    try:
        return uuid.UUID(value or "")
    except ValueError:
        return uuid.uuid4()


@supplement_view
def edit(request, pk=None):
    user = request.user
    today = user.profile.today()
    s = get_object_or_404(Supplement, pk=pk, user=user) if pk else None
    key = _key(request.POST.get("key"))
    start = initial(s, services.stock_left(s)) if s else {"repeat": "daily", "start_date": today}
    form = SupplementForm(today, request.POST or None, saved=s, initial=start)
    if request.method == "POST" and form.is_valid():
        data = form.supplement()
        if s:
            first = services.change(user, s.pk, data)
            when = {None: "Saved.", today: "Saved. The new schedule starts today. What you already recorded is unchanged."}.get(
                first, "Saved. You already recorded this today, so the new schedule starts tomorrow. Your log is unchanged.")
            messages.info(request, when)
        elif Supplement.objects.filter(user=user).count() >= services.MAX_SUPPLEMENTS:
            messages.info(request, f"You can keep up to {services.MAX_SUPPLEMENTS} supplements. Delete one you no longer take first.")
        else:
            services.create(user, key, data)
        return redirect("supplements:home")
    return render(request, "project12/app/supplements/edit.html", {
        "form": form, "supplement": s, "key": key, "weekday_choices": WEEKDAYS, "label_choices": units.LABELS,
        "days_on": [str(x) for x in form["weekdays"].value() or []], "labels_on": form["labels"].value() or [],
        "times": [form[t] for t in ("time_1", "time_2", "time_3")]})


@require_POST
@supplement_view
def refill(request, pk):
    s = get_object_or_404(Supplement, pk=pk, user=request.user)
    Supplement.objects.filter(pk=s.pk).update(refill=request.POST.get("refill") == "on")
    return redirect("supplements:home")


@require_POST
@supplement_view
def delete(request, pk):
    s = get_object_or_404(Supplement, pk=pk, user=request.user)
    services.remove(request.user, s.pk)
    messages.info(request, f"Deleted {s.name}. What you recorded stays in your history.")
    return redirect("supplements:home")


@supplement_view
def history(request):
    user = request.user
    today = user.profile.today()
    rows = [(e.date, wellness.row(e, user.profile, today))
            for e in wellness.entries(user, today - dt.timedelta(days=HISTORY_DAYS), today).filter(module=services.MODULE)]
    days = {}
    for date, r in rows:
        days.setdefault(date, []).append(r)
    return render(request, "project12/app/supplements/history.html", {
        "days": sorted(days.items(), reverse=True), "span": HISTORY_DAYS})


@supplement_view
def log(request, pk):
    """What happened with one planned dose: taken (when, how much), skipped, or not logged. The plan itself is not editable here."""
    user, profile = request.user, request.user.profile
    with transaction.atomic():
        e = get_object_or_404(DayEntry.objects.select_for_update(of=("self",)).select_related("dose"), pk=pk, user=user, dose__isnull=False)
        if request.method == "POST" and request.POST.get("was") != e.status:  # recorded or undone since this page was opened
            messages.info(request, "That entry changed in the meantime. Nothing was saved; check it and try again.")
            return redirect("supplements:log", e.pk)
        at = (e.done_at or timezone.now()).astimezone(profile.tz)
        form = LogForm(profile, e, request.POST or None, initial={
            "status": e.status if e.status != "planned" else "", "done_date": at.date(), "done_time": at.time(), "note": e.note,
            "taken": units.number(e.dose.taken if e.status == "done" else e.dose.quantity)})
        if request.method == "POST" and form.is_valid():
            d = form.cleaned_data
            e.status, e.done_at, e.note = d["status"], d["done_at"], d["note"]
            e.save(update_fields=["status", "done_at", "note", "updated_at"])
            e.dose.taken = d["taken"]
            e.dose.save(update_fields=["taken"])
            return redirect(_back_url(request, e.date))
    return render(request, "project12/app/supplements/log.html", {
        "form": form, "entry": e, "row": wellness.row(e, profile, profile.today()), "back": _back_url(request, e.date),
        "later": e.date > profile.today(), "unit": units.unit(e.dose.form, None)})
