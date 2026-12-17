"""The deterministic training engine (issue #12). No AI, no wearable data, no calendar-driven progression.

Two halves:
- **Prescription** (pure functions over `catalog` + `stages` data): personalization inputs → stage → a plan
  template fitted to the member's days, minutes and equipment, with a plain-language rationale. Same inputs, same
  template, always.
- **Feedback** (reads the database, writes nothing): comparable evidence per prescription, one-variable
  progression or reduction, stage entry/exit checks with reason codes, and the decision shown on Plan.

Writes happen only in `adjust.decide()` (member-approved suggestions) and the settings preview, through
`planner`, so history is never rewritten. Rules and their sources: docs/TRAINING-ENGINE.md.
"""
import copy
import datetime as dt
import math

from . import catalog
from . import stages as S

TEMPLATE_SCHEMA = "project12.template.v2"
WARMUP_S, SETUP_S, REP_S = 180, 30, 3  # session estimate: warm-up, moving between exercises, seconds per rep
WINDOW_DAYS = 28  # evidence older than this is stale
PAIN_LOOKBACK_DAYS = 14
ABSENCE_DAYS = 14
EXERCISES = {e["slug"]: e for e in catalog.EXERCISES}
ALTERNATIVES = {}
for _a, _b, _note in catalog.ALTERNATIVES:
    if EXERCISES[_a].get("unit", "reps") == EXERCISES[_b].get("unit", "reps"):  # same unit: the dose carries over
        ALTERNATIVES.setdefault(_a, []).append(_b)


# ---- inputs ---------------------------------------------------------------------------------------------------------

def inputs(profile, **override):
    """The versioned personalization inputs. Stored in every plan version's template, so a plan is explainable later."""
    d = {"baseline": profile.current_pullups if profile.pullups_known else None,
         "goal": int(profile.goal_pullups),
         "aspiration_date": profile.target_date.isoformat() if profile.target_date else None,
         "experience": profile.experience or "new", "days": list(profile.strength_day_list),
         "minutes": int(profile.session_minutes), "equipment": sorted(profile.equipment or []),
         "overhead_restricted": bool(profile.gentle_start)}
    d.update(override)
    d["equipment"] = sorted(d["equipment"])
    return d


def meta_of(template, fallback_stage=1):
    m = (template or {}).get("meta") or {}
    return {"stage": int(m.get("stage") or fallback_stage), "mode": m.get("mode") or "build", **{
        k: v for k, v in m.items() if k not in ("stage", "mode")}}


# ---- what a member can do -------------------------------------------------------------------------------------------

def usable(slug, inp):
    e = EXERCISES.get(slug)
    if e is None:
        return False
    if e.get("overhead") and inp["overhead_restricted"]:
        return False
    need = e.get("equipment_any") or []
    return not need or bool(set(need) & set(inp["equipment"]))


def resolve(slug, inp):
    """The exercise itself, or its first approved alternative the member can do safely; None = omit (no improvising)."""
    for c in [slug] + ALTERNATIVES.get(slug, []):
        if usable(c, inp):
            return c
    return None


def stage_gates(n, inp):
    """[(code, status, detail)] for the safety and equipment requirements of stage n (met | blocked)."""
    st = S.stage(n)
    out = []
    missing = [c for c in st["needs_equipment"] if c not in inp["equipment"]]
    out.append(("equipment", "blocked" if missing else "met",
                "Needs " + ", ".join(_equipment_label(c) for c in missing) if missing else "Equipment available"))
    if st["overhead"]:
        out.append(("overhead", "blocked" if inp["overhead_restricted"] else "met",
                    "Your safety answers rule out hanging and overhead pulling for now. Get it assessed; then update "
                    "your answers." if inp["overhead_restricted"] else "No overhead restriction"))
    return out


def _equipment_label(code):
    from accounts.models import EQUIPMENT_LABELS
    return EQUIPMENT_LABELS.get(code, code).lower()


def suggested_stage(inp):
    """Where the baseline alone would put someone (before safety, equipment and review gates)."""
    b = inp["baseline"]
    if b is None or b == 0:
        return 1
    if b <= 2:
        return 3
    if b <= 5:
        return 4
    return 5


