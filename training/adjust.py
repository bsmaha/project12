"""Member-approved plan changes (docs/WORKOUTS.md, Adaptation; issue #12). `suggestions()` only reads, from
`training.engine`; `decide()` applies exactly one suggestion the member accepted, after re-checking it under a
lock. Accepted changes create a new plan version and replace only future, unstarted sessions.

Suggestion kinds:
- progress / reduce: one variable of one prescription (target OR sets), from comparable evidence.
- load: the first working weight of a weighted full-body exercise, from the weight the member used (#29).
- variant: a harder or easier version of the same movement, at its starting numbers.
- stage_up / stage_down: the next stage when every entry check is met, or the previous one after repeated
  genuine misses at the floor of the key lift. Never automatic.
- maintain: the goal is reached; switch to a maintenance plan (or set a new goal in Profile).
- frequency: many missed strength days lately; offer two days a week instead of three.
- restart: two weeks or more without training; reduced restart.
Paused for pain or illness: only suggestions that make the plan easier, and accepting one never resumes it. Resuming is
the member's own choice (planner.resume), and that page offers the gentle restart itself.
"""
import datetime as dt

from django.db import IntegrityError, transaction

from accounts.models import WEEKDAY_CODES, Profile

from . import catalog, engine, library, planner
from . import stages as S
from .models import AdjustmentDecision, PlanVersion, ScheduledSession

ABSENCE_DAYS = engine.ABSENCE_DAYS
MISSED_LOOKBACK_DAYS = 28
MISSED_MIN = 4

# Kept for code that read the old global limits; the engine uses per-exercise limits from training/stages.py.
MAX_REPS, MAX_SECONDS, MAX_SETS = 15, 60, 3
MIN_REPS, MIN_SECONDS = 1, 10


class Stale(Exception):
    """The suggestion no longer matches the plan or the evidence; nothing was changed."""


def _unit_suffix(slug):
    return "s" if engine.EXERCISES.get(slug, {}).get("unit") == "seconds" else ""


def _name(slug):
    return engine.EXERCISES.get(slug, {"name": slug})["name"]


