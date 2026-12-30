"""Export (JSON/CSV) and plan-revision import (docs/DATA-EXCHANGE.md).

Import is two-step: upload validates and stores a preview behind a one-time token; apply re-checks the base version
and applies atomically to future unstarted sessions only. Applying twice is a no-op. History is never rewritten.
"""
import copy
import csv
import datetime as dt
import io
import json
import re
import secrets

from django.conf import settings
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import EQUIPMENT_LABELS

from wellness.modules import CODES

from . import catalog, engine, planner, safety
from . import stages as S
from .models import Exercise, ImportAudit, PlanVersion, Program, PullupTest, ScheduledSession, SetResult, SharedProgram
from .views import app_view

EXPORT_SCHEMA = "project12.export.v1"
IMPORT_SCHEMA = "project12.plan_revision.v1"
EXPORT_PARTS = [
    ("profile", "Profile and goals", "Display name, goal, training days, equipment, timezone", True),
    ("plan", "Plan", "Plan versions and their prescriptions", True),
    ("sessions", "Workout history", "Sessions, exercises and every set, including zeros and skips", True),
    ("notes", "Notes and limitations", "Your notes, discomfort answers and private safety answers", False),
    ("health", "Health Connect", "Records imported by the Android companion, with their source and unit", False),
    ("nutrition", "Nutrition", "Meals planned and eaten, repeats, recipes, food preferences and the shopping list. Meal photos are in your own Google Drive", False),
    ("supplements", "Supplements", "What you track, its schedule, and what you recorded", False),
    ("measurements", "Measurements and screenings", "Body measurements, results you typed in, and their reminders", False),
    ("photos", "Photo check-ins", "Their dates, titles and notes. The photos are in your own Google Drive", False),
    ("alcohol", "Alcohol tracking", "Drinks with their times, notes and context, days without alcohol, and favorites", False),
    ("community", "Community", "The name you show there and what you wrote. Never what others wrote", False),
    ("coach", "AI Coach", "Saved coach reviews, sharing choices, plan proposals and connected AI apps. Never your API key or app tokens", False),
]
MODULE_PARTS = ["nutrition", "supplements", "measurements", "photos", "alcohol"]
EXPORT_CODES = {c for c, *_ in EXPORT_PARTS} | {"wellness"}  # "wellness" is every optional feature at once, except alcohol, which is only ever exported by name
TOP_KEYS = {"schema_version", "base_plan_version", "effective_date", "strength_days", "template", "rationale"}
HTML_LIKE = re.compile(r"<\s*[a-zA-Z/!?]")


# ---- export ----------------------------------------------------------------------------------------------------------