def entry_stage(inp, active=None):
    """(stage, reasons). Conservative: unknown or zero → foundations; a later stage only when its safety and
    equipment gates are met and it has been reviewed (active). Never a max test."""
    active = active or S.active_stages()
    want = suggested_stage(inp)
    reasons = []
    if inp["baseline"] is None:
        reasons.append("You weren't sure of your pull-up count, so you start with foundations rather than guessing.")
    elif want == 1:
        reasons.append("Starting from zero strict pull-ups, foundations come first.")
    n = want
    while n > 1 and any(s == "blocked" for _, s, _ in stage_gates(n, inp)):
        n -= 1
    if n < want:
        blocked = [d for _, s, d in stage_gates(want, inp) if s == "blocked"]
        reasons.append(f"Your count suggests Stage {want}, but: " + " ".join(blocked))
    if n == 2 and want > 2:  # stage 2 needs the step; with a bar but no step, stage 3+ is still safe
        pass
    top = max(active)
    if n > top:
        reasons.append(f"Your level suggests Stage {n}. Stages after {top} are awaiting a qualified program review, "
                       f"so you start at Stage {top}.")
        n = top
    return n, reasons


# ---- prescription ---------------------------------------------------------------------------------------------------

def item_limits(slug, unit, meta):
    lim = dict(S.limits(slug, unit))
    if slug == "pull-up" and meta.get("stage") == 5:
        goal = int((meta.get("inputs") or {}).get("goal") or 12)
        lim["hi"] = max(4, min(10, math.ceil(goal * 0.6)))
        lim["max_sets"] = 5 if goal >= 10 else 4
    return lim


def item_seconds(it):
    e = EXERCISES[it["exercise"]]
    per = 2 if e.get("per_side") else 1
    work = (it["target"] if e.get("unit") == "seconds" else it["target"] * REP_S) * per
    rest = it.get("rest_seconds") or e.get("default_rest_seconds", 75)
    return it["sets"] * work + (it["sets"] - 1) * rest + SETUP_S


def day_seconds(items):
    return WARMUP_S + sum(item_seconds(i) for i in items)


def _first_prescription(slug, sets, target, n, inp, mode):
    """Personalize the starting numbers of one item. Only the stage's own key lift and the experience level move them."""
    unit = EXERCISES[slug].get("unit", "reps")
    lim = item_limits(slug, unit, {"stage": n, "inputs": inp})
    b, goal = inp["baseline"], inp["goal"]
    if slug in ("low-bar-row", "ring-row") and n == 1 and inp["experience"] == "regular":
        target = 8  # trains regularly: start mid-range, not at the floor
    if slug == "pull-up" and b:
        # submaximal: about half the self-reported count, never more than one below it
        target = max(1, min(b - 1 if b > 1 else 1, int(b * 0.5 + 0.5)))
        if n >= 4 and goal < 6:
            sets = max(lim["min_sets"], sets - 1)  # a small goal needs less volume
    if mode == "maintain" and slug == "pull-up":
        sets = lim["min_sets"]
        target = max(1, min(target, math.ceil(goal * 0.5)))
    target = max(lim["lo"], min(lim["hi"], target))
    sets = max(lim["min_sets"], min(lim["max_sets"], sets))
    return sets, target