def _item_suggestions(user, versions, meta, today):
    out, floors = [], []
    template = versions[0].template
    own = engine.own_program(template)
    pain = (own or meta["inputs"].get("full_body")) and engine.pain_recent(user, today)
    # an own program can have one exercise on two days with different weights, so each group knows its own
    found = [(g[:3], False, g[3]) for g in engine.own_groups(template)] if own else [
        (p[:3], p[3], engine.load_of(template, p[0])) for p in engine.prescriptions(template)]
    for (slug, sets, target), main, load in found:
        if slug not in engine.EXERCISES or (slug in catalog.FULL_BODY and not S.full_body_released()):
            continue
        unit = engine.EXERCISES[slug].get("unit", "reps")
        since = engine.prescription_since(versions, slug, sets, target, load)
        attempts = engine.comparable(user, slug, sets, target, since, today, load)
        kinds = [engine.classify(a) for a in attempts]
        if library.takes(slug) and not load and own:
            attempts = [a for a in attempts if not a.load]  # a day that already has its weight says nothing about this one
            kind, change, why = engine.own_first_load(template, (slug, sets, target, load), attempts, meta["inputs"])
        elif library.takes(slug) and not load:
            kind, change, why = engine.decide_load(slug, attempts, meta["inputs"])
        elif own:
            kind, change, why = engine.decide_own(template, (slug, sets, target, load), kinds, meta, user.profile.session_minutes)
        else:
            kind, change, why = engine.decide_item(slug, unit, sets, target, kinds, meta, load,
                                                    engine.room_for_set(template, slug, sets, target, user.profile.session_minutes))
        if pain and (own or {slug, (change or {}).get("exercise")} & catalog.FULL_BODY) and kind in ("load", "progress", "variant_up"):
            continue  # pain anywhere lately: the optional work never steps up, whichever exercise it was
        if kind in ("hold", "ceiling"):
            continue
        if kind == "floor":
            if main:
                floors.append((slug, attempts))
            continue
        need = 1 if library.takes(slug) and not load else 2 if kind in ("reduce", "variant_down") else engine.item_limits(slug, unit, meta).get("evidence", 2)
        evidence = ",".join(str(a.session_id) for a in attempts[:need])
        name, sfx = _name(slug), _unit_suffix(slug)
        now = f"{sets} × {target}{sfx}" + (f" with {load}" if load else "")
        if own and "steps" in change:
            days = {}
            for d, _, c in change["steps"]:
                after = f"{c.get('sets', sets)} × {c.get('target', target)}{sfx}" + (f" with {c.get('load', load)}" if c.get("load", load) else "")
                days.setdefault(after, []).append(template["strength"][d]["day"].capitalize())
            next_up = next(iter(days)) if len(days) == 1 else "; ".join(f"{', '.join(v)}: {k}" for k, v in days.items())
            text = ((f"Your last {name.lower()} session without a set weight felt comfortable. Keep that as your working weight: {next_up}." if why == "comfortable" else
                     f"Your last {name.lower()} session was {'hard' if why == 'hard' else 'under target'}. Start lighter: {next_up}.") if kind == "load" else
                    f"Your last {need} {name.lower()} sessions at {now} felt comfortable, with every set at target. Next, by your program's "
                    f"rule: {next_up}." if kind == "progress" else f"The last two {name.lower()} sessions at {now} came in under target. Next: {next_up}.")
            out.append({"key": f"{kind}:{slug}:{sets}x{target}:{load.replace(' ', '') or '-'}:{evidence}", "kind": kind, "title": name, "text": text,
                        "direction": "up" if kind == "progress" else "down", "slug": slug, "sets": sets, "target": target, "change": change,
                        "base": versions[0].number})
            continue
        new = f"{change.get('sets', sets)} × {change.get('target', target)}{sfx}"
        if load or "load" in change:
            new += f" with {change.get('load', load)}"
        if kind == "load":
            text = (f"Your last {name.lower()} session felt comfortable. Keep that as your working weight: {new}. It goes up only "
                    "after more comfortable sessions, and only if you accept." if why == "comfortable" else
                    f"Your last {name.lower()} session was {'hard' if why == 'hard' else 'under target'}. Start lighter: {new}.")
        elif kind == "progress":
            what = "Add a set" if "sets" in change else "Next weight, fewer reps" if "load" in change else "One more step"
            text = (f"Your last {need} {name.lower()} sessions at {now} felt comfortable, with every set at target. "
                    f"{what}: {new}.")
        elif kind == "reduce":
            text = f"The last two {name.lower()} sessions at {now} came in under target. Next: {new}."
        else:
            other = _name(change["exercise"])
            now = f"{sets} × {target}{sfx}"
            new = f"{other} {change['sets']} × {change['target']}{_unit_suffix(change['exercise'])}"
            text = (f"{name} at {now} has felt comfortable at the top of its range. Move to the harder version: {new}."
                    if kind == "variant_up" else
                    f"{name} came in under target{' twice at its easiest numbers' if need > 1 else ''}. Switch to the easier version: {new}.")
            direction = "up" if kind == "variant_up" else "down"
            kind = "variant"
        out.append({"key": f"{kind}:{slug}:{sets}x{target}:{evidence}", "kind": kind, "title": name, "text": text,
                    "direction": direction if kind == "variant" else ("up" if kind == "progress" else "down"),
                    "slug": slug, "sets": sets, "target": target, "change": change, "base": versions[0].number})
    return out, floors


# Suggestions an AI (in-site coach #5 or a connected assistant #6) may propose accepting on the member's behalf: only
# ones that make the plan easier or gentler. A step up, a harder variant or a next stage follows the engine's own
# evidence and the member's own tap, never an AI's proposal.
AI_ACCEPTABLE = {"reduce", "restart", "stage_down", "frequency", "maintain"}


def ai_may_accept(s):
    return s["kind"] in AI_ACCEPTABLE or (s["kind"] == "variant" and s.get("direction") == "down")


