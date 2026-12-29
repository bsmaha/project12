"""One set of prescription rules for every path that writes a plan or a session: the engine's own build, import
preview and apply, rollback, settings rebuilds, session materialization, manual swaps and AI drafts.

A path may be stricter, never looser. Rules: docs/TRAINING-ENGINE.md.
- Stage gate: an exercise is prescribable only if its stage is active (P12_ACTIVE_STAGES)
  and no higher than the member's own stage. Draft movements stay off while their stage is inactive.
- Bounds: sets and target within the exercise's limits for that stage.
- Units: an alternative is measured the same way as the exercise it replaces, so the dose carries over as is.
- Session budget: a strength day fits the member's session length, unless it is only the stage's own key or
  required items at their minimum sets (the engine never cuts those). Which items are key or required comes from the
  stage definitions, never from an uploaded file. A mobility day holds only mobility exercises and fits
  MOBILITY_BUDGET_S, so strength work can't land on a recovery day.
- Full-body exercises (#29) only on a server that has them released (P12_FULL_BODY, off by default), and only while the member's focus includes them. A weight is one the member listed; a file or an
  old plan can't make it heavier than the current plan's, since heavier weights come from logged sessions.
- Swaps: an alternative takes the same unit, and the dose being carried over fits its own limits.
"""
from . import catalog, engine, loads
from . import stages as S


MOBILITY_BUDGET_S = 15 * 60
MOBILITY_PATTERN = "Mobility"


def trusted_flags(stage):
    """{slug: {"main"|"required"}} from the stage's own definitions (and their approved alternatives)."""
    out = {}
    st = S.stage(stage)
    for day in (st.get("days2") or []) + (st.get("days3") or []):
        for it in day["items"]:
            flags = {f for f in ("main", "required") if it.get(f)}
            for slug in [it["exercise"]] + engine.ALTERNATIVES.get(it["exercise"], []):
                if flags:
                    out.setdefault(slug, set()).update(flags)
    return out


def first_to_drop(items, stage):
    """The index of the item a strength day that runs over time loses first: the last optional one, the week's core
    exercise after the others, never a key or required one (None). `items`: [(slug, stored item)]."""
    trusted = trusted_flags(stage)
    optional = [i for i, (slug, _) in enumerate(items) if slug not in trusted]
    return next((i for i in reversed(optional) if not items[i][1].get("weekly")), optional[-1] if optional else None)


def is_mobility(slug):
    e = engine.EXERCISES.get(slug)
    return bool(e) and e.get("pattern") == MOBILITY_PATTERN


def dose_error(slug, sets, target, stage, own=False):
    """Why (slug, sets, target) is outside that exercise's limits at this stage, or None. `own`: in a member's own program,
    whose numbers are their choice."""
    e = engine.EXERCISES.get(slug)
    if e is None:
        return "Unknown exercise."
    unit = e.get("unit", "reps")
    lim = engine.own_range(slug) if own else engine.item_limits(slug, unit, {"stage": stage, "inputs": {}})
    if sets > lim["max_sets"]:  # fewer is fine: a swap part-way carries only the sets still to do
        return f"{e['name']} takes at most {lim['max_sets']} sets."
    if not lim["lo"] <= target <= lim["hi"]:
        return f"{e['name']} is prescribed at {lim['lo']}–{lim['hi']} {unit}, so it can't take {target} {unit}."
    return None


def member_stage(version):
    """The stage a plan version prescribes at, never above the highest active stage."""
    if version is None:
        return 1
    n = engine.meta_of(version.template, version.stage)["stage"]
    return max(1, min(n, max(S.active_stages())))


def stage_allowed(ex_stage, stage):
    return int(ex_stage) <= stage and int(ex_stage) in S.active_stages()


def same_unit(a, b):
    return (a.get("unit", "reps") if isinstance(a, dict) else a.unit) == (b.get("unit", "reps") if isinstance(b, dict) else b.unit)


def _load_error(it, e, inp, current):
    load, slug = it["load"], e["slug"]
    if slug not in catalog.LOADED:
        return f"{e['name']} doesn't take a weight."
    if load not in loads.options(slug, inp.get("gear")):
        return f"{e['name']}: \"{str(load)[:40]}\" isn't one of the weights you listed for it."
    now = engine.load_of(current, slug)
    if not now:
        return f"{e['name']}: your plan has no working weight for it yet. Log a session with one first, and leave it out here."
    if loads.is_heavier(load, now):
        return f"{e['name']}: {load} is heavier than your current {now}. Heavier weights come only from your logged sessions."
    return None