def build(inp, n=None, mode="build", carry=None):
    """A complete plan template for the inputs. `carry` (a previous template) keeps progress already earned on
    exercises that stay in the plan, so changing days or minutes never resets someone to the floor."""
    reasons = []
    if n is None:
        n, reasons = entry_stage(inp)
    if inp["baseline"] is not None and inp["baseline"] >= inp["goal"] and mode == "build" and carry is None:
        mode = "maintain"
        reasons.append(f"You can already do {inp['baseline']}, which meets your goal of {inp['goal']}: this is a maintenance "
                       "plan. Set a higher goal any time.")
    st = S.stage(n)
    freq = max(S.MIN_DAYS, min(S.MAX_DAYS, len(inp["days"]) or 3))
    days_spec = st["days2"] if freq == 2 else st["days3"]
    carried = {}
    for kind in ("strength",):
        for day in (carry or {}).get(kind, []):
            for it in day.get("items", []):
                carried.setdefault(it["exercise"], (int(it["sets"]), int(it["target"])))
    omitted, strength, minutes = [], [], []
    budget = inp["minutes"] * 60
    for spec in days_spec:
        items = []
        for raw in spec["items"]:
            slug = resolve(raw["exercise"], inp)
            if slug is None:
                omitted.append({"exercise": raw["exercise"], "why": "equipment or safety"})
                continue
            if any(i["exercise"] == slug for i in items):
                continue
            sets, target = _first_prescription(slug, int(raw["sets"]), int(raw["target"]), n, inp, mode)
            if slug in carried:
                sets, target = carried[slug]
                lim = item_limits(slug, EXERCISES[slug].get("unit", "reps"), {"stage": n, "inputs": inp})
                target = max(lim["lo"], min(lim["hi"], target))
                sets = max(lim["min_sets"], min(lim["max_sets"], sets))
                if mode == "maintain" and slug == "pull-up":
                    sets = lim["min_sets"]
            it = {"exercise": slug, "sets": sets, "target": target}
            for k in ("from_week", "main", "required"):
                if raw.get(k):
                    it[k] = raw[k]
            items.append(it)
        items = _fit(items, budget, omitted)
        strength.append({"title": spec["title"], "items": items, "minutes": math.ceil(day_seconds(items) / 60)})
        minutes.append(strength[-1]["minutes"])
    mobility = []
    for spec in S.MOBILITY:
        its = [dict(i) for i in spec["items"] if resolve(i["exercise"], inp)]
        if its:
            mobility.append({"title": spec["title"], "items": its, "minutes": 10})
    seen, uniq = set(), []
    for o in omitted:
        if o["exercise"] not in seen and not any(o["exercise"] == i["exercise"] for d in strength for i in d["items"]):
            seen.add(o["exercise"])
            uniq.append(o)
    return {"schema": TEMPLATE_SCHEMA,
            "meta": {"stage": n, "mode": mode, "rules": S.RULES_VERSION, "inputs": inp, "frequency": freq,
                     "minutes": minutes, "reasons": reasons, "omitted": uniq, "review": st["review"]},
            "strength": strength, "mobility": mobility}


def _fit(items, budget, omitted):
    """Keep the key lift and required items; add the rest in priority order while they fit; if still over, trim sets
    (never below the minimum) from the end. Cutting volume, not cramming it."""
    keep = [i for i in items if i.get("main") or i.get("required")]
    for it in items:
        if it in keep:
            continue
        trial = [x for x in items if x in keep or x is it]
        if day_seconds(trial) <= budget:
            keep.append(it)
        else:
            omitted.append({"exercise": it["exercise"], "why": "time"})
    keep = [i for i in items if i in keep]  # original priority order
    for it in reversed(keep):
        lim = S.limits(it["exercise"], EXERCISES[it["exercise"]].get("unit", "reps"))
        while day_seconds(keep) > budget and it["sets"] > lim["min_sets"]:
            it["sets"] -= 1
    return keep


def rationale(template, profile_today=None):
    """Plain-language lines explaining a template: stage and why, schedule, time, what was left out, what's next."""
    m = meta_of(template)
    st = S.stage(m["stage"])
    inp = m.get("inputs") or {}
    lines = [f"Stage {m['stage']} · {st['name']}" + (" (maintenance)" if m["mode"] == "maintain" else "") + "."]
    lines += m.get("reasons") or []
    days = inp.get("days") or []
    if days:
        lines.append(f"{len(days)} strength days a week ({', '.join(d.capitalize() for d in days)}), never two in a row. "
                     "The other days are mobility or rest.")
    mins = m.get("minutes") or []
    if mins:
        lo, hi = min(mins), max(mins)
        lines.append(f"About {lo}{'–' + str(hi) if hi != lo else ''} minutes per strength session, including a 3-minute "
                     f"warm-up and rests (you asked for {inp.get('minutes')}).")
    left = [EXERCISES[o["exercise"]]["name"] for o in m.get("omitted") or [] if o["exercise"] in EXERCISES]
    if left:
        lines.append("Left out to fit your time, equipment or safety answers: " + ", ".join(left) + ".")
    if st["review"] == "draft":
        lines.append("This stage's prescriptions are a draft awaiting review by a qualified exercise professional.")
    lines.append("To move on: " + st["next"])
    return lines