def suggestions(user):
    profile = Profile.objects.get(user=user)
    if not profile.onboarded_at:
        return []
    versions = list(PlanVersion.objects.filter(user=user).order_by("-number"))
    if not versions:
        return []
    version = versions[0]
    meta = engine.meta_of(version.template, version.stage)
    meta.setdefault("inputs", engine.inputs(profile))
    today = profile.today()
    own = engine.own_program(version.template)
    if own and today.isoformat() < own["starts"]:
        return []  # the sessions until then belong to the plan before it
    answered = set(AdjustmentDecision.objects.filter(user=user).values_list("key", flat=True))
    out = []
    last_trained = (ScheduledSession.objects.filter(user=user, started_at__isnull=False)
                    .order_by("-date").values_list("date", flat=True).first())
    last_trained = last_trained or versions[-1].effective_date  # never trained yet: count from the plan's start
    if own:
        last_trained = max(last_trained, dt.date.fromisoformat(own["starts"]))
    if not profile.paused_at and (today - last_trained).days >= ABSENCE_DAYS:
        out.append({"key": f"restart:{last_trained.isoformat()}", "kind": "restart", "title": "Restart gently",
                    "text": f"It's been {(today - last_trained).days} days since your last session or the start of your plan. Missed days stay "
                            "in your history as skipped; your next three strength sessions are one set of each exercise.",
                    "base": version.number})
        return [s for s in out if s["key"] not in answered]  # nothing else until they're back
    items, floors = _item_suggestions(user, versions, meta, today)
    out += items
    status = engine.stage_status(user, today)
    n = meta["stage"]
    if status and status["decision"] == "goal_reached":
        t = status["test"]
        out.append({"key": f"maintain:{t['date'].isoformat()}:{t['count']}", "kind": "maintain", "title": "Goal reached",
                    "text": f"Your recorded check of {t['count']} meets your goal of {profile.goal_pullups}. Switch to a "
                            "maintenance plan (less volume, no more step-ups), or set a new goal in Profile.",
                    "base": version.number})
    elif own and status and status["decision"] == "ready":
        nxt = status["next"]
        out.append({"key": f"stage_up:own{own['id']}.{nxt['stage']}:v{version.number}", "kind": "stage_up",
                    "title": f"Stage {nxt['stage']} · {nxt['name']}",
                    "text": "Every check for the next stage of your program is met: " + "; ".join(c["label"] for c in status["checks"]) +
                            ". Preview below; nothing changes until you accept." + "".join(f" {x}" for x in status["notes"]),
                    "stage": nxt["stage"], "base": version.number})
    elif status and status["decision"] == "ready":
        nxt = n + 1
        out.append({"key": f"stage_up:{nxt}:v{version.number}", "kind": "stage_up", "title": f"Stage {nxt} · {S.stage(nxt)['name']}",
                    "text": "Every check for the next stage is met: " + "; ".join(c["label"] for c in status["checks"]) +
                            ". Preview below; nothing changes until you accept.",
                    "stage": nxt, "base": version.number})
    if floors and n > 1 and not engine.pain_recent(user, today):
        slug, attempts = floors[0]
        evidence = ",".join(str(a.session_id) for a in attempts[:2])
        prev = n - 1
        out.append({"key": f"stage_down:{prev}:{slug}:{evidence}", "kind": "stage_down",
                    "title": f"Back to Stage {prev} · {S.stage(prev)['name']}",
                    "text": f"{_name(slug)} came in under target twice at its easiest numbers. Going back a stage for a "
                            "while is a normal part of training, not a setback.", "stage": prev, "base": version.number})
    freq = None if own else _frequency_suggestion(user, profile, today, version)
    if freq:
        out.append(freq)
    return [s for s in out if s["key"] not in answered and (not profile.paused_at or ai_may_accept(s))]


def _spread_pair(days):
    """From three non-adjacent training days, the two furthest apart (keeps recovery spacing)."""
    idx = sorted(WEEKDAY_CODES.index(d) for d in days)
    best = max(((a, b) for i, a in enumerate(idx) for b in idx[i + 1:]), key=lambda p: min(p[1] - p[0], 7 - (p[1] - p[0])))
    return [WEEKDAY_CODES[i] for i in best]


