"""Versioned JSON API, v1 (docs/ARCHITECTURE.md, API). Session-authenticated for now (the web app and a future
companion behind the same login); every query is scoped to request.user. Writes need the CSRF token like any form.
Shapes reuse the export schema, so a client sees the same field names in both. Errors: {"error": {"code", "message"}}.
"""
import datetime as dt
import functools
import json

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.http import require_GET, require_POST

from accounts import terms

from . import exchange, planner, workouts
from .models import ImportAudit, ScheduledSession, SetResult

VERSION = "v1"
MAX_RANGE_DAYS = 92


def error(code, message, status):
    return JsonResponse({"error": {"code": code, "message": message}}, status=status)


def api_view(view):
    """JSON in place of redirects: 401 when signed out, 403 until the email is confirmed and setup is done."""
    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        user = request.user
        if not user.is_authenticated:
            return error("unauthenticated", "Sign in first.", 401)
        if not user.email_verified_at:
            return error("email_unverified", "Confirm your email address first.", 403)
        if not terms.accepted(user):
            return error("terms_not_accepted", "Accept the Terms of Use in the app first.", 403)
        if not user.profile.onboarded_at:
            return error("not_onboarded", "Finish setup in the app first.", 403)
        planner.withdraw_full_body(user)
        resp = view(request, *args, **kwargs)
        resp["Cache-Control"] = "no-store, private"
        return resp
    return wrapper


def session_json(s, detail=False):
    row = {"id": s.pk, "date": s.date.isoformat(), "kind": s.kind, "title": s.title, "status": s.status,
           "plan_version": s.plan_version.number, "week": s.week, "day": s.day_number, "minutes": s.minutes,
           "short": s.short, "place": s.place or None, "started_at": s.started_at.isoformat() if s.started_at else None,
           "finished_at": s.finished_at.isoformat() if s.finished_at else None}
    if detail:
        row["exercises"] = [{
            "id": a.pk, "exercise": a.exercise.slug, "name": a.exercise.name, "unit": a.unit, "target": a.target,
            "rest_seconds": a.rest_seconds, "substituted_from": a.substituted_from.slug if a.substituted_from else None,
            "sets": [{"id": r.pk, "number": r.number, "target": r.target, "actual": r.actual, "status": r.status}
                     for r in a.sets.all()]} for a in s.attempts.all()]
    return row


def _detail_qs(user):
    return ScheduledSession.objects.filter(user=user).select_related("plan_version").prefetch_related(
        "attempts__sets", "attempts__exercise", "attempts__substituted_from")


@require_GET
def index(request):
    return JsonResponse({"version": VERSION, "endpoints": [
        "GET me", "GET today", "GET sessions?from=YYYY-MM-DD&to=YYYY-MM-DD", "GET sessions/<id>",
        "POST sets/<id>/log {actual|status=skipped, client_id}", "GET export", "POST imports (plan revision JSON)",
        "GET imports/<token>", "POST imports/<token>/apply", "GET plan/status"]})


@require_GET
@api_view
def me(request):
    u, p = request.user, request.user.profile
    v = planner.latest_version(u)
    return JsonResponse({"display_name": u.display_name, "timezone": p.timezone, "today": p.today().isoformat(),
                         "strength_days": p.strength_day_list, "session_minutes": p.session_minutes,
                         "goal_pullups": p.goal_pullups, "plan_version": v.number if v else None,
                         "plan_paused": bool(p.paused_at), "pause_reason": p.pause_reason or None})


@require_GET
@api_view
def plan_status(request):
    """Stage, the decision shown on Plan, entry checks with reason codes, open suggestions and the plan's rationale.
    Read-only; the same data any AI path reads (#5/#6), and nothing here needs AI."""
    from . import adjust, engine
    u = request.user
    v = planner.latest_version(u)
    if v is None:
        return error("no_plan", "No plan yet.", 404)
    status = engine.stage_status(u) or {}
    return JsonResponse({
        "plan_version": v.number, "rules": engine.meta_of(v.template, v.stage).get("rules"),
        "stage": status.get("stage"), "stage_name": status.get("name"), "review": status.get("review"),
        "mode": status.get("mode"), "decision": status.get("decision"),
        "checks": [{"code": c["code"], "status": c["status"], "label": c["label"]} for c in status.get("checks", [])],
        "next_stage": status.get("next"), "rationale": engine.rationale(v.template),
        "suggestions": [{"key": s["key"], "kind": s["kind"], "title": s["title"], "text": s["text"]}
                        for s in adjust.suggestions(u)]})


