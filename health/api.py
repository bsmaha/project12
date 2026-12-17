"""Companion endpoints under /api/v1/. Authenticated by the device bearer token only (no session, so no CSRF):
a device token can pair, send samples, read its own sync status and disconnect itself. Nothing else."""
import functools
import json

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from core.ratelimit import client_ip, rate_limited
from training.api import error

from . import services
from .models import HealthSample

MAX_BODY = 512 * 1024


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
                         "account": {"display_name": device.user.display_name}}, status=201)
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
    return JsonResponse({"device": {"id": d.pk, "name": d.name},
                         "last_sync_at": d.last_sync_at.isoformat() if d.last_sync_at else None,
                         "counts": {"sleep": qs.filter(kind="sleep").count(),
                                    "resting_hr": qs.filter(kind="resting_hr").count()}})


@device_view
@require_POST
def disconnect(request):
    services.revoke(request.device)
    return JsonResponse({"disconnected": True})