def build_export(user, parts):
    p = user.profile
    out = {"schema_version": EXPORT_SCHEMA, "exported_at": timezone.now().isoformat(), "timezone": p.timezone,
           "included": sorted(parts)}
    if "profile" in parts:
        out["profile"] = {"display_name": user.display_name, "current_pullups_at_start": p.current_pullups,
                          "session_minutes": p.session_minutes, "strength_days": p.strength_day_list,
                          "gentle_start": p.gentle_start, "plan_paused": bool(p.paused_at)}
        out["equipment"] = [{"id": c, "label": EQUIPMENT_LABELS.get(c, c)} for c in p.equipment]
        if p.indoor_equipment is not None:
            out["indoor_equipment"] = {"items": [{"id": c, "label": EQUIPMENT_LABELS.get(c, c)} for c in p.indoor_equipment],
                                       "listed_weights": p.indoor_weights}
        if p.training_focus == "full_body" or p.strength_gear:
            out["full_body"] = {"focus": p.training_focus, "weights": p.strength_gear}
        out["goals"] = {"pullups": p.goal_pullups, "check_in_date": p.target_date.isoformat() if p.target_date else None}
        out["pullup_tests"] = [{"date": t.date.isoformat(), "count": t.count} for t in PullupTest.objects.filter(user=user)]
    if "plan" in parts:
        out["plan_versions"] = [{"version": v.number, "stage": v.stage, "source": v.source, "effective_date": v.effective_date.isoformat(),
                                 "template": v.template, "rationale": v.rationale if "notes" in parts else None}
                                for v in PlanVersion.objects.filter(user=user).order_by("number")]
        own = [{"status": x.status, "starts": x.starts.isoformat() if x.starts else None, "file": x.data or None,
                **({"answers": x.answers} if "notes" in parts else {})} for x in Program.objects.filter(user=user).order_by("pk")]
        if own:
            out["own_programs"] = own
        public = [{"name_shown": x.alias, "description": x.description, "hidden": x.hidden, "file": x.data} for x in SharedProgram.objects.filter(owner=user)]
        if public:
            out["shared_programs"] = public
    if "sessions" in parts or "plan" in parts:
        sessions = []
        for s in ScheduledSession.objects.filter(user=user).order_by("date").prefetch_related("attempts__sets", "attempts__exercise",
                                                                                              "attempts__substituted_from"):
            row = {"id": s.pk, "date": s.date.isoformat(), "original_date": s.original_date.isoformat() if s.original_date else None,
                   "kind": s.kind, "plan_version": s.plan_version.number, "week": s.week, "day": s.day_number,
                   "status": s.status, "short": s.short, "status_reason": s.status_reason or None,
                   "started_at": s.started_at.isoformat() if s.started_at else None,
                   "finished_at": s.finished_at.isoformat() if s.finished_at else None,
                   "difficulty": s.difficulty or None, "exercises": []}
            if s.place:  # an indoor alternative: what it replaced, and what had no equivalent
                row["place"], row["planned"] = s.place, s.planned
            if "notes" in parts:
                row["note"] = s.note or None
                row["discomfort"] = s.discomfort or None
            for a in s.attempts.all():
                row["exercises"].append({
                    "exercise": a.exercise.slug, "substituted_from": a.substituted_from.slug if a.substituted_from else None,
                    "substitution_reason": a.substitution_reason or None, "unit": a.unit, "target": a.target,
                    "rest_seconds": a.rest_seconds, "stop_reason": a.stop_reason or None,
                    "sets": [{"number": r.number, "target": r.target, "actual": r.actual, "status": r.status, "extra": r.is_extra,
                              "logged_at": r.logged_at.isoformat() if r.logged_at else None, **({"load": r.load} if r.load else {})}
                             for r in a.sets.all()], **({"load": a.load} if a.load else {})})
            if "sessions" in parts or s.started_at is None:
                sessions.append(row)
        out["sessions" if "sessions" in parts else "schedule"] = sessions
    if "notes" in parts:
        out["limitations"] = {"safety_answers": p.safety_answers, "pause_reason": p.pause_reason or None}
    if "health" in parts:
        from health.services import export_rows
        out["health"] = {"samples": export_rows(user)}
    modules = [c for c in CODES if c in parts or ("wellness" in parts and c != "alcohol")]
    if modules:
        from wellness.services import export_rows as wellness_rows
        out["wellness"] = wellness_rows(user, modules)
    if "community" in parts:
        from community.services import export_rows as community_rows
        out["community"] = community_rows(user)
    if "coach" in parts:
        from coach.models import CoachAnswer, CoachProposal, ConsentRecord
        out["coach"] = {
            "reviews": [{"created_at": r.created_at.isoformat(), "saved_at": r.saved_at.isoformat(), "kind": r.kind,
                         "question": r.question, "result": r.result, "limited_data": r.limited_data,
                         "provider": r.provider, "model": r.model, "data_used": r.used}
                        for r in CoachAnswer.objects.filter(user=user, saved_at__isnull=False)],
            "consents": [{"at": c.at.isoformat(), "training": c.training, "notes": c.notes, "health": c.health, "features": c.features,
                          "notice_version": c.notice_version, "provider": c.provider}
                         for c in ConsentRecord.objects.filter(user=user)],
            "proposals": [{"created_at": x.created_at.isoformat(), "source": x.source, "status": x.status,
                           "plan_version": x.plan_version, "rationale": x.rationale, "operations": x.operations,
                           "refused": x.refused} for x in CoachProposal.objects.filter(user=user)],
        }
        from connector.models import ConnectorCall
        from connector.tools import connected_apps
        out["coach"]["connected_apps"] = [  # names and permissions only, never tokens
            {"name": a["name"], "connected_at": a["connected_at"].isoformat(), "permissions": sorted(a["scopes"])}
            for a in connected_apps(user)]
        out["coach"]["app_calls"] = [
            {"at": c.at.isoformat(), "app": c.application.name if c.application else None, "tool": c.tool,
             "ok": c.ok, "error": c.error}
            for c in ConnectorCall.objects.filter(user=user).select_related("application")]
    return out


