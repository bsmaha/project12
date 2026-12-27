import functools

from django.contrib import messages
from django.core.paginator import Paginator
from django.core.exceptions import ObjectDoesNotExist
from django.http import FileResponse, Http404, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from core.ratelimit import rate_limited
from training.views import app_view
from wellness import services as days
from wellness.views import OFF

from . import services, storage
from .forms import AHEAD, CheckInForm, DayForm, ScheduleForm
from .models import VIEWS, PhotoSchedule


def photo_view(view):
    """A signed-in member with Progress photographs on. Someone else's photo or check-in is a 404 further down."""
    @functools.wraps(view)
    @app_view()
    def wrapper(request, *args, **kwargs):
        if services.MODULE not in days.day_modules(request.user):
            return HttpResponseForbidden(OFF, content_type="text/plain")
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
        "entry": entry, "row": days.row(entry, user.profile, today), "shots": shots, "form": form,
        "missing": [v for v in VIEWS if v not in have], "later": entry.date > today})


@require_POST
@photo_view
def add(request, pk):
    get_object_or_404(services.check_ins(request.user), pk=pk)
    upload = next(iter(request.FILES.getlist("photo")), None)
    if getattr(request, "p12_upload_too_large", False):
        messages.info(request, "That photo is larger than 12 MB. Choose a smaller one.")
    elif upload is None:
        messages.info(request, "Choose a photo first.")
    elif rate_limited("photo", request.user.pk, 120, 3600):
        messages.info(request, "That's a lot of photos in one hour. Try again a little later.")
    else:
        try:
            photo = services.add_photo(request.user, pk, request.POST.get("view", ""), upload)
            messages.info(request, f"{photo.view} photo added.")
        except services.Refused as e:
            messages.info(request, str(e))
    return redirect("photos:checkin", pk)


@require_POST
@photo_view
def delete_checkin(request, pk):
    services.delete_check_in(request.user, pk)
    messages.info(request, "Check-in deleted, with its photos.")
    return redirect("photos:journal")


@require_POST
@photo_view
def delete_photo(request, pk):
    entry_pk, view = services.delete_photo(request.user, pk)
    messages.info(request, f"{view} photo deleted.")
    return redirect("photos:checkin", entry_pk)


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
    return render(request, "project12/app/photos/compare.html",
                  services.comparison(request.user, g.get("view", ""), g.get("a", ""), g.get("b", "")))


@require_GET
@photo_view
def image(request, pk, kind="full"):
    photo = get_object_or_404(services.photos(request.user), pk=pk)
    try:
        f = open(storage.path(photo.pk, kind), "rb")
    except FileNotFoundError:
        raise Http404 from None
    response = FileResponse(f, content_type="image/jpeg", filename="photo.jpg")
    # NoStorePrivateMiddleware sets this on every signed-in page too; a photo must not depend on it.
    response["Cache-Control"] = "no-store, private"
    response["Cross-Origin-Resource-Policy"] = "same-origin"
    return response


@require_GET
@app_view()
def export(request, part):
    """Your data → download photos. Its own explicit button, and it works while the module is off."""
    f = services.export_zip(request.user, part) if part else None
    if f is None:
        raise Http404
    return FileResponse(f, as_attachment=True, filename=f"project12-photos-{part}.zip", content_type="application/zip")
