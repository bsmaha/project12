from django.conf import settings
from django.db import connection
from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.templatetags.static import static
from django.urls import reverse
from django.views.decorators.http import require_GET

from community import by_mail
from core import features, launch
from training import catalog, shared, stages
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
    {"name": "High bar", "use": "Scapular pulls, then assisted and strict pull-ups", "needed_from": "Week 3–4, if overhead is comfortable", "alternative": "You stay in Stage 1, with rows"},
    {"name": "Step or box", "use": "Foot support under the high bar, and stepping up for slow lowering", "needed_from": "Stage 2", "alternative": ""},
    {"name": "Rings or straps", "use": "Rows that let your wrists turn", "needed_from": "Optional", "alternative": "A low bar"},
]
FULL_BODY_GEAR = [
    {"name": "Dumbbells or a kettlebell", "use": "Squats, deadlifts, rows and carries; presses need a pair of dumbbells", "needed_from": "Optional, full-body training",
     "alternative": "Versions without weights, or a band for rows"},
    {"name": "Flat bench", "use": "Dumbbell bench press", "needed_from": "Optional, full-body training", "alternative": "The same press from the floor"},
]

CHECKS = ["Check bars, anchors and straps before every session.", "Make sure a bar is secure before you put weight on it.",
          "Dry hands and a dry bar; no wet or icy equipment.", "No jumping into hangs and no kipping.",
          "Nothing here is a structural certification: if you're unsure about a structure, don't use it."]

RULES = [("Two or more similar sessions felt comfortable, with no symptoms the next day", "The app suggests increasing one thing a little"),
         ("A session was hard but you finished", "Repeat it"),
         ("You couldn't finish the sets", "Repeat or reduce"),
         ("Something hurt", "Stop that exercise and pause the plan until you've reviewed it")]


@require_GET
def web_manifest(request, name="Project12"):
    """The name and icon a phone uses for a shortcut on its home screen. It opens in the browser, as the site does: signing in and
    Google Drive work the same there, and nothing is kept offline."""
    icons = [("icon-192", 192, "any"), ("icon-512", 512, "any"), ("icon-maskable-512", 512, "maskable")]
    return JsonResponse({
        "id": reverse("today"), "name": name, "short_name": name, "start_url": reverse("today"), "scope": "/", "display": "browser",
        "theme_color": "#0057B7", "background_color": "#FFFFFF",
        "icons": [{"src": static(f"project12/img/{file}.png"), "sizes": f"{n}x{n}", "type": "image/png", "purpose": purpose} for file, n, purpose in icons],
    }, content_type="application/manifest+json")


def home(request):
    ctx = {"equipment_rows": EQUIPMENT_ROWS, "ladder_middle": range(9, 1, -1), "groups": features.groups(), "own": settings.P12_OWN_PROGRAM}
    if settings.P12_OWN_PROGRAM:
        ctx |= launch.HOME_WITH_OWN_PROGRAM | {"og_image": launch.og_image("og-card-own.png")}
    return render(request, "project12/public/home.html", ctx)


def program(request):
    t = catalog.STAGE1_TEMPLATE
    offered = list(catalog.public(Exercise.objects).order_by("name"))
    names = {e.slug: e.name for e in offered}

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
    # what each stage brings in, so this page and the library always tell the same story
    steps = [{**st, "new": [e for e in offered if e.stage == st["n"] and e.slug not in catalog.FULL_BODY],
              "new_full_body": [e for e in offered if e.stage == st["n"] and e.slug in catalog.FULL_BODY]} for st in catalog.STAGES]
    full_body = [{"title": d["title"], "items": [names[i["exercise"]] for i in d["items"]]}
                 for d in stages.day_specs(1, 3, full_body=True)] if stages.full_body_released() else []
    return render(request, "project12/public/program.html", {"week": week, "stages": steps, "rules": RULES, "full_body": full_body,
        "own_program": settings.P12_OWN_PROGRAM, "sharing": shared.released(),
        "shared": [{"x": x, "facts": shared.facts(x.data)} for x in shared.public()[:60]]})


def exercises(request):
    current = request.GET.get("pattern", "")
    order = [value for value, _ in PATTERNS]
    if current not in order:
        current = ""
    found = catalog.public(Exercise.objects)
    if current:
        found = found.filter(pattern=current)
    approved = set(ExerciseVideo.objects.filter(review_state="approved").values_list("exercise_id", flat=True))
    # the order the filter lists the movements in, then by stage, the core program first
    found = sorted(found, key=lambda e: (order.index(e.pattern) if e.pattern in order else len(order), e.stage, e.slug in catalog.FULL_BODY, e.name))
    items = [{"slug": e.slug, "name": e.name, "pattern": e.pattern, "stage_label": f"Stage {e.stage}", "blurb": e.summary,
              "equipment_label": e.equipment_label, "full_body": e.slug in catalog.FULL_BODY, "video": e.pk in approved} for e in found]
    return render(request, "project12/public/library.html", {"exercises": items, "patterns": PATTERNS, "current_pattern": current,
                                                             "full_body": any(i["full_body"] for i in items)})


def exercise(request, slug):
    e = catalog.public(Exercise.objects).filter(slug=slug).first()
    if e is None:
        raise Http404
    ctx = {"pk": e.pk, "slug": e.slug, "name": e.name, "summary": e.summary, "reviewed": e.review_status == "reviewed", "full_body": e.slug in catalog.FULL_BODY, "pattern": e.pattern, "stage_label": f"Stage {e.stage}",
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
    return render(request, "project12/public/equipment.html", {"gear": GEAR + (FULL_BODY_GEAR if stages.full_body_released() else []), "checks": CHECKS})


def privacy(request):
    return render(request, "project12/public/privacy.html", {"photos": settings.P12_PHOTOS, "own": settings.P12_OWN_PROGRAM, "shared": shared.released(), "alcohol": settings.P12_ALCOHOL, "community": settings.P12_COMMUNITY, "by_mail": by_mail.is_on()})


def safety(request):
    return render(request, "project12/public/safety.html")


def terms(request):
    from accounts import terms as t
    return render(request, "project12/public/terms.html", {"terms_version": t.VERSION, "parts": t.parts()})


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
