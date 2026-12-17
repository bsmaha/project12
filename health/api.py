"""Companion endpoints under /api/v1/. Authenticated by the device bearer token only (no session, so no CSRF):
a device token can pair, send samples, read and set what is exchanged, fetch the member's workouts to write to Health
Connect, read its own sync status and disconnect itself. Nothing else."""
import functools
import hashlib
import json

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from core.ratelimit import client_ip, rate_limited
from django.db.models import Count

from training.api import error

from . import services
from .models import HealthSample

MAX_BODY = 512 * 1024


def account_ref(user):
    """Opaque per-account id for the phone, so what it wrote for one account is never mixed with another's."""
    return hashlib.sha256(f"{settings.SECRET_KEY}:health-account:{user.pk}".encode()).hexdigest()[:24]


def _json_body(request):
    if len(request.body) > MAX_BODY:
        raise services.Invalid("Request too large.")
    try:
        return json.loads(request.body or b"{}")
    except (ValueError, UnicodeDecodeError) as e:
        raise services.Invalid("Body must be JSON.") from e


def device_view(view):
    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        auth = request.headers.get("Authorization", "")
        device = services.device_for_token(auth[7:].strip()) if auth.startswith("Bearer ") else None
        if device is None:
            resp = error("unauthenticated", "Pair this device again on the website.", 401)
            resp["WWW-Authenticate"] = 'Bearer realm="project12"'
            return resp
        if rate_limited("device", device.pk, 120, 3600):
            return error("rate_limited", "Too many requests. Try again later.", 429)
        request.device = device
        resp = view(request, *args, **kwargs)
        resp["Cache-Control"] = "no-store, private"
        return resp
    return csrf_exempt(wrapper)


@csrf_exempt
@require_POST
def pair(request):
    if rate_limited("pair", client_ip(request), 10, 900):
        return error("rate_limited", "Too many attempts. Wait a few minutes.", 429)
    try:
        body = _json_body(request)
        device, token = services.pair(body.get("code", ""), body.get("name", ""))
    except services.Invalid as e:
        return error("invalid_code", str(e), 400)
    resp = JsonResponse({"token": token, "device": {"id": device.pk, "name": device.name},
                         "account": {"id": account_ref(device.user), "display_name": device.user.display_name},
                         "preferences": services.preferences_dict(device.user)}, status=201)
    resp["Cache-Control"] = "no-store"
    return resp


@device_view
@require_POST
def samples(request):
    try:
        result = services.ingest(request.device, _json_body(request))
    except services.Invalid as e:
        return error("invalid", str(e), 422 if "disconnected" not in str(e) else 401)
    return JsonResponse(result)


@device_view
@require_GET
def status(request):
    d = request.device
    qs = HealthSample.objects.filter(user=d.user)
    counts = {k: 0 for k, _ in HealthSample.KINDS}
    counts.update({r["kind"]: r["n"] for r in qs.values("kind").annotate(n=Count("pk"))})
    return JsonResponse({"device": {"id": d.pk, "name": d.name}, "account": {"id": account_ref(d.user)},
                         "last_sync_at": d.last_sync_at.isoformat() if d.last_sync_at else None,
                         "counts": counts, "preferences": services.preferences_dict(d.user)})


@device_view
@require_http_methods(["GET", "POST"])
def preferences(request):
    """GET: what the member chose. POST {read?, write_workouts?}: the companion's own toggles. AI sharing is changed on
    the website only, never by a device."""
    if request.method == "GET":
        return JsonResponse(services.preferences_dict(request.device.user))
    try:
        body = _json_body(request)
        if "ai" in body:
            raise services.Invalid("AI sharing can only be changed on the website.")
        return JsonResponse(services.set_preferences(request.device.user, read=body.get("read"),
                                                     write_workouts=body.get("write_workouts")))
    except services.Invalid as e:
        return error("invalid", str(e), 422)


@device_view
@require_GET
def workouts(request):
    return JsonResponse({"schema": "project12.workouts.v1", **services.workouts(request.device)})


@device_view
@require_POST
def disconnect(request):
    services.revoke(request.device)
    return JsonResponse({"disconnected": True})