def _frequency_suggestion(user, profile, today, version):
    days = profile.strength_day_list
    if len(days) <= S.MIN_DAYS:
        return None
    since = today - dt.timedelta(days=MISSED_LOOKBACK_DAYS)
    past = ScheduledSession.objects.filter(user=user, kind="strength", date__gte=since, date__lt=today)
    if profile.paused_at:  # days during the pause weren't missed
        past = past.filter(date__lt=profile.paused_at.astimezone(profile.tz).date())
    total = past.count()
    missed = past.filter(started_at__isnull=True).exclude(status_reason__in=["pain", "unwell", "paused"]).count()
    if missed < MISSED_MIN or missed * 2 < total:
        return None
    pair = _spread_pair(days)
    # one question per plan version: "keep my days" is not asked again tomorrow
    return {"key": f"frequency:v{version.number}:{",".join(days)}", "kind": "frequency", "title": "Two training days a week?",
            "text": f"{missed} of your last {total} strength days didn't happen. That's real life, not a failure. "
                    f"Training {pair[0].capitalize()} and {pair[1].capitalize()} instead keeps the same rest between "
                    "sessions; nothing missed is made up.", "change": {"strength_days": pair}, "base": version.number}


def preview(user, suggestion):
    """(before, after) day descriptions for a suggestion that changes the template, else (None, None)."""
    version = planner.latest_version(user)
    after = _new_template(user, version, suggestion)
    if after is None:
        return None, None
    return engine.describe(version.template), engine.describe(after)


def _new_template(user, version, s):
    if s["kind"] in ("progress", "reduce", "variant", "load"):
        return engine.apply_change(version.template, s["slug"], s["sets"], s["target"], s["change"])
    if s["kind"] == "stage_up" and engine.own_program(version.template):
        from . import programs
        return programs.next_stage(user, version)
    if s["kind"] in ("stage_up", "stage_down"):
        return engine.stage_template(user, s["stage"])
    if s["kind"] == "maintain":
        n = engine.meta_of(version.template, version.stage)["stage"]
        return engine.stage_template(user, n, mode="maintain")
    if s["kind"] == "frequency":
        inp = engine.inputs(user.profile, days=s["change"]["strength_days"])
        m = engine.meta_of(version.template, version.stage)
        return engine.build(inp, n=m["stage"], mode=m["mode"], carry=version.template)
    return None


SOURCES = {"stage_up": "stage", "stage_down": "stage", "maintain": "stage", "frequency": "settings"}


@transaction.atomic
def decide(user, key, accept):
    """Accept or dismiss one current suggestion. Re-checks it under a lock; a stale or answered one changes nothing."""
    planner.withdraw_full_body(user)
    user.profile = profile = Profile.objects.select_for_update().get(user=user)  # new training days count for the rebuilt calendar too
    current = {s["key"]: s for s in suggestions(user)}
    s = current.get(key)
    if s is None:
        raise Stale("This suggestion no longer applies. Nothing was changed.")
    version = None
    if accept:
        today = profile.today()
        if s["kind"] == "restart":
            planner.restart(user, reduced=True, reason="absence")
        else:
            latest = planner.latest_version(user)
            if latest.number != s["base"]:
                raise Stale("Your plan changed since this was suggested. Nothing was changed.")
            if s["kind"] == "frequency":
                profile.strength_days = ",".join(s["change"]["strength_days"])
                profile.save(update_fields=["strength_days"])
            template = _new_template(user, latest, s)
            stage = (engine.own_program(template) or engine.meta_of(template, latest.stage))["stage"]
            if s["kind"] == "stage_up" and engine.own_program(template):  # each stage of a file has its own training days
                profile.strength_days = ",".join(d["day"] for d in template["strength"])
                profile.save(update_fields=["strength_days"])
            version = planner.new_version(user, template, SOURCES.get(s["kind"], "adjust"), today, rationale=s["text"],
                                          stage=stage)
            planner.regenerate(user, version, today)
    try:
        with transaction.atomic():
            AdjustmentDecision.objects.create(user=user, key=key, decision="accepted" if accept else "dismissed",
                                              plan_version=version)
    except IntegrityError:
        raise Stale("Already answered. Nothing was changed.") from None
    return version
