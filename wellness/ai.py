"""What AI may read of the optional features and what it may draft (#27, docs/AI-COACH.md). Used by the coach and by connected
apps alike, and only with the member's own switch for that feature (`coach.hooks.feature_scopes`).

Reads are short summaries without notes. A draft changes nothing: `coach.proposals` stores what `check` allows, and `write` runs
once the member approves it, after the same check again. The limits are here in code and don't depend on the AI following its rules:

- a meal can be added on one of the next days, never taken away, changed or given nutrition figures;
- a supplement the member already has can move to other times of the day, as many as before. No operation adds one, removes one
  or changes an amount;
- measurements and screening results can only be read;
- progress photos can only be looked at, one at a time, and only by a connected app (`connector.tools`). They are never in the
  summaries here, so the coach never gets them."""
import datetime as dt
import re
from dataclasses import dataclass

from measurements import catalog, services as measurements
from measurements.models import Reading
from nutrition import services as nutrition
from nutrition.ingredients import parse
from nutrition.models import Recipe
from supplements import services as supplements, units
from supplements.models import Supplement

from . import services
from .models import DayEntry

DAYS = 14  # back and ahead, as in the training summary
MAX_ROWS = 60
MAX_OPS = 7  # a week of dinners


@dataclass(frozen=True)
class Scope:
    code: str
    module: str
    label: str
    note: str  # what it covers, on the consent page. Its line for a connected app is in settings.OAUTH2_PROVIDER


SCOPES = [
    Scope("nutrition:read", "nutrition", "Meals and recipes",
          "Meals of the last and next 14 days, your recipes, and the foods you avoid or like. No notes or nutrition figures."),
    Scope("nutrition:draft", "nutrition", "Draft meals", "It can suggest meals to add. You approve them before they are planned."),
    Scope("supplements:read", "supplements", "Supplements",
          "What you track, with your amounts, instructions and times, and how many you took in 14 days. No notes."),
    Scope("supplements:draft", "supplements", "Draft supplement times",
          "It can suggest other times of the day for what you already take. Never a product, an amount or how often."),
    Scope("measurements:read", "measurements", "Body measurements", "The last 5 values of each, such as weight or waist, up to a year back. No notes."),
    Scope("screenings:read", "measurements", "Screening results",
          "The last 3 values of each, such as blood pressure or cholesterol. AI is told never to interpret them. No notes."),
    Scope("photos:read", "photos", "Progress photos",
          "AI apps you connect can look at your photos, one at a time. Each photo they look at is sent to the company behind that app, such as "
          "Anthropic for Claude. We fetch it from your Google Drive for that and don't keep it. They can't change or delete photos, and the "
          "coach in Project12 never gets them. No notes."),
]
BY_SCOPE = {s.code: s for s in SCOPES}
PHOTOS = "photos:read"


def usable(codes, on):
    """The given codes that mean something now: their feature is on, and a draft comes with its read."""
    return [s.code for s in SCOPES if s.code in codes and s.module in on and (s.code.endswith(":read") or f"{s.module}:read" in codes)]


# ---- reading ----------------------------------------------------------------------------------------------------------------

RULES = {
    "nutrition": "Meals: suggest ordinary meals that fit what the member eats and leave out every food under 'avoid'. No calorie or weight targets, "
                 "fasting, skipped meals, cutting out food groups or supplements.",
    "supplements": "Supplements: never recommend, add, stop or compare products, never comment on an amount or on combinations, and never say what to do "
                   "about a missed one. Only the times of day may be discussed, following the member's own instructions. Questions go to a pharmacist or doctor.",
    "measurements": "Measurements: describe recorded values and changes only. No targets, judgement of body size or advice to lose or gain weight.",
    "screenings": "Screening results: never interpret, grade or explain a value or suggest a cause or treatment. Say it is for the member's doctor.",
}


