import functools
import secrets
import time

from django.contrib import messages
from django.core.paginator import Paginator
from django.core.exceptions import ObjectDoesNotExist
from django.http import Http404, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from core.ratelimit import rate_limited
from training.views import app_view
from wellness import services as days
from wellness.views import OFF

from . import drive, services
from .forms import AHEAD, CheckInForm, DayForm, PhotoForm, ScheduleForm
from .models import VIEWS, PhotoSchedule

NO_GOOGLE = "Google Drive can't be reached right now. Nothing was changed. Try again in a few minutes."
CONSENT_S = 15 * 60  # how long a member has to finish on Google's page


def photo_view(view):
    """A signed-in member with Progress photographs on. Someone else's photo or check-in is a 404 further down."""
    @functools.wraps(view)
    @app_view()
    def wrapper(request, *args, **kwargs):
        if services.MODULE not in days.day_modules(request.user):
            return HttpResponseForbidden(OFF, content_type="text/plain")
        request.p12_drive = True  # these pages alone may talk to Google Drive (core.middleware)
        try:
            return view(request, *args, **kwargs)
        except days.ModuleOff:  # turned off somewhere else since the check above
            return HttpResponseForbidden(OFF, content_type="text/plain")
        except ObjectDoesNotExist:  # never theirs, or deleted somewhere else meanwhile
            raise Http404 from None
    return wrapper


def _sorted(entry):
    return sorted(entry.photos.all(), key=lambda p: services.view_order(p.view))


@photo_view
def journal(request):
    user = request.user
    today = user.profile.today()
    services.top_up(user)
    page = Paginator(services.journal(user), 20).get_page(request.GET.get("page"))
    for e in page:
        e.shots = _sorted(e)
    return render(request, "project12/app/photos/journal.html", {
        "page": page, "today": today, "schedule": PhotoSchedule.objects.filter(user=user).first(),
        "upcoming": services.check_ins(user).filter(status="planned", date__gt=today).order_by("date").first(),
        "drive": services.connection(user),
        "can_compare": services.check_ins(user).filter(photos__isnull=False).distinct().count() > 1})


@require_POST
@photo_view
def new(request):
    form = DayForm(request.user.profile.today(), request.POST)
    if not form.is_valid():
        messages.info(request, form.errors["date"][0])
        return redirect("photos:journal")
    return redirect("photos:checkin", services.open_day(request.user, form.cleaned_data["date"]).pk)


@photo_view
def checkin(request, pk):
    """One check-in: its photos, a place to add each missing view, and its day, name and note."""
    user = request.user
    services.top_up(user)
    entry = get_object_or_404(services.check_ins(user), pk=pk)
    shots = _sorted(entry)
    today = user.profile.today()
    happened = bool(shots) or entry.status == "done"
    form = CheckInForm(today, request.POST or None, latest=today if happened else today + AHEAD,
                       initial={"date": entry.date, "title": entry.title, "note": entry.note})
    if request.method == "POST" and form.is_valid():
        try:
            services.change(user, entry.pk, form.cleaned_data)
            messages.info(request, "Saved.")
        except services.Refused as e:  # recorded somewhere else since this page was opened
            messages.info(request, str(e))
        return redirect("photos:checkin", entry.pk)
    have = {p.view for p in shots}
    return render(request, "project12/app/photos/checkin.html", {
        "drive": services.connection(user), "entry": entry, "row": days.row(entry, user.profile, today), "shots": shots, "form": form,
        "missing": [v for v in VIEWS if v not in have], "later": entry.date > today})


@require_POST
@photo_view
def add(request, pk):
    """Called by photos.js once the photo is in the member's Drive. An error tells it to take the file away again."""
    get_object_or_404(services.check_ins(request.user), pk=pk)
    form = PhotoForm(request.POST)
    if not form.is_valid():
        return JsonResponse({"error": "That photo can't be added. Try again."}, status=400)
    try:
        photo = services.add_photo(request.user, pk, **form.cleaned_data)
    except services.Refused as e:
        return JsonResponse({"error": str(e)}, status=400)
    messages.info(request, f"{photo.view} photo added.")
    return JsonResponse({"ok": True})


STILL_THERE = " Google Drive isn't connected, so the file is still in your Drive."