def build_csv(user, with_notes):
    buf = io.StringIO()
    w = csv.writer(buf)
    head = ["session_date", "session_status", "exercise", "substituted_from", "set", "target", "actual", "unit", "set_status"]
    with_load = SetResult.objects.filter(attempt__session__user=user).exclude(load="").exists()
    with_place = ScheduledSession.objects.filter(user=user, started_at__isnull=False).exclude(place="").exists()
    w.writerow(head + (["load"] if with_load else []) + (["place"] if with_place else []) + (["session_note"] if with_notes else []))
    for s in ScheduledSession.objects.filter(user=user, started_at__isnull=False).order_by("date").prefetch_related(
            "attempts__sets", "attempts__exercise", "attempts__substituted_from"):
        for a in s.attempts.all():
            for r in a.sets.all():
                row = [s.date.isoformat(), s.status, a.exercise.slug, a.substituted_from.slug if a.substituted_from else "",
                       r.number, r.target, "" if r.actual is None else r.actual, a.unit, r.status]
                w.writerow(row + ([r.load] if with_load else []) + ([s.place] if with_place else []) + ([s.note] if with_notes else []))
    return buf.getvalue()


@app_view()
def export(request):
    parts = {p for p in request.GET.getlist("include") if p in EXPORT_CODES}
    stamp = timezone.now().strftime("%Y%m%d")
    if request.GET.get("format") == "csv":
        resp = HttpResponse(build_csv(request.user, "notes" in parts), content_type="text/csv; charset=utf-8")
        resp["Content-Disposition"] = f'attachment; filename="project12-history-{stamp}.csv"'
        return resp
    resp = HttpResponse(json.dumps(build_export(request.user, parts), indent=2), content_type="application/json")
    resp["Content-Disposition"] = f'attachment; filename="project12-export-{stamp}.json"'
    return resp


# ---- import ----------------------------------------------------------------------------------------------------------

def _has_html(value):
    if isinstance(value, str):
        return bool(HTML_LIKE.search(value))
    if isinstance(value, dict):
        return any(_has_html(k) or _has_html(v) for k, v in value.items())
    if isinstance(value, list):
        return any(_has_html(v) for v in value)
    return False


def _bounded_int(v, lo, hi):
    return isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi


def validate(user, data):
    """Returns (errors, warnings, cleaned). Nothing is written."""
    errors, warnings = [], []
    profile = user.profile
    if not isinstance(data, dict):
        return ["The file must contain one JSON object."], [], None
    if data.get("schema_version") != IMPORT_SCHEMA:
        return [f"Unknown schema_version. Expected \"{IMPORT_SCHEMA}\"."], [], None
    extra = set(data) - TOP_KEYS
    if extra:
        errors.append("Unknown fields: " + ", ".join(sorted(extra)[:5]) + ".")
    if _has_html(data):
        errors.append("HTML or script content isn't allowed anywhere in the file.")
    latest = planner.latest_version(user)
    if latest and engine.own_program(latest.template):
        return ["You follow your own program, which a plan revision can't change. Load a new version under Plan, Your program."], [], None
    base = data.get("base_plan_version")
    if not _bounded_int(base, 1, 100000):
        errors.append("base_plan_version must be a whole number.")
    elif latest is None or base != latest.number:
        errors.append(f"This revision is based on plan v{base}, but your current plan is v{latest.number if latest else 0}. Export again and revise the current plan.")
    today = profile.today()
    try:
        eff = dt.date.fromisoformat(str(data.get("effective_date", "")))
    except ValueError:
        eff = None
        errors.append("effective_date must be an ISO date like 2027-01-10.")
    if eff and eff < today:
        errors.append("effective_date is in the past. Only future sessions can change.")
    if eff and eff > today + dt.timedelta(days=90):
        errors.append("effective_date is more than 90 days away.")
    days = data.get("strength_days")
    if days is not None:
        why = safety.check_days(days)
        if why:
            errors.append(why)
    rationale = data.get("rationale", "")
    if not isinstance(rationale, str) or len(rationale) > 4000:
        errors.append("rationale must be plain text up to 4000 characters.")
        rationale = ""
    tpl = data.get("template")
    known = {e.slug: e for e in Exercise.objects.all() if e.published or e.slug in catalog.FULL_BODY}
    clean_tpl = {"schema": "project12.template.v1", "strength": [], "mobility": []}
    if isinstance(tpl, dict) and tpl.get("schema") in ("project12.template.v1", "project12.template.v2"):
        # an exported template re-imports unchanged; the engine's own notes (meta) are recomputed, never trusted
        tpl = {k: v for k, v in tpl.items() if k not in ("schema", "meta")}
    if not isinstance(tpl, dict) or set(tpl) - {"strength", "mobility"}:
        errors.append("template must have \"strength\" and optionally \"mobility\" lists.")
        tpl = {}
    for kind, lo, hi in (("strength", 1, 4), ("mobility", 0, 2)):
        days_list = tpl.get(kind, [])
        if not isinstance(days_list, list) or not lo <= len(days_list) <= hi:
            errors.append(f"template.{kind} must list {lo}–{hi} days.")
            continue
        for di, day in enumerate(days_list, start=1):
            if not isinstance(day, dict) or set(day) - {"title", "items", "minutes"} or not isinstance(day.get("items"), list) \
                    or not 1 <= len(day["items"]) <= 8:
                errors.append(f"{kind} day {di}: needs 1–8 items.")
                continue
            title = day.get("title", f"{kind.title()} {di}")
            if not isinstance(title, str) or len(title) > 60:
                errors.append(f"{kind} day {di}: title must be text up to 60 characters.")
                title = kind.title()
            items = []
            for it in day["items"]:
                if not isinstance(it, dict) or set(it) - {"exercise", "sets", "target", "rest_seconds", "from_week", "main", "required", "weekly", "load"}:
                    errors.append(f"{kind} day {di}: each item has only exercise, sets, target, rest_seconds and from_week.")
                    continue
                ex = known.get(it.get("exercise"))
                if ex is None:
                    errors.append(f"Unknown exercise ID \"{str(it.get('exercise'))[:40]}\".")
                    continue
                if not _bounded_int(it.get("sets"), 1, 10) or not _bounded_int(it.get("target"), 1, 600):
                    errors.append(f"{ex.name}: sets and target must be whole numbers.")
                    continue
                rest = it.get("rest_seconds", ex.default_rest_seconds)
                if not _bounded_int(rest, 15, 300):
                    errors.append(f"{ex.name}: rest_seconds must be 15–300.")
                    continue
                if not ex.usable_with(profile.has):
                    warnings.append(f"{ex.name} needs equipment you haven't listed; an approved alternative is used, or it's left out.")
                if "from_week" in it and not _bounded_int(it["from_week"], 1, 52):
                    errors.append(f"{ex.name}: from_week must be 1–52.")
                    continue
                clean = {"exercise": ex.slug, "sets": it["sets"], "target": it["target"], "rest_seconds": rest}
                if "from_week" in it:
                    clean["from_week"] = it["from_week"]
                if it.get("weekly") is True and ex.pattern == "Core":  # only decides what is left out first when time is short
                    clean["weekly"] = True
                if "load" in it:
                    if not isinstance(it["load"], str) or not 1 <= len(it["load"]) <= 40:
                        errors.append(f"{ex.name}: load must be one of the weights you listed, written the way the export shows it.")
                        continue
                    clean["load"] = it["load"]
                # key/required flags come from the stage definitions (below), never from the file
                items.append(clean)
            clean_tpl[kind].append({"title": title, "items": items})
    if not errors:
        trusted = safety.trusted_flags(safety.member_stage(latest))
        for day in clean_tpl["strength"]:
            for it in day["items"]:
                for flag in sorted(trusted.get(it["exercise"], ())):
                    it[flag] = True
        # the same stage gate, limits and session length as every other path, under the member's settings now
        check_profile = profile
        if days:
            check_profile = copy.copy(profile)
            check_profile.strength_days = ",".join(days)
        errors += safety.check_template(clean_tpl, check_profile, safety.member_stage(latest), latest.template)
    if errors:
        return list(dict.fromkeys(errors)), warnings, None
    return [], warnings, {"base": base, "effective_date": eff, "strength_days": days, "template": clean_tpl, "rationale": rationale}