def check_template(template, profile, stage, current=None):
    """Errors (plain language) for a template under the member's current settings and stage. Empty = safe.
    `current` is the template in use now, which any weight is compared with."""
    errors = []
    inp = engine.inputs(profile)
    meta = {"stage": stage, "inputs": inp}
    budget = int(profile.session_minutes) * 60
    trusted = trusted_flags(stage)
    for kind in ("strength", "mobility"):
        for di, day in enumerate(template.get(kind) or [], start=1):
            items = day.get("items") or []
            for it in items:
                e = engine.EXERCISES.get(it.get("exercise"))
                if e is None:
                    errors.append(f"Unknown exercise ID \"{str(it.get('exercise'))[:40]}\".")
                    continue
                if kind == "mobility" and e.get("pattern") != MOBILITY_PATTERN:
                    errors.append(f"{e['name']} isn't a mobility exercise. Mobility days are for recovery and take only "
                                  "mobility exercises; strength work goes on your strength days.")
                    continue
                if not stage_allowed(e["stage"], stage):
                    errors.append(f"{e['name']} is a stage {e['stage']} movement. Your plan is at stage {stage}, and later "
                                  "stages are only prescribed once they are available and unlocked.")
                    continue
                if e["slug"] in catalog.FULL_BODY and not inp.get("full_body"):
                    errors.append(f"{e['name']} is part of full-body training, which " +
                                  ("your plan doesn't include. Choose it in Profile first." if S.full_body_released()
                                   else "isn't available yet."))
                    continue
                if it.get("load"):
                    why = _load_error(it, e, inp, current)
                    if why:
                        errors.append(why)
                        continue
                if e.get("overhead") and inp["overhead_restricted"]:
                    errors.append(f"{e['name']}: your plan has a gentle start without hanging or overhead pulling.")
                    continue
                unit = e.get("unit", "reps")
                lim = engine.item_limits(e["slug"], unit, meta)
                if kind == "strength":
                    lo_s, hi_s = lim["min_sets"], lim["max_sets"]
                else:
                    lo_s, hi_s = 1, max(2, lim["max_sets"])
                sets, target = it.get("sets"), it.get("target")
                ok = all(isinstance(x, int) and not isinstance(x, bool) for x in (sets, target))
                if not ok or not lo_s <= sets <= hi_s or not lim["lo"] <= target <= lim["hi"]:
                    errors.append(f"{e['name']}: {lo_s}–{hi_s} sets of {lim['lo']}–{lim['hi']} {unit} for this exercise.")
            if items and all(it.get("exercise") in engine.EXERCISES for it in items):
                try:
                    secs = engine.day_seconds(items)
                except (KeyError, TypeError):
                    continue
                if kind == "mobility":
                    if secs > MOBILITY_BUDGET_S:
                        errors.append(f"Mobility day {di} takes about {-(-secs // 60)} minutes; mobility days are at most "
                                      f"{MOBILITY_BUDGET_S // 60} minutes.")
                    continue
                # the engine's own exception, decided by the stage definitions and never by the file's flags
                minimal = all(it["exercise"] in trusted and it.get("sets") == S.limits(
                    it["exercise"], engine.EXERCISES[it["exercise"]].get("unit", "reps"))["min_sets"] for it in items)
                if secs > budget and not minimal:
                    errors.append(f"Strength day {di} takes about {-(-secs // 60)} minutes; your sessions are "
                                  f"{profile.session_minutes} minutes. Remove an exercise or a set.")
    return errors


def check_days(days):
    """Error for a list of strength day codes, or None: 2–3 days, no two in a row."""
    from .planner import back_to_back
    codes = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
    if (not isinstance(days, list) or not S.MIN_DAYS <= len(days) <= S.MAX_DAYS or any(d not in codes for d in days)
            or len(set(days)) != len(days)):
        return f"strength_days must be {S.MIN_DAYS} or {S.MAX_DAYS} of mon, tue, wed, thu, fri, sat, sun."
    if back_to_back(days):
        return "Two strength days in a row. Leave a recovery day between strength days."
    return None


def swap_error(attempt, alternative):
    """Why `alternative` can't take over the sets still to do in `attempt` (a SessionExercise), or None.
    The target carries over unchanged, so it has to fit the alternative's own reviewed limits."""
    if attempt.unit != alternative.unit:
        return "That alternative is measured differently, so the target can't carry over."
    if alternative.slug in catalog.FULL_BODY and not S.full_body_released():
        return "That exercise isn't available yet."
    pending = attempt.sets.filter(status="pending").count() if attempt.pk else attempt.sets_planned
    stage = member_stage(attempt.session.plan_version)
    own = attempt.session.kind == "strength" and bool(engine.own_program(attempt.session.plan_version.template))
    return dose_error(alternative.slug, pending or attempt.sets_planned, attempt.target, stage, own)
