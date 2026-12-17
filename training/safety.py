"""One set of prescription rules for every path that writes a plan or a session: the engine's own build, import
preview and apply, rollback, settings rebuilds, session materialization, manual swaps and AI drafts.

A path may be stricter, never looser. Rules: docs/TRAINING-ENGINE.md.
- Stage gate: an exercise is prescribable only if its stage is active (P12_ACTIVE_STAGES, reviewed stages only)
  and no higher than the member's own stage. Draft movements stay off while their stage is inactive.
- Bounds: sets and target within the exercise's limits for that stage.
- Units: an alternative is measured the same way as the exercise it replaces, so the dose carries over as is.
- Session budget: a day fits the member's session length, unless it is only key or required items at their
  minimum sets (the engine never cuts those).
"""
from . import engine
from . import stages as S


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


def check_template(template, profile, stage):
    """Errors (plain language) for a template under the member's current settings and stage. Empty = safe."""
    errors = []
    inp = engine.inputs(profile)
    meta = {"stage": stage, "inputs": inp}
    budget = int(profile.session_minutes) * 60
    for kind in ("strength", "mobility"):
        for di, day in enumerate(template.get(kind) or [], start=1):
            items = day.get("items") or []
            for it in items:
                e = engine.EXERCISES.get(it.get("exercise"))
                if e is None:
                    errors.append(f"Unknown exercise ID \"{str(it.get('exercise'))[:40]}\".")
                    continue
                if not stage_allowed(e["stage"], stage):
                    errors.append(f"{e['name']} is a stage {e['stage']} movement. Your plan is at stage {stage}, and later "
                                  "stages are only prescribed after they have been reviewed and unlocked.")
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
            if kind == "strength" and items and all(it.get("exercise") in engine.EXERCISES for it in items):
                try:
                    secs = engine.day_seconds(items)
                except (KeyError, TypeError):
                    continue
                minimal = all((it.get("main") or it.get("required")) and it.get("sets") == S.limits(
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