def items_of(template, kind="strength"):
    return [it for day in (template or {}).get(kind, []) for it in day.get("items", [])]


def describe(template):
    """Per day: title, minutes and 'Exercise sets × target' strings, for previews."""
    out = []
    for day in (template or {}).get("strength", []):
        rows = []
        for it in day.get("items", []):
            e = EXERCISES.get(it["exercise"], {"name": it["exercise"]})
            unit = "s" if e.get("unit") == "seconds" else ""
            rows.append(f"{e['name']} {it['sets']} × {it['target']}{unit}")
        out.append({"title": day.get("title", ""), "minutes": day.get("minutes"), "rows": rows})
    return out


# ---- feedback: comparable evidence -------------------------------------------------------------------------------------

def classify(a):
    """One finished attempt at a prescription → comfortable | hard | under | incomplete | pain."""
    s = a.session
    sets = [x for x in a.sets.all() if not x.is_extra]
    if a.stop_reason == "pain" or s.discomfort == "stopped" or s.next_day_feeling == "pain":
        return "pain"
    if len(sets) < a.sets_planned or any(x.status in ("pending", "skipped", "stopped") or x.actual is None for x in sets):
        return "incomplete"  # not evidence either way: no penalty, no credit
    if any(x.actual < x.target for x in sets):
        return "under"
    if s.difficulty not in ("easy", "moderate", "hard"):
        return "incomplete"  # no rating, no credit for a step up
    if s.difficulty == "hard" or s.discomfort == "mild" or s.next_day_feeling == "sore":
        return "hard"
    return "comfortable"


def prescription_since(versions, slug, sets, target):
    """The earliest plan version number of the unbroken run in which (slug, sets, target) has been prescribed.
    Evidence from before a change is never reused after it (observation window)."""
    since = None
    for v in versions:  # newest first
        if any(i["exercise"] == slug and int(i["sets"]) == sets and int(i["target"]) == target for i in items_of(v.template)):
            since = v.number
        else:
            break
    return since


def comparable(user, slug, sets, target, since, today):
    """Finished attempts at exactly this prescription: same exercise (no swaps), same sets and target, not a shortened
    session, inside the observation window and the freshness window. Newest first."""
    from .models import SessionExercise
    return list(SessionExercise.objects.filter(
        session__user=user, exercise__slug=slug, substituted_from__isnull=True, session__finished_at__isnull=False,
        session__short=False, session__kind="strength", sets_planned=sets, target=target,
        session__plan_version__number__gte=since or 0, session__date__gte=today - dt.timedelta(days=WINDOW_DAYS),
    ).select_related("session").prefetch_related("sets").order_by("-session__date", "-session__pk"))


def decide_item(slug, unit, sets, target, kinds, meta):
    """The one-variable decision for a prescription from its comparable evidence (newest first).
    Returns (kind, change, reason): kind in progress | reduce | variant_up | variant_down | floor | ceiling | hold."""
    lim = item_limits(slug, unit, meta)
    need = lim.get("evidence", 2)
    if "pain" in kinds:
        return "hold", None, "pain"
    if len(kinds) >= need and all(k == "comfortable" for k in kinds[:need]):
        if meta.get("mode") == "maintain":
            return "hold", None, "maintain"
        if target + lim["inc"] <= lim["hi"]:
            return "progress", {"target": target + lim["inc"]}, "comfortable"
        if sets < lim["max_sets"]:
            return "progress", {"sets": sets + 1}, "comfortable"
        harder = S.ladder_step(slug, +1)
        if harder and EXERCISES[harder]["stage"] <= meta.get("stage", 1) and usable(harder, meta.get("inputs") or {}):
            hl = S.limits(harder, EXERCISES[harder].get("unit", "reps"))
            return "variant_up", {"exercise": harder, "sets": hl["min_sets"], "target": hl["lo"]}, "comfortable"
        return "ceiling", None, "comfortable"
    if len(kinds) >= 2 and kinds[0] == "under" and kinds[1] == "under":
        if target - lim["inc"] >= lim["lo"]:
            return "reduce", {"target": target - lim["inc"]}, "under"
        if sets > lim["min_sets"]:
            return "reduce", {"sets": sets - 1}, "under"
        easier = S.ladder_step(slug, -1)
        if easier and usable(easier, meta.get("inputs") or {}):
            el = S.limits(easier, EXERCISES[easier].get("unit", "reps"))
            return "variant_down", {"exercise": easier, "sets": el["min_sets"], "target": min(el["hi"], el["lo"] + 2)}, "under"
        return "floor", None, "under"
    return "hold", None, "not enough comparable evidence"