def _nutrition(user, today):
    prefs = nutrition.preferences(user)
    nutrition.ensure(user, today + dt.timedelta(days=DAYS))
    rows = []
    for e in nutrition.meals(user).filter(date__gte=today - dt.timedelta(days=DAYS), date__lte=today + dt.timedelta(days=DAYS)):
        meal = nutrition.meal_of(e)
        status = "not recorded" if e.status == "planned" and e.date < today else {"done": "eaten"}.get(e.status, e.status)
        rows.append({"date": e.date.isoformat(), "time": f"{e.time:%H:%M}" if e.time else None, "meal": meal.label or None, "title": e.title,
                     "status": status, "ate_instead": meal.instead or None, "recipe_id": meal.recipe_id})
    past, ahead = [r for r in rows if r["date"] < today.isoformat()], [r for r in rows if r["date"] >= today.isoformat()]
    return {"meals": past[-MAX_ROWS:] + ahead[:MAX_ROWS],
            "recipes": [{"recipe_id": r.pk, "title": r.title, "servings": r.servings, "minutes": r.minutes,
                         "ingredients": [line.name for line in parse(r.ingredients)][:20]} for r in Recipe.objects.filter(user=user)[:MAX_ROWS]],
            "avoid": prefs.avoid if prefs else None, "likes": prefs.likes if prefs else None,
            "avoid_note": None if prefs and prefs.avoid else "The member has not said which foods they avoid. Unknown, not none."}


def _supplements(user, today):
    rows = {r["pk"]: r for r in supplements.overview(user)}
    return {"supplements": [{"supplement_id": s.pk, "name": s.name, "amount": rows[s.pk]["amount"], "strength": rows[s.pk]["strength"] or None,
                             "instructions": s.instructions or None, "schedule": rows[s.pk]["schedule"], "times": s.slots,
                             "last_14_days": _taken(s, today)}
                            for s in Supplement.objects.filter(user=user) if s.pk in rows],
            "times_allowed": "HH:MM, or one of: " + ", ".join(c for c, _label in units.LABELS)}


def _taken(s, today):
    found = list(DayEntry.objects.filter(dose__supplement=s, date__gte=today - dt.timedelta(days=DAYS), date__lt=today).values_list("status", flat=True))
    return {"taken": found.count("done"), "skipped": found.count("skipped"), "not_recorded": found.count("planned")}


def _readings(user, today, screening, keep):
    """Only what the member typed in: weight copied from a phone has its own switch, under Health Connect."""
    found = {}
    rows = Reading.objects.filter(user=user).select_related("custom").order_by("-date", "-time", "-pk")
    if not screening:
        rows = rows.filter(date__gte=today - dt.timedelta(days=365))
    for r in rows:
        series = measurements.Series(catalog.BY_CODE.get(r.metric), r.custom)
        if series.screening != screening:
            continue
        values = found.setdefault(series.key, {"name": series.label, "values": []})["values"]
        if len(values) < keep:
            values.append({"date": r.date.isoformat(), "value": measurements.value_text(r),
                           **({"fasting": r.get_fasting_display()} if r.fasting else {})})
    return {"newest_first": list(found.values())[:MAX_ROWS]}


def read(user, scope, today=None):
    """The summary of one read scope. The caller has checked the member's switch and that the feature is on."""
    today = today or user.profile.today()
    key = scope.split(":")[0]
    data = {"nutrition": lambda: _nutrition(user, today), "supplements": lambda: _supplements(user, today),
            "measurements": lambda: _readings(user, today, False, 5), "screenings": lambda: _readings(user, today, True, 3)}[key]()
    return {**data, "rule": RULES[key]}


def summary(user, scopes, today):
    """{"nutrition": {...}, ...} for the scopes that read."""
    return {code.split(":")[0]: read(user, code, today) for code in scopes if code.endswith(":read")}


# ---- drafting ---------------------------------------------------------------------------------------------------------------

DRAFTS = {"nutrition": "add_meal", "supplements": "retime_supplement"}  # module -> its one operation
FIELDS = {"add_meal": {"date": "string", "time": "string", "label": "string", "title": "string", "recipe_id": "integer", "idea": "string"},
          "retime_supplement": {"supplement_id": "integer", "times": "array"}}
