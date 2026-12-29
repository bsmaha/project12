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
from nutrition import services as meals
from training.views import app_view
from wellness import services as days
from wellness.views import OFF

from . import drive, services
from .forms import AHEAD, CheckInForm, DayForm, MealPhotoForm, PhotoForm, ScheduleForm
from .models import VIEWS, PhotoSchedule

NOT_DELETED = "Google Drive didn't confirm the deletion, so {} still listed here. Try again in a few minutes."
CONSENT_S = 15 * 60  # how long a member has to finish on Google's page


def photo_view(view, kinds=(services.MODULE,)):
    """A signed-in member with Progress photographs on, or one of `kinds`. Someone else's photo or check-in is a 404 further down."""
    @functools.wraps(view)
    @app_view()
    def wrapper(request, *args, **kwargs):
        if not set(kinds) & set(days.enabled(request.user)):
            return HttpResponseForbidden(OFF, content_type="text/plain")
        request.p12_drive = True  # these pages alone may talk to Google Drive (core.middleware)
        try:
            return view(request, *args, **kwargs)
        except days.ModuleOff:  # turned off somewhere else since the check above
            return HttpResponseForbidden(OFF, content_type="text/plain")
        except ObjectDoesNotExist:  # never theirs, or deleted somewhere else meanwhile
            raise Http404 from None
    return wrapper


def meal_photo_view(view):
    return photo_view(view, (services.MEALS,))


def drive_view(view):
    """The Drive connection, which both kinds of photos use."""
    return photo_view(view, tuple(services.MODELS))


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
        messages.error(request, form.errors["date"][0])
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
            messages.error(request, str(e))
        return redirect("photos:checkin", entry.pk)
    have = {p.view for p in shots}
    return render(request, "project12/app/photos/checkin.html", {
        "drive": services.connection(user), "entry": entry, "row": days.row(entry, user.profile, today), "shots": shots, "form": form,
        "missing": [v for v in VIEWS if v not in have], "later": entry.date > today})


@require_POST
@photo_view
def add(request, pk):
    return _add(request, services.check_ins(request.user), pk, PhotoForm(request.POST), services.add_photo, lambda p: f"{p.view} photo added.",
                "This check-in was deleted, so the photo wasn't added.")


@require_POST
@meal_photo_view
def add_to_meal(request, pk):
    return _add(request, meals.meals(request.user), pk, MealPhotoForm(request.POST), services.add_meal_photo, lambda p: "Photo added.",
                "This meal was deleted, so the photo wasn't added.")


def _add(request, entries, pk, form, record, said, gone):
    """Called by photos.js once the photo is in the member's Drive. Only `refused` says for certain that this
    request didn't record it. `leftover`: its file may still be in their Drive without a photo here. The member decides
    about that file; nothing deletes it, because another tab may be recording it at this moment."""
    def refuse(message, status=400, there=True):
        leftover = there and not services.recorded(request.user, request.POST.get("drive_id", ""))
        return JsonResponse({"error": message, "refused": True, "leftover": leftover}, status=status)

    try:
        get_object_or_404(entries, pk=pk)
        if not form.is_valid():
            return refuse("That photo can't be added. Try again.")
        photo = record(request.user, pk, **form.cleaned_data)
    except services.Refused as e:
        return refuse(str(e), there=not isinstance(e, services.NotThere))
    except (ObjectDoesNotExist, Http404):
        return refuse(gone, 404)
    except drive.Unavailable:
        return JsonResponse({"error": "Google Drive can't be reached right now, so the photo isn't added yet."}, status=502)
    messages.info(request, said(photo))
    return JsonResponse({"ok": True})


LOOK = " Google couldn't find {}, so {} may still be in the photo folder in your Google Drive. You can delete {} there."
PHOTO_REMOVED = {  # by what services says about the file
    services.GONE: "photo deleted.",
    services.NOT_FOUND: "photo removed here." + LOOK.format("its file", "it", "it"),
    services.NOT_CONNECTED: "photo removed here. Google Drive isn't connected, so the file is still in your Drive.",
}
SOME_LEFT = LOOK.format("every file", "some", "them")
CHECKIN_REMOVED = {
    services.GONE: "Check-in deleted, with its photos.",
    services.NOT_FOUND: "Check-in removed here." + SOME_LEFT,
    services.NOT_CONNECTED: "Check-in removed here. Google Drive isn't connected, so its photos are still in your Drive.",
}


@require_POST
@photo_view
def delete_checkin(request, pk):
    try:
        how = services.delete_check_in(request.user, pk)
    except services.PartlyDeleted as e:
        messages.error(request, f"Only {e.done} photo{'' if e.done == 1 else 's'} removed. " + NOT_DELETED.format(
            "the other one is" if e.left == 1 else f"the other {e.left} are") + (SOME_LEFT if e.how == services.NOT_FOUND else ""))
        return redirect("photos:checkin", pk)
    except services.Refused as e:
        messages.error(request, str(e))
        return redirect("photos:checkin", pk)
    except drive.Unavailable:
        messages.error(request, NOT_DELETED.format("the check-in is"))
        return redirect("photos:checkin", pk)
    messages.info(request, CHECKIN_REMOVED[how])
    return redirect("photos:journal")