def prescriptions(template):
    """Distinct (slug, sets, target, main) prescriptions in a template, in order."""
    out = []
    for it in items_of(template):
        key = (it["exercise"], int(it["sets"]), int(it["target"]))
        if key not in [o[:3] for o in out]:
            out.append((*key, bool(it.get("main"))))
    return out


# ---- feedback: stage status ---------------------------------------------------------------------------------------------

def pain_recent(user, today):
    from .models import ScheduledSession, SessionExercise
    since = today - dt.timedelta(days=PAIN_LOOKBACK_DAYS)
    return (SessionExercise.objects.filter(session__user=user, session__date__gte=since, stop_reason="pain").exists()
            or ScheduledSession.objects.filter(user=user, date__gte=since, discomfort="stopped").exists()
            or ScheduledSession.objects.filter(user=user, date__gte=since, next_day_feeling="pain").exists()
            or ScheduledSession.objects.filter(user=user, date__gte=since, status_reason__in=["pain", "unwell"]).exists())


def latest_test(user, today, days=WINDOW_DAYS):
    from .models import PullupTest
    return PullupTest.objects.filter(user=user, date__gte=today - dt.timedelta(days=days)).exclude(
        note="Starting estimate").order_by("-date", "-pk").first()


def stage_started(versions, n):
    """The first version of the current unbroken run at stage n."""
    first = None
    for v in versions:
        if meta_of(v.template, v.stage)["stage"] == n:
            first = v
        else:
            break
    return first


def stage_status(user, today=None):
    """{stage, name, review, mode, decision, checks:[{code, status, label}], next}. Read-only.
    decision: paused | time_away | goal_reached | ready | not_yet | top | adjust | keep."""
    from .models import PlanVersion, ScheduledSession
    profile = user.profile
    today = today or profile.today()
    versions = list(PlanVersion.objects.filter(user=user).order_by("-number"))
    if not versions:
        return None
    meta = meta_of(versions[0].template, versions[0].stage)
    n = meta["stage"]
    st = S.stage(n)
    inp = inputs(profile)
    out = {"stage": n, "name": st["name"], "review": st["review"], "mode": meta["mode"], "checks": [], "next": None}
    if profile.paused_at:
        out["decision"] = "paused"
        return out
    last = ScheduledSession.objects.filter(user=user, started_at__isnull=False).order_by("-date").values_list("date", flat=True).first()
    last = last or versions[-1].effective_date
    if (today - last).days >= ABSENCE_DAYS:
        out["decision"] = "time_away"
        return out
    test = latest_test(user, today, days=90)
    if test and test.count >= inp["goal"] and meta["mode"] == "build":
        out["decision"] = "goal_reached"
        out["test"] = {"count": test.count, "date": test.date}
        return out
    ex = st["exit"]
    if ex is None or meta["mode"] == "maintain":
        out["decision"] = "top"
        return out
    nxt = n + 1
    out["next"] = {"stage": nxt, "name": S.stage(nxt)["name"]}
    checks = out["checks"]
    first = stage_started(versions, n)
    # only sessions finished in full count: partial or abandoned ones are neither credit nor penalty
    done = ScheduledSession.objects.filter(user=user, kind="strength", status="completed", finished_at__isnull=False,
                                           short=False, plan_version__number__gte=first.number).count()
    checks.append({"code": "sessions", "status": "met" if done >= ex["sessions"] else "not_yet",
                   "label": f"{min(done, ex['sessions'])} of {ex['sessions']} full strength sessions at this stage"})
    key = _key_lift(user, versions, ex, meta, today)
    test_or = ex.get("test_or")
    if test_or and test and test.count >= test_or:
        key = ("met", f"Recorded check of {test.count} strict pull-ups")
    checks.append({"code": "key_lift", "status": key[0], "label": key[1]})
    if ex.get("test"):
        ok = bool(test and test.count >= ex["test"])
        checks.append({"code": "strict_rep", "status": "met" if ok else "missing",
                       "label": f"Recorded strict pull-up check of {test.count}" if ok else
                       "Record a strict pull-up check on Progress when you feel fresh (optional, never a max effort)"})
    pain = pain_recent(user, today)
    checks.append({"code": "no_pain", "status": "blocked" if pain else "met",
                   "label": "Pain or illness in the last 14 days: no stage change" if pain else "No pain reported in the last 14 days"})
    for code, status, detail in stage_gates(nxt, inp):
        checks.append({"code": code, "status": status, "label": detail})
    reviewed = nxt in S.active_stages()
    checks.append({"code": "reviewed", "status": "met" if reviewed else "blocked",
                   "label": "Stage reviewed and available" if reviewed else
                   f"Stage {nxt} is awaiting review by a qualified exercise professional"})
    out["decision"] = "ready" if all(c["status"] == "met" for c in checks) else "not_yet"
    return out