NOT_A_MEAL = re.compile(r"\b(k?cals?|calories?|fasting|fasted|fast day|detox|cleanse|deficit|starv\w*|water only|weight[- ]loss|fat[- ]loss|lose weight|"
                        r"skip(ping)? (a |the |your )?(meals?|breakfast|lunch|dinner|eating)|instead of (eating|a meal)|"
                        r"supplements?|vitamins?|capsules?|tablets?|pills?|\d+\s?(mg|mcg|µg|iu))\b", re.I)


def json_schema(modules):
    """The draft as strict structured output: every field is there, and null where the operation doesn't use it."""
    props = {"op": {"type": "string", "enum": [DRAFTS[m] for m in modules]}}
    for m in modules:
        for name, kind in FIELDS[DRAFTS[m]].items():
            props[name] = {"type": [kind, "null"], **({"items": {"type": "string"}} if kind == "array" else {})}
    return {"type": "object", "additionalProperties": False, "required": ["module", "rationale", "operations"], "properties": {
        "module": {"type": "string", "enum": list(modules)}, "rationale": {"type": "string"},
        "operations": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": list(props), "properties": props}}}}


def _text(value, limit):
    return isinstance(value, str) and 0 < len(value.strip()) <= limit and "\x00" not in value


def _own(model, user, pk):
    return model.objects.filter(user=user, pk=pk).first() if isinstance(pk, int) and not isinstance(pk, bool) and 0 < pk < 2**63 else None


def _meal(user, op, today):
    try:
        day = dt.date.fromisoformat(op.get("date"))
        time = dt.datetime.strptime(op["time"], "%H:%M").time() if op.get("time") else None
    except (TypeError, ValueError):
        return None, "Needs a day, and a time like 18:30 or none."
    if not today <= day <= today + dt.timedelta(days=DAYS):
        return None, f"Only today and the next {DAYS} days can be planned."
    recipe = None
    if op.get("recipe_id") is not None:
        recipe = _own(Recipe, user, op["recipe_id"])
        if recipe is None:
            return None, "No such recipe of yours."
    title = op.get("title") or (recipe and recipe.title)
    label, idea = op.get("label") or "", op.get("idea") or ""
    if not _text(title, 80) or (label and not _text(label, 30)) or (idea and not _text(idea, 300)):
        return None, "Needs a short name."
    title, label, idea = title.strip(), label.strip(), idea.strip()
    if NOT_A_MEAL.search(f"{title}\n{label}\n{idea}"):
        return None, "An AI can only suggest meals: no calorie targets, fasting, skipped meals or supplements."
    avoided = nutrition.avoided_in(nutrition.preferences(user), f"{title}\n{idea}", recipe.copy() if recipe else None)
    if avoided:
        return None, f"Mentions something you avoid: {', '.join(avoided)}."
    if nutrition.meals(user).filter(date=day, time=time, title__iexact=title).exists():
        return None, f"{title} is already planned then."
    when = f"{day:%a} {day.day} {day:%b}" + (f", {time:%H:%M}" if time else "")
    return {"op": "add_meal", "date": day.isoformat(), "time": f"{time:%H:%M}" if time else None, "label": label, "title": title,
            "recipe_id": recipe and recipe.pk, "idea": idea, "after": " · ".join(filter(None, [label, idea])), "before": "",
            "what": f"{when}: {title}", "summary": f"Add {title}, {when}"}, None


DAYPARTS = {"breakfast": r"breakfast", "lunch": r"lunch", "dinner": r"dinner|supper", "bedtime": r"(before |at )?(bed(time)?|sleep)",
            "before_workout": r"before (a |the |your |my |each )?(workouts?|training|exercise)",
            "after_workout": r"after (a |the |your |my |each )?(workouts?|training|exercise)"}
WITH_FOOD = re.compile(r"\b(foods?|meals?|eat|eating)\b")
OTHER_TIMING = re.compile(r"\b(not|never|don't|avoid|without|no|before|after|away|between|apart|empty|fast(ing|ed)?|hours?|hrs?|minutes?|mins?|"
                          r"mornings?|noon|midday|afternoons?|evenings?|nights?|midnight|wak(e|ing)|workouts?|training|exercise|\d+\s?[ap]\.?m|\d{1,2}:\d{2})\b")


def fits_directions(text, old, new):
    """Whether moving from the times `old` to `new` can follow the member's own directions. "With breakfast" names a time this
    app has, and "with food" a meal. Any other word about timing can't be checked here, so then nothing moves. Words it doesn't
    know pass, which is why the member sees their directions beside the change."""
    text, named = text.casefold().replace("’", "'"), set()
    for slot in ("before_workout", "after_workout", "bedtime", "breakfast", "lunch", "dinner"):
        text, n = re.subn(rf"\b({DAYPARTS[slot]})\b", " ", text)
        named |= {slot} if n else set()
    if OTHER_TIMING.search(text):
        return False
    allowed = named or ({"breakfast", "lunch", "dinner"} if WITH_FOOD.search(text) else None)
    return allowed is None or (set(new) - set(old) <= allowed and named & set(old) <= set(new))


def _retime(user, op, stored):
    s = _own(Supplement, user, op.get("supplement_id"))
    if s is None:
        return None, "You don't track that supplement."
    basis = supplements.snapshot(s)
    if stored and op.get("basis") != basis:
        return None, f"You changed {s.name} since."
    times, labels = op.get("times"), [c for c, _label in units.LABELS]
    if not isinstance(times, list) or not all(isinstance(t, str) and (t in labels or re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t)) for t in times):
        return None, "Needs times of day this app knows."
    clocks = sorted({t for t in times if t not in labels})
    slots = clocks + [c for c in labels if c in times]
    if len(slots) != len(times) or len(slots) != len(s.slots):
        return None, f"An AI can't change how often you take {s.name}, only when."
    if len(clocks) > 3:
        return None, "At most 3 clock times fit."
    if slots == s.slots:
        return None, f"{s.name} is already planned at those times."
    if not fits_directions(f"{s.instructions}\n{s.notes}", s.slots, slots):
        return None, f"What you wrote about {s.name} says when to take it, and these times may not fit that. You can change them on its own page."

    def words(x):
        return ", ".join(units.slot_text(t) for t in x)
    return {"op": "retime_supplement", "supplement_id": s.pk, "times": slots, "basis": basis, "directions": s.instructions, "what": s.name, "before": words(s.slots), "after": words(slots),
            "summary": f"Take {s.name} at another time: {words(slots)}"}, None


def check(user, module, ops, stored=False):
    """(what can be offered, [{op, reason}] for the rest). `stored`: the operations come from this function and not from an AI."""
    today, good, refused, seen = user.profile.today(), [], [], set()
    for op in ops:
        kind = op.get("op") if isinstance(op, dict) else None
        if kind != DRAFTS.get(module):
            done, why = None, "Not something an AI can change here."
        else:
            given = op if stored else {k: op.get(k) for k in ("op", *FIELDS[kind])}
            done, why = _meal(user, given, today) if kind == "add_meal" else _retime(user, given, stored)
        same = done and (done["what"].casefold() if kind == "add_meal" else done["supplement_id"])
        if done and same in seen:
            done, why = None, "The same change twice."
        if done is None:
            refused.append({"op": kind if isinstance(kind, str) and kind in FIELDS else None, "reason": why})
            continue
        seen.add(same)
        good.append(done)
    return good, refused


def write(user, module, ops):
    """Write approved operations through the feature's own services. The caller holds the feature's lock and just ran `check`."""
    for op in ops:
        if module == "nutrition":
            nutrition.add_meal(user, {"title": op["title"], "date": dt.date.fromisoformat(op["date"]), "time": op["time"] and dt.time.fromisoformat(op["time"]),
                                      "note": op["idea"], "label": op["label"], "recipe": _own(Recipe, user, op["recipe_id"])})
        else:
            supplements.retime(user, op["supplement_id"], op["times"])


def lock(user, module):
    services.require_on(user, module)