@require_POST
@photo_view
def delete_photo(request, pk):
    try:
        photo, how = services.delete_photo(request.user, pk)
    except drive.Unavailable:
        messages.error(request, NOT_DELETED.format("the photo is"))
        return redirect("photos:checkin", get_object_or_404(services.photos(request.user), pk=pk).entry_id)
    messages.info(request, f"{photo.view} {PHOTO_REMOVED[how]}")
    return redirect("photos:checkin", photo.entry_id)


@require_POST
@meal_photo_view
def delete_meal_photo(request, pk):
    try:
        photo, how = services.delete_photo(request.user, pk, services.MEALS)
    except drive.Unavailable:
        messages.error(request, NOT_DELETED.format("the photo is"))
        return redirect("nutrition:meal", get_object_or_404(services.photos(request.user, services.MEALS), pk=pk).entry_id)
    messages.info(request, PHOTO_REMOVED[how][0].upper() + PHOTO_REMOVED[how][1:])
    return redirect("nutrition:meal", photo.entry_id)


# ---- Google Drive --------------------------------------------------------------------------------------------------------

def _back(request, to):
    """Where a member was when they went to connect or disconnect: a meal, the meal settings or their progress photos."""
    if str(to).isdecimal():
        return redirect("nutrition:meal", int(to))
    return redirect("photos:journal" if to != "meals" and services.MODULE in days.enabled(request.user) else "nutrition:preferences")


@require_POST
@drive_view
def drive_connect(request):
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    request.session["photo_drive"] = {"state": state, "verifier": verifier, "at": int(time.time()),
                                      "back": request.POST.get("back", "")[:18]}
    return redirect(drive.authorize_url(state, verifier))


@require_GET
@drive_view
def drive_callback(request):
    """Where Google sends the member back to. Only an answer to a consent this very session started is used, once."""
    asked = request.session.pop("photo_drive", None)
    if not asked or time.time() - asked["at"] > CONSENT_S or not secrets.compare_digest(request.GET.get("state", "").encode(), asked["state"].encode()):
        messages.error(request, "That took too long or was started somewhere else. Connect Google Drive again.")
    elif not request.GET.get("code"):
        messages.error(request, "Google Drive wasn't connected.")
    elif rate_limited("photo_drive", request.user.pk, 20, 3600):
        messages.error(request, "Too many attempts. Try again in an hour.")
    else:
        try:
            got, account_id, address = drive.exchange(request.GET["code"], asked["verifier"])
            drive.parting_words()
            services.connect(request.user, got, account_id, address)
            messages.info(request, "Google Drive connected.")
            if words := drive.parting_words():
                messages.info(request, f"About the Google account you used before: {words}")
        except services.Refused as e:
            messages.error(request, str(e))
        except drive.Unavailable:
            messages.error(request, "Google Drive wasn't connected. Try again, and allow access when Google asks.")
    return _back(request, (asked or {}).get("back", ""))


@require_POST
@drive_view
def drive_disconnect(request):
    try:
        services.disconnect(request.user)
        messages.info(request, "Google Drive disconnected. Your photos are still there.")
    except drive.Unavailable:
        messages.error(request, "Google didn't confirm that our access has ended, so Google Drive is still connected here. "
                               f"Try again in a few minutes. You can also end it at Google: {drive.BY_HAND[0].lower() + drive.BY_HAND[1:]}.")
    return _back(request, request.POST.get("back", ""))


@require_POST
@drive_view
def drive_token(request):
    """A short-lived token for photos.js, only ever for the signed-in member's own Drive. `folder`: also where to put a
    new photo of that kind (services.MODELS), which has to be on. `fresh`: the last one was refused. `key` says which connection it is for (services.add_photo)."""
    if rate_limited("photo_token", request.user.pk, 300, 3600):
        return JsonResponse({"error": "Too many requests. Try again in an hour."}, status=429)
    kind = request.POST.get("folder", "")
    if kind and (kind not in services.MODELS or kind not in days.enabled(request.user)):
        return JsonResponse({"error": "Those photos are turned off now. Load the page again."}, status=403)
    try:
        access, conn, folder = services.drive_access(request.user, bool(request.POST.get("fresh")), kind)
    except drive.NotConnected:
        return JsonResponse({"error": "Google Drive isn't connected any more, or was connected again. Load the page again."}, status=409)
    except drive.Unavailable:
        return JsonResponse({"error": "Google Drive can't be reached right now. Try again in a few minutes."}, status=502)
    response = JsonResponse({"ok": True, "token": access, "key": conn.key, **({"folder": folder} if folder else {})})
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
