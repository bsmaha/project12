"""Website side of the companion: pair a phone, see and disconnect devices, view imported nights, delete the data."""
from django.contrib import messages
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from training.views import app_view

from . import downloads, services
from .models import Device, HealthPreferences

CATEGORY_LABELS = {"sleep": "Sleep", "resting_hr": "Resting heart rate", "hrv": "Heart rate variability (HRV)",
                   "weight": "Body weight", "steps": "Daily steps", "heart_rate": "Daily heart rate (average, min, max)",
                   "exercise": "Workouts from other apps"}


def _choices(user):
    p = services.preferences_dict(user)
    return {"categories": [{"key": k, "label": CATEGORY_LABELS[k], "read": k in p["read"], "ai": k in p["ai"]}
                           for k in HealthPreferences.READ], "write_workouts": p["write_workouts"]}


@app_view()
def overview(request):
    user = request.user
    nights, preferred = services.nightly(user)
    return render(request, "project12/app/health/overview.html", {
        "devices": Device.objects.filter(user=user, revoked_at__isnull=True),
        "nights": nights, "preferred": preferred, "has_data": user.health_samples.exists(), **_choices(user),
        "code": request.session.pop("p12_pair_code", None), "code_minutes": services.CODE_MINUTES,
        "companion": downloads.current()})


@app_view()
def download_companion(request):
    """The current companion APK, same origin, as an attachment. 404 when none is published (the page says so)."""
    release = downloads.current()
    if release is None:
        raise Http404("The Android companion isn't available for download right now.")
    response = FileResponse(release["path"].open("rb"), as_attachment=True, filename=release["file"],
                            content_type=downloads.APK_MIME)
    response["Cache-Control"] = "private, no-cache"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@require_POST
@app_view()
def preferences(request):
    """The website's per-category choices. Unticked = off. Turning reading off keeps what was already imported."""
    keys = HealthPreferences.READ
    services.set_preferences(request.user, read=[k for k in keys if request.POST.get(f"read_{k}")],
                             ai=[k for k in keys if request.POST.get(f"ai_{k}")],
                             write_workouts=bool(request.POST.get("write_workouts")))
    messages.info(request, "Saved. The phone picks this up at its next sync.")
    return redirect("health:overview")


@require_POST
@app_view()
def new_code(request):
    request.session["p12_pair_code"] = services.new_pairing_code(request.user)
    return redirect("health:overview")


@require_POST
@app_view()
def disconnect(request, pk):
    services.revoke(get_object_or_404(Device, pk=pk, user=request.user))
    messages.info(request, "Disconnected. The phone can no longer send data. Data it already sent is kept until you delete it.")
    return redirect("health:overview")


@require_POST
@app_view()
def delete_data(request):
    if request.POST.get("confirm") != "delete":
        messages.error(request, "Nothing deleted: tick the box to confirm.")
        return redirect("health:overview")
    n = services.delete_all(request.user)
    messages.info(request, f"Deleted {n} imported record{'s' if n != 1 else ''}.")
    return redirect("health:overview")


def _steps_label(v):
    """Axis label short enough for the 28px gutter: 950, 9.6k, 12k."""
    if v >= 10000:
        return f"{v / 1000:.0f}k"
    return f"{v / 1000:.1f}k".replace(".0k", "k") if v >= 1000 else f"{round(v)}"


@app_view()
def insights(request):
    """Recovery: sleep, resting heart rate and training on one 14-day axis. Works without AI (needs a phone)."""
    import datetime as dt

    from coach import hooks

    from .charts import recovery_charts, series_chart, training_by_day
    user = request.user
    devices = Device.objects.filter(user=user, revoked_at__isnull=True)
    if not devices.exists() and not user.health_samples.exists():
        return render(request, "project12/app/health/insights.html", {"connected": False})
    nights, preferred = services.nightly(user, days=14)
    nights = list(reversed(nights))  # oldest first
    start = nights[0]["date"]
    sleep = [None if n["sleep_minutes"] is None else round(n["sleep_minutes"] / 60, 2) for n in nights]
    rhr = [n["resting_hr"] for n in nights]
    geo = recovery_charts(start, sleep, rhr, training_by_day(user, start, 14))
    extra = [("hrv_ms", "Heart rate variability", "ms, RMSSD", "line", lambda v: f"{v:g}"),
             ("weight_kg", "Body weight", "kg", "line", lambda v: f"{v:.1f}"),
             ("steps", "Steps", "per day", "bars", _steps_label)]
    for key, title, unit, kind, fmt in extra:
        values = [n[key] for n in nights]
        if any(v is not None for v in values):  # a chart only for what this member actually syncs
            geo["charts"].insert(-1, series_chart(start, values, title, unit, kind, fmt))
    for d, n in zip(geo["days"], nights, strict=True):
        bits = []
        if n["hrv_ms"] is not None:
            bits.append(f"HRV {n['hrv_ms']:g} ms")
        if n["steps"] is not None:
            bits.append(f"{n['steps']:,} steps")
        if n["weight_kg"] is not None:
            bits.append(f"{n['weight_kg']:.1f} kg")
        if n["heart_rate"]:
            bits.append(f"HR {n['heart_rate']['avg']} avg ({n['heart_rate']['min']}–{n['heart_rate']['max']})")
        bits += [f"{w['type']} {w['minutes']} min" for w in n["workouts"]]
        d["extra_text"] = " · ".join(bits)
    end = start + dt.timedelta(days=13)
    last = devices.order_by("-last_sync_at").values_list("last_sync_at", flat=True).first()
    return render(request, "project12/app/health/insights.html", {
        "connected": True, "range_label": f"{start:%a} {start.day} {start:%b} – {end:%a} {end.day} {end:%b}",
        "sources": preferred, "last_sync_at": last, **geo,
        "coach_url": hooks.coach_url_with_question(user, "How do sleep and workout performance compare?")})