def _fmt_item(slug, sets, target, unit, names):
    return f"{names.get(slug, slug)} {sets}×{target}{'s' if unit == 'seconds' else ''}"


def diff(user, cleaned):
    """Changes to future unstarted sessions over the next two weeks, by sequence."""
    names = {e.slug: (e.name, e.unit) for e in Exercise.objects.all()}
    tpl = cleaned["template"]
    changes = []
    upcoming = planner.future_unstarted(user, cleaned["effective_date"]).order_by("date").prefetch_related("attempts__exercise")[:14]
    for s in upcoming:
        new_days = tpl.get(s.kind) or []
        new_items = {i["exercise"]: i for i in (new_days[s.seq % len(new_days)]["items"] if new_days else [])}
        old_items = {a.exercise.slug: a for a in s.attempts.all()}
        for slug in list(old_items) + [k for k in new_items if k not in old_items]:
            name = names.get(slug, (slug, "reps"))[0]
            a, n = old_items.get(slug), new_items.get(slug)
            before = f"{a.sets_planned}×{a.target}" + (f" · {a.load}" if a.load else "") if a else ""
            after = f"{n['sets']}×{n['target']}" + (f" · {n['load']}" if n.get("load") else "") if n else ""
            if before != after:
                changes.append({"date": s.date, "exercise": name, "before": before, "after": after,
                                "kind": "changed" if a and n else ("added" if n else "removed")})
    return changes


