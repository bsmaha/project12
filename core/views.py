from django.conf import settings
from django.db import connection
from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET

from core import features
from training import catalog
from training.models import Exercise, ExerciseVideo
from training.presenters import video_queue

PATTERNS = [("Pull", "Pull"), ("Push", "Push"), ("Legs", "Legs"), ("Core", "Core"), ("Shoulder care", "Shoulder care"), ("Mobility", "Mobility")]

EQUIPMENT_ROWS = [
    ("Low-bar row", "A sturdy railing at hip height, or rings and straps"),
    ("Incline push-up", "A kitchen countertop or a stable bench"),
    ("Band external rotation", "A light band, or a light dumbbell lying on your side"),
    ("Assisted pull-up (later)", "A secure bar with a stable step under it"),
]

GEAR = [
    {"name": "Low bar", "use": "Rows, incline push-ups", "needed_from": "Week 1", "alternative": "Rings or straps for rows; a countertop for push-ups"},
    {"name": "Light band", "use": "Shoulder care", "needed_from": "Week 1", "alternative": "A light dumbbell, lying on your side only"},
    {"name": "High bar", "use": "Scapular pulls, then assisted pull-ups", "needed_from": "Week 3–4, if overhead is comfortable", "alternative": ""},
    {"name": "Step or box", "use": "Foot support under the high bar", "needed_from": "Stage 2", "alternative": ""},
    {"name": "Rings or straps", "use": "Rows that let your wrists turn", "needed_from": "Optional", "alternative": "A low bar"},
    {"name": "Parallel bars", "use": "Supports and dips, much later and optional", "needed_from": "Later stages", "alternative": ""},
]

CHECKS = ["Check bars, anchors and straps before every session.", "Make sure a bar is secure before you put weight on it.",
          "Dry hands and a dry bar; no wet or icy equipment.", "No jumping into hangs and no kipping.",
          "Nothing here is a structural certification: if you're unsure about a structure, don't use it."]

RULES = [("A session felt comfortable and the next day you had no symptoms", "Increase one thing a little next time"),
         ("A session was hard but you finished", "Repeat it"),
         ("You couldn't finish the sets", "Repeat or reduce"),
         ("Something hurt", "Stop that exercise and pause the plan until you've reviewed it")]


def home(request):
    return render(request, "project12/public/home.html", {"equipment_rows": EQUIPMENT_ROWS, "ladder_middle": range(9, 1, -1),
                                                          "groups": features.groups()})


def program(request):
    t = catalog.STAGE1_TEMPLATE
    names = {e.slug: e.name for e in Exercise.objects.all()}

    def items(day):
        return [f"{names.get(i['exercise'], i['exercise'])} {i['sets']}×{i['target']}" + (f" (week {i['from_week']}+)" if i.get("from_week") else "")
                for i in day["items"]]
    s, m = t["strength"], t["mobility"][0]
    week = [{"day": "Mon", "kind": "strength", "label": "Strength", "items": items(s[0])},
            {"day": "Tue", "kind": "mobility", "label": "Mobility", "items": items(m)},
            {"day": "Wed", "kind": "strength", "label": "Strength", "items": items(s[1])},
            {"day": "Thu", "kind": "mobility", "label": "Mobility", "items": items(m)},
            {"day": "Fri", "kind": "strength", "label": "Strength", "items": items(s[2])},
            {"day": "Sat", "kind": "mobility", "label": "Mobility", "items": items(m)},
            {"day": "Sun", "kind": "rest", "label": "Rest", "items": ["Rest and review"]}]
    return render(request, "project12/public/program.html", {"week": week, "stages": catalog.STAGES, "rules": RULES})


def _video_state(ex):
    states = set(ExerciseVideo.objects.filter(exercise=ex).values_list("review_state", flat=True))
    if "approved" in states:
        return "approved"
    return "in_review" if "candidate" in states else "none"


def exercises(request):
    current = request.GET.get("pattern", "")
    qs = Exercise.objects.filter(published=True, stage=1)
    if current in dict(PATTERNS):
        qs = qs.filter(pattern=current)
    else:
        current = ""
    items = [{"slug": e.slug, "name": e.name, "pattern": e.pattern, "stage_label": f"Stage {e.stage}", "blurb": e.summary,
              "equipment_label": e.equipment_label, "video_state": _video_state(e)} for e in qs.order_by("pattern", "name")]
    return render(request, "project12/public/library.html", {"exercises": items, "patterns": PATTERNS, "current_pattern": current})


def exercise(request, slug):
    e = Exercise.objects.filter(slug=slug, published=True).first()
    if e is None:
        raise Http404
    ctx = {"pk": e.pk, "slug": e.slug, "name": e.name, "summary": e.summary, "draft": e.review_status == "draft", "pattern": e.pattern, "stage_label": f"Stage {e.stage}",
           "equipment_label": e.equipment_label, "steps": e.steps, "cues": e.cues, "mistakes": e.mistakes, "stop_if": e.stop_if,
           "instructions": e.instructions,
           "facts": [("Stage", str(e.stage)), ("Measured in", "seconds" if e.unit == "seconds" else "reps" + (" each side" if e.per_side else "")),
                     ("Rest", f"{e.default_rest_seconds} s or longer"), ("Equipment", e.equipment_label)],
           "alternatives": [{"name": a.alternative.name, "note": a.note} for a in e.approved_alternatives()],
           "videos": video_queue(e, request.user)}
    summary = " ".join((e.summary or "").split())
    return render(request, "project12/public/exercise.html", {
        "exercise": ctx, "og_title": f"{e.name} · Project12",
        "meta_description": (summary[:155].rsplit(" ", 1)[0] + "…") if len(summary) > 160 else summary})


def equipment(request):
    return render(request, "project12/public/equipment.html", {"gear": GEAR, "checks": CHECKS})


def privacy(request):
    return render(request, "project12/public/privacy.html", {"photos": settings.P12_PHOTOS})


def safety(request):
    return render(request, "project12/public/safety.html")


def terms(request):
    from accounts import terms as t
    return render(request, "project12/public/terms.html", {"terms_version": t.VERSION})


@require_GET
def health(request):
    """Liveness plus a database round trip. No version or configuration in the body."""
    try:
        with connection.cursor() as c:
            c.execute("SELECT 1")
            ok = c.fetchone() == (1,)
    except Exception:  # noqa: BLE001
        ok = False
    return JsonResponse({"ok": ok}, status=200 if ok else 503)