@require_POST
@photo_view
def delete_checkin(request, pk):
    try:
        gone = services.delete_check_in(request.user, pk)
    except drive.Unavailable:
        messages.info(request, NO_GOOGLE)
        return redirect("photos:checkin", pk)
    messages.info(request, "Check-in deleted, with its photos." if gone else "Check-in deleted." + STILL_THERE.replace("the file is", "its photos are"))
    return redirect("photos:journal")


@require_POST
@photo_view
def delete_photo(request, pk):
    try:
        entry_pk, view, gone = services.delete_photo(request.user, pk)
    except drive.Unavailable:
        messages.info(request, NO_GOOGLE)
        return redirect("photos:checkin", get_object_or_404(services.photos(request.user), pk=pk).entry_id)
    messages.info(request, f"{view} photo deleted." + ("" if gone else STILL_THERE))
    return redirect("photos:checkin", entry_pk)


# ---- Google Drive --------------------------------------------------------------------------------------------------------

@require_POST
@photo_view
def drive_connect(request):
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    request.session["photo_drive"] = {"state": state, "verifier": verifier, "at": int(time.time())}
    return redirect(drive.authorize_url(state, verifier))


@require_GET
@photo_view
def drive_callback(request):
    """Where Google sends the member back to. Only an answer to a consent this very session started is used, once."""
    asked = request.session.pop("photo_drive", None)
    if not asked or time.time() - asked["at"] > CONSENT_S or not secrets.compare_digest(request.GET.get("state", "").encode(), asked["state"].encode()):
        messages.info(request, "That took too long or was started somewhere else. Connect Google Drive again.")
    elif not request.GET.get("code"):
        messages.info(request, "Google Drive wasn't connected.")
    elif rate_limited("photo_drive", request.user.pk, 20, 3600):
        messages.info(request, "Too many attempts. Try again in an hour.")
    else:
        try:
            got, account_id, address = drive.exchange(request.GET["code"], asked["verifier"])
            services.connect(request.user, got, account_id, address)
            messages.info(request, "Google Drive connected.")
        except services.Refused as e:
            messages.info(request, str(e))
        except drive.Unavailable:
            messages.info(request, "Google Drive wasn't connected. Try again, and allow access when Google asks.")
    return redirect("photos:journal")


@require_POST
@photo_view
def drive_disconnect(request):
    try:
        services.disconnect(request.user)
        messages.info(request, "Google Drive disconnected. Your photos are still there.")
    except drive.Unavailable:
        messages.info(request, NO_GOOGLE)
    return redirect("photos:journal")


@require_POST
@photo_view
def drive_token(request):
    """A short-lived token for photos.js, only ever for the signed-in member's own Drive. `folder`: also where to put a
    new photo. `fresh`: the last one was refused."""
    if rate_limited("photo_token", request.user.pk, 300, 3600):
        return JsonResponse({"error": "Too many requests. Try again in an hour."}, status=429)
    conn = services.connection(request.user)
    try:
        out = {"token": drive.token(conn, fresh=bool(request.POST.get("fresh")))}
        if request.POST.get("folder"):
            out["folder"] = drive.folder(conn, out["token"])
    except drive.NotConnected:
        return JsonResponse({"error": "Google Drive isn't connected any more. Go back to Progress photos to connect it."}, status=409)
    except drive.Unavailable:
        return JsonResponse({"error": "Google Drive can't be reached right now. Try again in a few minutes."}, status=502)
    response = JsonResponse(out)
    response["Cache-Control"] = "no-store, private"
    return response


@photo_view
def schedule(request):
    user = request.user
    current = PhotoSchedule.objects.filter(user=user).first()
    today = user.profile.today()
    form = ScheduleForm(today, request.POST or None, initial={
        "weeks": current.weeks if current else 4, "start": max(current.start, today) if current else today})
    if request.method == "POST" and form.is_valid():
        services.set_schedule(user, form.cleaned_data["weeks"], form.cleaned_data["start"])
        messages.info(request, "Saved." if form.cleaned_data["weeks"] else "Saved. Photo check-ins no longer repeat.")
        return redirect("photos:journal")
    return render(request, "project12/app/photos/schedule.html", {
        "form": form, "emails": services.MODULE in days.reminder_modules(user)})


@photo_view
def compare(request):
    g = request.GET
    return render(request, "project12/app/photos/compare.html", {
        "drive": services.connection(request.user), **services.comparison(request.user, g.get("view", ""), g.get("a", ""), g.get("b", ""))})