@app_view()
def data_home(request, upload_errors=None):
    imports = list(ImportAudit.objects.filter(user=request.user).exclude(status="previewed").select_related("created_version")[:5])
    recent = []
    for imp in imports:
        imp.date = imp.applied_at or imp.created_at
        if imp.kind == "wellness":
            from wellness.views import summary_text
            imp.what = summary_text(imp.summary) or "Equipment and goals"
            recent.append(imp)
            continue
        imp.version = imp.created_version.number if imp.created_version else (imp.base_version or 0) + 1
        imp.rollback_url = reverse("data:rollback", args=[imp.base_version]) if imp.status == "applied" and imp.base_version else ""
        recent.append(imp)
    from community import kinds as community_kinds, services as community
    from photos.services import connection as photo_drive
    from wellness.services import enabled, stored
    saved = stored(request.user)
    hidden = set(MODULE_PARTS) - set(enabled(request.user)) - {c for c, _label, _n in saved}  # nothing to export and nothing to explain
    communities = [{"title": community_kinds.of(m.space).title(m.space), "uid": m.space.uid, "name": m.name} for m in community.memberships(request.user)]
    if not communities:
        hidden.add("community")
    return render(request, "project12/app/data.html", {"optional_stored": saved, "photo_drive": photo_drive(request.user),
        "export_parts": [p for p in EXPORT_PARTS if p[0] not in hidden], "communities": communities, "can_import_optional": not set(MODULE_PARTS) <= hidden, "with_alcohol": "alcohol" not in hidden,
        "max_kb": settings.PROJECT12_IMPORT_MAX_BYTES // 1024, "schema_version": IMPORT_SCHEMA,
        "wellness_max_mb": settings.PROJECT12_WELLNESS_IMPORT_MAX_BYTES // 1024 // 1024,
        "schema_url": reverse("data:schema"), "recent_imports": recent, "upload_errors": upload_errors or []},
        status=400 if upload_errors else 200)


@require_POST
@app_view()
def import_upload(request):
    f = request.FILES.get("file")
    if f is None:
        return data_home(request, upload_errors=["Choose a .json file."])
    from wellness import exchange as wellness_exchange
    if f.size > settings.PROJECT12_WELLNESS_IMPORT_MAX_BYTES:
        return data_home(request, upload_errors=[f"That file is larger than {settings.PROJECT12_WELLNESS_IMPORT_MAX_BYTES // 1024 // 1024} MB."])
    try:
        data = wellness_exchange.read_json(f.read())
    except wellness_exchange.Unreadable as e:
        return data_home(request, upload_errors=[str(e)])
    name = re.sub(r"[^\w.\- ]", "_", (f.name or "plan.json"))[:120]
    if wellness_exchange.is_ours(data):
        audit, errors = wellness_exchange.upload(request.user, data, name)
        return data_home(request, upload_errors=errors) if errors else redirect("data:optional_preview", audit.token)
    if f.size > settings.PROJECT12_IMPORT_MAX_BYTES:
        return data_home(request, upload_errors=[f"A plan revision can't be larger than {settings.PROJECT12_IMPORT_MAX_BYTES // 1024} KB."])
    audit, errors, warnings = create_audit(request.user, data, name)
    request.session[f"import:{audit.token}"] = {"errors": errors, "warnings": warnings}
    return redirect("data:import_preview", audit.token)


@app_view()
def import_preview(request, token):
    audit = get_object_or_404(ImportAudit, token=token, user=request.user, kind="plan")
    if audit.status == "applied":
        return redirect("data:home")
    checks = []
    if audit.status == "rejected":
        stored = request.session.get(f"import:{token}", {})
        checks = [{"level": "error", "text": e} for e in stored.get("errors", ["This file was rejected."])]
        return render(request, "project12/app/import_preview.html", {"preview": {"filename": audit.filename, "checks": checks, "can_apply": False}})
    errors, warnings, cleaned = validate(request.user, audit.payload)  # re-validated: the plan may have changed since upload
    if errors:
        checks = [{"level": "error", "text": e} for e in errors]
        return render(request, "project12/app/import_preview.html", {"preview": {"filename": audit.filename, "checks": checks, "can_apply": False}})
    checks = [{"level": "ok", "text": "Schema, exercise IDs, ranges and recovery spacing are valid."},
              {"level": "ok", "text": "Only future sessions you haven't started will change."}]
    checks += [{"level": "warning", "text": w} for w in dict.fromkeys(warnings)]
    if cleaned["strength_days"]:
        checks.append({"level": "warning", "text": "Training days change to " + ", ".join(d.title() for d in cleaned["strength_days"]) + "."})
    preview = {"filename": audit.filename, "base_version": cleaned["base"], "new_version": cleaned["base"] + 1,
               "first_date": cleaned["effective_date"], "checks": checks, "changes": diff(request.user, cleaned),
               "rationale": cleaned["rationale"], "can_apply": True, "token": token}
    return render(request, "project12/app/import_preview.html", {"preview": preview})