@require_GET
@api_view
def today(request):
    d = request.user.profile.today()
    s = _detail_qs(request.user).filter(date=d).first()
    return JsonResponse({"date": d.isoformat(), "session": session_json(s, detail=True) if s else None,
                         "plan_paused": bool(request.user.profile.paused_at)})


def _date(value, default):
    if not value:
        return default
    return dt.date.fromisoformat(value)


@require_GET
@api_view
def sessions(request):
    today_d = request.user.profile.today()
    try:
        start = _date(request.GET.get("from"), today_d - dt.timedelta(days=28))
        end = _date(request.GET.get("to"), today_d + dt.timedelta(days=14))
    except ValueError:
        return error("bad_date", "Dates are YYYY-MM-DD.", 400)
    if end < start or (end - start).days > MAX_RANGE_DAYS:
        return error("bad_range", f"Ask for at most {MAX_RANGE_DAYS} days, from <= to.", 400)
    qs = ScheduledSession.objects.filter(user=request.user, date__gte=start, date__lte=end).select_related("plan_version")
    return JsonResponse({"from": start.isoformat(), "to": end.isoformat(), "sessions": [session_json(s) for s in qs.order_by("date")]})


@require_GET
@api_view
def session_detail(request, pk):
    s = _detail_qs(request.user).filter(pk=pk).first()
    if s is None:
        return error("not_found", "No such session.", 404)
    return JsonResponse(session_json(s, detail=True))


@require_POST
@api_view
def log_set(request, pk):
    """Same rules as the app: exact set, idempotent client_id (required here), refused while paused."""
    try:
        body = json.loads(request.body or b"{}") if request.content_type == "application/json" else request.POST
        client_id = str(body.get("client_id") or "")
        skipped = body.get("status") == "skipped"
        actual = body.get("actual")
        actual = None if actual in (None, "") else int(actual)
    except (ValueError, TypeError):
        return error("bad_request", "Send actual as a whole number, or status=skipped.", 400)
    if not client_id:
        return error("client_id_required", "Send a client_id (e.g. a UUID) so a retry is never logged twice.", 400)
    try:
        result, dup = workouts.log_set(request.user, pk, actual=actual, skipped=skipped, client_id=client_id)
    except SetResult.DoesNotExist:
        return error("not_found", "No such set.", 404)
    except workouts.Conflict as e:
        resp = error("conflict", str(e), 409)
        data = json.loads(resp.content)
        data["recorded"] = e.recorded
        return JsonResponse(data, status=409)
    except workouts.Refused as e:
        return error("refused", str(e), 409)
    except ValueError as e:
        return error("bad_request", str(e), 400)
    return JsonResponse({"saved": True, "client_id": client_id, "duplicate": dup})


@require_GET
@api_view
def export(request):
    parts = {p for p in request.GET.getlist("include") if p in exchange.EXPORT_CODES} or {"profile", "plan", "sessions"}
    return JsonResponse(exchange.build_export(request.user, parts))


def _import_json(audit, errors=(), warnings=()):
    return {"token": audit.token, "status": audit.status, "errors": list(errors), "warnings": list(dict.fromkeys(warnings)),
            "created_version": audit.created_version.number if audit.created_version else None}


@require_POST
@api_view
def imports(request):
    if len(request.body) > settings.PROJECT12_IMPORT_MAX_BYTES:
        return error("too_large", f"At most {settings.PROJECT12_IMPORT_MAX_BYTES // 1024} KB.", 413)
    try:
        data = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return error("bad_json", "The body isn't valid JSON.", 400)
    audit, errors, warnings = exchange.create_audit(request.user, data, "api.json")
    return JsonResponse(_import_json(audit, errors, warnings), status=422 if errors else 201)


@require_GET
@api_view
def import_detail(request, token):
    audit = ImportAudit.objects.filter(token=token, user=request.user, kind="plan").first()
    if audit is None:
        return error("not_found", "No such import.", 404)
    errors, warnings, cleaned = exchange.validate(request.user, audit.payload) if audit.status == "previewed" else ([], [], None)
    out = _import_json(audit, errors, warnings)
    if cleaned and not errors:
        out["changes"] = exchange.diff(request.user, cleaned)
    return JsonResponse(out, json_dumps_params={"default": str})


@require_POST
@api_view
def import_apply(request, token):
    if not ImportAudit.objects.filter(token=token, user=request.user, kind="plan").exists():
        return error("not_found", "No such import.", 404)
    version, errors = exchange.apply_audit(request.user, token)
    if errors:
        return JsonResponse({"error": {"code": "invalid", "message": "The plan changed; this revision no longer applies."},
                             "errors": errors}, status=409)
    return JsonResponse({"applied": True, "plan_version": version.number if version else None})
