import datetime as dt
import functools
import uuid

from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpResponseBadRequest, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from measurements import services as measurements
from training.models import ImportAudit
from training.stages import full_body_released
from training.views import app_view, calendar_days

from . import exchange, services
from .forms import EntryForm, RecordedForm
from .models import DayEntry
from .modules import BY_CODE, MODULES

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
    return reverse("today") if day is None else services.day_url(request.user, day)


def _back_to(request, day):
    return redirect(_back_url(request, day))


def _day(value):
    try:
        day = dt.date.fromisoformat(value or "")
    except ValueError:
        return None
    return day if services.FIRST <= day <= services.LAST else None


@app_view()
def features(request):
    user = request.user
    if request.method == "POST":
        before = set(services.enabled(user))
        replanned = user.profile.full_body and "strength" not in request.POST.getlist("modules")
        services.set_enabled(user, request.POST.getlist("modules"))
        after = set(services.enabled(user))
        if "meal_photos" in set(request.POST.getlist("modules")) - after and "meal_photos" in services.available():
            messages.info(request, "Meal photos are off, because they need Nutrition and meal planning.")
        choose = "strength" in after - before and full_body_released()  # on, but no plan changes until it is chosen and previewed
        if before - after:
            messages.info(request, "Saved. What you turned off is hidden and sends no reminders. Its entries are kept: "
                                   "turn it back on to see them, or delete them under Your data." +
                          (" Your plan is back to pull-ups from today." if replanned else ""))
        elif choose:
            messages.info(request, "Saved. Your plan hasn't changed yet: check your choices here, then review it.")
        elif "strength" in after - before:
            messages.info(request, "Saved. Full-body training isn't available yet, so your plan stays on pull-ups.")
        else:
            messages.info(request, "Saved.")
        return redirect(reverse("settings_full_body") + "?focus=full_body") if choose else redirect("profile")
    return render(request, "project12/app/settings/features.html", {"modules": [m for m in MODULES if m.code in services.available()], "on": services.enabled(user)})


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
        "agenda": agenda, "training": training, "later": date > request.user.profile.today(),
        "readings": measurements.on_day(request.user, date) if measurements.MODULE in services.enabled(request.user) else []})


@app_view()
def day_pick(request):
    return _back_to(request, _day(request.GET.get("date")))


@app_view()
@entry_view
def add(request):
    profile = request.user.profile
    modules = services.day_modules(request.user)
    if not modules or (request.method == "POST" and request.POST.get("module") not in ["", None, *modules]):
        return HttpResponseForbidden(OFF, content_type="text/plain")
    can_photo = "meal_photos" in services.enabled(request.user)
    photo = can_photo and "photo" in request.POST and request.POST.get("module") == "nutrition"
    form = EntryForm(profile, modules, request.POST or None, photo=photo,
                     initial={"module": modules[0], "date": _day(request.GET.get("date")) or profile.today(), "happened": True})
    try:
        key = uuid.UUID(request.POST.get("form_key", ""))
    except ValueError:
        key = uuid.uuid4()
    if request.method == "POST" and form.is_valid():
        e = services.add(request.user, **form.cleaned_data, photo_key=key if photo else None)
        return redirect(reverse("nutrition:meal", args=[e.pk]) + "#p12-photos") if photo else _back_to(request, e.date)
    day = _day(str(form["date"].value()))
    return render(request, "project12/app/wellness/entry.html", {
        "form": form, "back": _back_url(request, day), "today": profile.today(), "past": day is not None and day < profile.today(),
        "can_photo": can_photo, "form_key": key})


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
                messages.error(request, "That entry changed in the meantime. Nothing was saved; check it and try again.")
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
        messages.error(request, str(err))
    return _back_to(request, e.date)


@require_POST
@app_view()
@entry_view
def delete(request, pk):
    if DayEntry.objects.filter(pk=pk, user=request.user, module="photos").exists():  # deleted there, where its photos are shown
        return redirect("photos:checkin", pk)
    try:
        return _back_to(request, services.delete(request.user, pk))
    except services.Refused as err:  # a meal with photos: its own page deletes those too
        messages.error(request, str(err))
        return redirect("nutrition:meal", pk)


@require_POST
@app_view()
def delete_stored(request):
    """Your data → delete a module's entries. Works for modules that are off."""
    codes = [c for c, _label, _n in services.stored(request.user) if c in request.POST.getlist("modules")]
    if request.POST.get("confirm") != "delete" or not codes:
        messages.error(request, "Nothing was deleted. Choose a feature and tick the box to confirm.")
    else:
        from photos.drive import parting_words
        parting_words()
        n = sum(services.delete_entries(request.user, c) for c in codes)
        messages.info(request, f"Deleted {n} saved {'item' if n == 1 else 'items'}. {parting_words()}".strip())
    return redirect("data:home")


# ---- import (#27): the preview and the member's approval. The upload is on the same form as a plan revision ----------------

@app_view()
def import_preview(request, token):
    audit = get_object_or_404(ImportAudit, token=token, user=request.user, kind="wellness")
    if audit.status != "previewed":
        return redirect("data:home")
    result = exchange.check(request.user, audit.payload)  # again: something may have changed since the upload
    return render(request, "project12/app/wellness/import_preview.html", {
        "audit": audit, "result": result, "rationale": audit.payload.get("rationale", ""), "settings_code": exchange.SETTINGS,
        "can_apply": not result.errors and any(s.rows and not s.off for s in result.sections)})


@require_POST
@app_view()
def import_apply(request, token):
    get_object_or_404(ImportAudit, token=token, user=request.user, kind="wellness")
    chosen = set(request.POST.getlist("sections"))
    if not chosen:
        messages.error(request, "Nothing was imported. Tick at least one part.")
        return redirect("data:optional_preview", token)
    try:
        audit, settings = exchange.apply(request.user, token, chosen, request.POST.get("digest"))
    except exchange.Changed:
        messages.error(request, "Something changed since this preview, so nothing was imported. This is what it would do now.")
        return redirect("data:optional_preview", token)
    if audit.summary:
        messages.info(request, f"Imported: {summary_text(audit.summary)}.")
    if settings:
        from training.settings_views import propose
        return propose(request, settings, "Imported equipment and goals")
    return redirect("data:home")


def summary_text(summary):
    """"Nutrition and meal planning: 12 added, 2 removed; ..." for the message and the list of recent imports."""
    return "; ".join(f"{BY_CODE[code].label}: " + ", ".join(f"{n} {kind}" for kind, n in counts.items()) for code, counts in summary.items())


def import_schema(request):
    return JsonResponse(exchange.schema(), json_dumps_params={"indent": 2})