def _key_lift(user, versions, ex, meta, today):
    """(status, label) for the stage's exit lift: met only with comfortable comparable sessions at the exit numbers."""
    cur = [it for it in items_of(versions[0].template) if it["exercise"] in ex["item"]]
    name = EXERCISES[ex["item"][0]]["name"].lower()
    goal_label = f"{name} comfortable at {ex['sets']} × {ex['target']}"
    if not cur:
        return "not_yet", f"Needs {goal_label}"
    best = max(cur, key=lambda i: (int(i["target"]) >= ex["target"] and int(i["sets"]) >= ex["sets"], int(i["target"])))
    sets, target = int(best["sets"]), int(best["target"])
    if target < ex["target"] or sets < ex["sets"]:
        return "not_yet", f"Now {sets} × {target}; needs {goal_label}"
    since = prescription_since(versions, best["exercise"], sets, target)
    kinds = [classify(a) for a in comparable(user, best["exercise"], sets, target, since, today)]
    if len(kinds) >= 2 and kinds[0] == kinds[1] == "comfortable":
        return "met", f"{EXERCISES[best['exercise']]['name']} comfortable at {sets} × {target} twice"
    return "not_yet", f"At {sets} × {target}: needs two comfortable sessions in a row"


DECISION_LABELS = {
    "paused": "Paused. Review how you feel before resuming.",
    "time_away": "Review after time away.",
    "goal_reached": "Goal reached.",
    "ready": "Ready to review the next stage.",
    "not_yet": "Not ready for the next stage yet.",
    "top": "Keep your current plan.",
    "adjust": "Adjust your next workouts.",
    "keep": "Keep your current plan.",
}


def stage_template(user, n, mode="build"):
    """The template for moving to stage n (or changing mode), keeping earned progress on shared exercises."""
    from . import planner
    prev = planner.latest_version(user)
    return build(inputs(user.profile), n=n, mode=mode, carry=prev.template if prev else None)


def apply_change(template, slug, sets, target, change):
    """A copy of the template with one prescription changed (one variable or one variant). Only items matching the
    exact prescription change, so another day's different prescription of the same exercise is untouched."""
    t = copy.deepcopy(template)
    for it in items_of(t):
        if it["exercise"] == slug and int(it["sets"]) == sets and int(it["target"]) == target:
            it.update(change)
    for day in t.get("strength", []):
        day["minutes"] = math.ceil(day_seconds(day["items"]) / 60) if all(i["exercise"] in EXERCISES for i in day["items"]) else day.get("minutes")
    return t
