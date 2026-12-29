"""Indoor and bodyweight-only alternatives for one scheduled session (#44). No weather data, no automatic switching.

The session is changed in place and keeps its original prescription in `ScheduledSession.planned`, so the member can switch
back until it starts. The plan itself never changes. There are no exercise rules here: every exercise goes through
`planner.resolve_exercise` (stage, release switch, overhead restriction, equipment, approved alternatives in the same unit)
and `safety.dose_error`, like any other session. An exercise with no usable alternative is left out and named.

Nothing is added in its place: the session gets shorter, never longer, and no exercise is borrowed from another day.
"""
import datetime as dt
import hashlib
import json
import math

from django.db import OperationalError, transaction

from accounts.models import Profile

from . import engine, loads, planner, safety
from .models import Exercise, ScheduledSession, SessionExercise
from .workouts import OVERDUE_DAYS, Refused, close_stale, todays_session

PLACES = dict(ScheduledSession.PLACES)
CHANGED = "Your plan or equipment changed since this preview. Check the new version below."


def _original(session):
    """The planned prescription: {"items", "minutes", "short"}. A session shortened after it was switched stays short."""
    if session.place:
        o = {k: session.planned[k] for k in ("items", "minutes", "short")}
        if session.short and not o["short"]:
            o = {"items": [{**i, "sets": 1} for i in o["items"]], "minutes": max(5, o["minutes"] // 2), "short": True}
        return o
    return {"items": [{"exercise": a.exercise.slug, "sets": a.sets_planned, "target": a.target, "rest_seconds": a.rest_seconds,
                       "load": a.load, "load_chosen": a.load_chosen, "from": a.substituted_from.slug if a.substituted_from else None,
                       "reason": a.substitution_reason}
                      for a in session.attempts.select_related("exercise", "substituted_from")],
            "minutes": session.minutes, "short": session.short}


def _exercises():
    return {e.slug: e for e in Exercise.objects.prefetch_related("alternative_links__alternative")}


def build(session, profile, place):
    """What the session would be at `place`, without writing anything: {"rows", "items", "missing", "minutes", "shorter",
    "digest"}. Raises Refused when nothing in it can be done there."""
    if place not in PLACES:
        raise Refused("Choose indoor equipment or bodyweight only.")
    if place == "indoor" and profile.indoor_equipment is None:
        raise Refused("List your indoor equipment first.")
    exercises, stage = _exercises(), safety.member_stage(session.plan_version)
    original, own = _original(session), bool(engine.own_program(session.plan_version.template))
    items, rows, missing = [], [], []
    for it in original["items"]:
        ex = planner.resolve_exercise(it["exercise"], profile, exercises, stage, place,
                                      fits=lambda c, it=it: not safety.dose_error(c.slug, it["sets"], it["target"], stage, own))
        name = exercises[it["exercise"]].name
        if ex is None:
            missing.append(it["exercise"])
            rows.append({"status": "missing", "label": "No equivalent", "name": name, "text": "Left out of this session"})
            continue
        if any(i["exercise"] == ex.slug for i in items):
            rows.append({"status": "covered", "label": "Covered", "name": name, "text": f"{ex.name} is already in this session"})
            continue
        new = dict(it)
        if ex.slug != it["exercise"]:
            source = it["from"] or it["exercise"]
            new.update({"exercise": ex.slug, "from": source if source != ex.slug else None,
                        "reason": SessionExercise.INDOOR if source != ex.slug else "",
                        **{k: loads.carry(ex.slug, it[k], profile.strength_gear) for k in ("load", "load_chosen")}})
        items.append(new)
        rows.append({"status": "kept", "label": "Same", "name": name, "text": _dose(new, ex)} if ex.slug == it["exercise"] else
                    {"status": "replaced", "label": "Replaced", "name": ex.name, "text": f"{_dose(new, ex)}, instead of {name.lower()}"})
    if not items:
        raise Refused("Nothing in this session can be done with that. You can postpone or skip the session instead.")
    same = [(i["exercise"], i["sets"]) for i in items] == [(i["exercise"], i["sets"]) for i in original["items"]]
    minutes = original["minutes"] if same else min(original["minutes"], math.ceil(engine.day_seconds(items) / 60))
    seen = hashlib.sha256(json.dumps([place, original, items, minutes], sort_keys=True).encode()).hexdigest()
    return {"rows": rows, "items": items, "missing": missing, "minutes": minutes, "original": original, "digest": seen,
            "shorter": minutes < original["minutes"],
            "no_pulling": engine.PULL in {exercises[i["exercise"]].pattern for i in original["items"]}
            - {exercises[i["exercise"]].pattern for i in items}}


def _dose(it, ex):
    return (f"{it['sets']} × {it['target']}{'s' if ex.unit == 'seconds' else ''}{' each side' if ex.per_side else ''}"
            f"{engine.load_note(ex.slug, it['load_chosen'] or it['load'])}")


def refusal(session, profile):
    """Why this session can't be switched now, or None."""
    if session.kind != "strength":
        return "Mobility days need no equipment, so there is nothing to switch."
    if session.started_at is not None or session.status != "planned":
        return "This session has already started or is closed. During a workout you can swap single exercises."
    if profile.paused_at:
        return "Your plan is paused. Resume it on Today before training again."
    today = profile.today()
    if session.date < today:
        offered, _ = todays_session(session.user, today)
        if offered is None or offered.pk != session.pk:
            return "That session is in the past."
    return None


def _write(session, items, exercises):
    session.attempts.all().delete()
    for order, it in enumerate(items, start=1):
        planner.add_attempt(session, order, exercises[it["exercise"]], it["sets"], it["target"], it["rest_seconds"],
                            load=it["load"], load_chosen=it["load_chosen"],
                            substituted_from=exercises[it["from"]] if it["from"] else None, substitution_reason=it["reason"])


def _apply(session, place, new):
    _write(session, new["items"], _exercises())
    session.planned = {**new["original"], "missing": new["missing"]}
    session.place, session.minutes = place, new["minutes"]
    session.save(update_fields=["place", "planned", "minutes"])


def _restore(session, profile):
    """Back to the planned session, as long as the member may still do all of it."""
    exercises, stage, o = _exercises(), safety.member_stage(session.plan_version), _original(session)
    for it in o["items"]:
        ex = planner.resolve_exercise(it["exercise"], profile, exercises, stage)
        if ex is None or ex.slug != it["exercise"]:
            raise Refused("The planned version of this session is no longer available with your settings.")
    _write(session, o["items"], exercises)
    session.place, session.planned, session.minutes = "", {}, o["minutes"]
    session.save(update_fields=["place", "planned", "minutes"])


def switch(user, session_pk, place, seen=""):
    """Use the alternative the member previewed (`seen` is its digest), or go back to the planned session (place "").
    Repeating it changes nothing."""
    close_stale(user)
    try:
        return _switch(user, session_pk, place, seen)
    except ScheduledSession.DoesNotExist:
        raise Refused("Your plan changed. Today shows what to train now.") from None
    except OperationalError:  # the workout is being written right now; waiting here could block a safety stop
        raise Refused("This session is being changed somewhere else. Try again.") from None


@transaction.atomic
def _switch(user, session_pk, place, seen):
    profile = Profile.objects.select_for_update().get(user=user)  # first, like every plan change
    session = ScheduledSession.objects.select_for_update(nowait=True, of=("self",)).select_related("plan_version").get(
        pk=session_pk, user=user)
    why = refusal(session, profile)
    if why:
        raise Refused(why)
    if not place:
        if session.place:
            _restore(session, profile)
        return session
    new = build(session, profile, place)
    if new["digest"] != seen:
        raise Refused(CHANGED)
    if session.place != place or _now(session) != [(i["exercise"], i["sets"], i["target"]) for i in new["items"]]:
        _apply(session, place, new)
    return session


def _now(session):
    return list(session.attempts.values_list("exercise__slug", "sets_planned", "target"))


def reapply(user, places):
    """After the plan's future sessions were rebuilt: the days in `places` ({date: place}) are switched again. A day that is
    no longer a strength day, or where nothing could be done, keeps the new planned session."""
    if not places:
        return
    profile = Profile.objects.get(user=user)
    for s in planner.future_unstarted(user, min(places)).filter(kind="strength", date__in=places).select_related("plan_version"):
        try:
            _apply(s, places[s.date], build(s, profile, places[s.date]))
        except Refused:
            pass


@transaction.atomic
def save_equipment(user, codes, weights):
    """Save the indoor list. The plan is not touched. Sessions already switched to indoor follow the new list; one with
    nothing left to do goes back to the planned session. Returns how many of those there were."""
    profile = Profile.objects.select_for_update().get(user=user)
    profile.indoor_equipment, profile.indoor_weights = codes, weights
    profile.save(update_fields=["indoor_equipment", "indoor_weights"])
    user.profile = profile
    back = 0
    open_sessions = planner.future_unstarted(user, profile.today() - dt.timedelta(days=OVERDUE_DAYS)).filter(place="indoor")
    for s in open_sessions.select_for_update(of=("self",)).select_related("plan_version"):
        try:
            _apply(s, "indoor", build(s, profile, "indoor"))
        except Refused:
            back += 1
            try:
                _restore(s, profile)
            except Refused:
                planner.skip(s, "equipment")
    return back


def summary(session):
    """For Today: the label of a switched session and the names of what it leaves out."""
    if not session.place:
        return {}
    return {"label": session.get_place_display(),
            "missing": [engine.EXERCISES[x]["name"] for x in session.planned.get("missing", []) if x in engine.EXERCISES]}


def may_use_weights(profile):
    """Whether the indoor list should ask about the member's listed weights."""
    from wellness.services import enabled
    return bool(loads.codes(profile.strength_gear)) and "strength" in enabled(profile.user)