def create_audit(user, data, filename):
    """Validate an uploaded revision and store it behind a one-time token. Returns (audit, errors, warnings)."""
    errors, warnings, _cleaned = validate(user, data)
    base = data.get("base_plan_version") if isinstance(data, dict) and isinstance(data.get("base_plan_version"), int) else None
    audit = ImportAudit.objects.create(user=user, token=secrets.token_urlsafe(24), filename=filename,
                                       payload=data if not errors else {}, base_version=base,
                                       status="previewed" if not errors else "rejected")
    return audit, errors, warnings


def apply_audit(user, token):
    """Apply a previewed import atomically. Returns (version or None, errors). Applying twice changes nothing."""
    from accounts.models import Profile
    with transaction.atomic():
        # the member's row is the lock every plan change takes (settings, coach, rollback), so revisions are serial
        user.profile = Profile.objects.select_for_update().get(user=user)
        audit = ImportAudit.objects.select_for_update().get(token=token, user=user, kind="plan")
        if audit.status != "previewed":
            return audit.created_version, []
        errors, _warnings, cleaned = validate(user, audit.payload)  # re-checked under the lock, with fresh settings
        if errors:
            audit.status = "rejected"
            audit.save(update_fields=["status"])
            return None, errors
        profile = user.profile
        if cleaned["strength_days"]:
            profile.strength_days = ",".join(cleaned["strength_days"])
            profile.save(update_fields=["strength_days"])
        latest = planner.latest_version(user)
        template = dict(cleaned["template"])
        m = engine.meta_of(latest.template, latest.stage)
        # an imported plan stays at the member's stage; the engine keeps evaluating it with that stage's rules
        template["meta"] = {"stage": m["stage"], "mode": m["mode"], "rules": m.get("rules"), "imported": True,
                            "inputs": engine.inputs(profile)}
        v = planner.new_version(user, template, "import", cleaned["effective_date"], cleaned["rationale"], stage=m["stage"])
        planner.regenerate(user, v, cleaned["effective_date"])
        audit.status, audit.created_version, audit.applied_at = "applied", v, timezone.now()
        audit.save(update_fields=["status", "created_version", "applied_at"])
        return v, []


@require_POST
@app_view()
def import_apply(request, token):
    get_object_or_404(ImportAudit, token=token, user=request.user, kind="plan")
    version, errors = apply_audit(request.user, token)
    if errors:
        request.session[f"import:{token}"] = {"errors": errors}
        return redirect("data:import_preview", token)
    return redirect("plan" if version else "data:home")


def _rollback_errors(user, target):
    """An older plan is checked against today's settings, stage gate and session length before it can come back."""
    latest = planner.latest_version(user)
    if engine.own_program(target.template) or engine.own_program(latest.template):
        return ["This version, or your plan now, is from a program of your own. Change or leave it under Plan, Your program."]
    return safety.check_template(target.template, user.profile, min(safety.member_stage(target), safety.member_stage(latest)),
                                 latest.template)


@app_view()
def rollback(request, number):
    from accounts.models import Profile
    user = request.user
    target = get_object_or_404(PlanVersion, user=user, number=number)
    errors = []
    if request.method == "POST":
        with transaction.atomic():
            user.profile = Profile.objects.select_for_update().get(user=user)  # serial with every other plan change
            errors = _rollback_errors(user, target)  # checked under the lock, with the fresh profile
            if not errors:
                today = user.profile.today()
                if user.profile.full_body and not planner.is_full_body(target):  # the focus follows the plan it returns to
                    user.profile.training_focus = "pullups"
                    user.profile.save(update_fields=["training_focus"])
                v = planner.new_version(user, copy.deepcopy(target.template), "rollback", today,
                                        f"Rolled back to the prescriptions of plan v{target.number}", stage=target.stage)
                planner.regenerate(user, v, today)
                return redirect("plan")
    else:
        errors = _rollback_errors(user, target)
    return render(request, "project12/app/rollback.html", {
        "target": target, "next_number": planner.latest_version(user).number + 1, "errors": errors},
        status=400 if errors and request.method == "POST" else 200)


def _schema_entry(e):
    from . import stages
    lim = stages.limits(e.slug, e.unit)
    return {"name": e.name, "unit": e.unit, "stage": e.stage, "available": e.stage in stages.active_stages(),
            "mobility": safety.is_mobility(e.slug),
            "sets": [1, max(2, lim["max_sets"])] if safety.is_mobility(e.slug) else [lim["min_sets"], lim["max_sets"]],
            "target": [lim["lo"], lim["hi"]]}


def schema(request):
    example = {
        "schema_version": IMPORT_SCHEMA, "base_plan_version": 1, "effective_date": "2027-01-11",
        "strength_days": ["mon", "wed", "fri"],
        "template": {"strength": [
            {"title": "Rows and shoulders", "items": [{"exercise": "low-bar-row", "sets": 3, "target": 6, "rest_seconds": 90},
                                                      {"exercise": "band-external-rotation", "sets": 2, "target": 10},
                                                      {"exercise": "plank", "sets": 2, "target": 25}]},
            {"title": "Push, legs and core", "items": [{"exercise": "incline-push-up", "sets": 2, "target": 8},
                                                       {"exercise": "squat", "sets": 2, "target": 12},
                                                       {"exercise": "dead-bug", "sets": 2, "target": 6}]},
            {"title": "Rows and push-ups", "items": [{"exercise": "low-bar-row", "sets": 2, "target": 7},
                                                     {"exercise": "incline-push-up", "sets": 2, "target": 7}]}],
            "mobility": [{"title": "Mobility", "items": [{"exercise": "wall-slide", "sets": 2, "target": 8},
                                                         {"exercise": "thoracic-rotation", "sets": 2, "target": 8}]}]},
        "rationale": "Synthetic example: one more set of rows on day 1 after three comfortable sessions.",
    }
    doc = {
        "schema_version": IMPORT_SCHEMA,
        "rules": ["Top-level fields: " + ", ".join(sorted(TOP_KEYS)) + ".",
                  "base_plan_version must equal your current plan version (see Plan).",
                  "effective_date: ISO date, today or later, at most 90 days ahead.",
                  "strength_days (optional): 2 or 3 days, never two in a row (Sun→Mon counts).",
                  "template.strength: 1–4 days; template.mobility: 0–2 days; 1–8 items each.",
                  "item: exercise (ID below), sets and target within that exercise's own limits (exercise_ids → sets, "
                  "target), rest_seconds 15–300, optional from_week 1–52.",
                  "Only exercises available at your plan's stage (exercise_ids → stage, available). Later stages are "
                  "prescribed only once available and unlocked.",
                  "Each strength day fits your session length (Profile); mobility days take only mobility exercises "
                  f"and at most {safety.MOBILITY_BUDGET_S // 60} minutes.",
                  "full_body_exercise_ids need full-body training chosen in Profile. Their optional load is one of your listed "
                  "weights as the export writes it, never heavier than your plan's current one.",
                  "Key and required items are set by the stage, not by the file; main/required in a file are ignored.",
                  "Plain text only. HTML or script content is rejected. Maximum file size 64 KB."],
        "exercise_ids": {e.slug: _schema_entry(e) for e in Exercise.objects.filter(published=True)},
        "full_body_exercise_ids": {e.slug: {**_schema_entry(e), "available": S.full_body_released(), "takes_load": e.slug in catalog.LOADED}
                                   for e in Exercise.objects.filter(slug__in=catalog.FULL_BODY)},
        "example": example,
    }
    return JsonResponse(doc, json_dumps_params={"indent": 2})
