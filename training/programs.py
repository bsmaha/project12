"""A member's own program (#66, docs/OWN-PROGRAM.md): from the answers, through a checked file and an approved preview, to
plan versions the existing engine runs. No second engine: a stage becomes an ordinary template, and calendar, workouts,
timers, evidence, suggestions and pain pauses work as they do for the pull-up plan.

A program's plan versions carry `meta.program` = {id, stage, of, name, stage_name, starts}. `meta.stage` stays the engine's own
stage number, the highest one this server offers, because the file was already checked exercise by exercise.
"""
import copy
import datetime as dt
import hashlib
import json
import math

from django.conf import settings
from django.db import transaction
from django.db.models import Max

from accounts.models import Profile

from . import engine, library, loads, planner, videos
from . import program_file as F
from . import stages as S
from .models import Exercise, ExerciseVideo, PlanVersion, Program, ScheduledSession, SessionExercise, SetResult

RULES_VERSION = "own-program.2026-12.v1"
START_WITHIN_DAYS = 28


class Refused(Exception):
    """Nothing was changed. The message can be shown."""


def released():
    return bool(settings.P12_OWN_PROGRAM)


def current(user):
    """The program the member follows, or None."""
    return Program.objects.filter(user=user, status="active").first()


def draft(user):
    return Program.objects.filter(user=user, status="draft").first()


def not_before(user, day):
    """Sessions before a program's start date belong to the plan before it, so a rebuild never reaches them."""
    version = planner.latest_version(user)
    own = engine.own_program(version.template) if version else None
    return max(day, dt.date.fromisoformat(own["starts"])) if own else day


# ---- answers and the file --------------------------------------------------------------------------------------------

def as_trained(profile, answers=None, data=None):
    """A copy of the profile as it would be with these answers and this file. Never saved."""
    p = copy.copy(profile)
    p.training_focus = "program"
    if answers:
        p.equipment, p.strength_gear = answers["equipment"], answers["gear"]
        p.strength_days, p.session_minutes, p.experience = ",".join(answers["days"]), answers["minutes"], answers["experience"]
    if data:
        p.strength_days, p.session_minutes = ",".join(w["day"] for w in data["stages"][0]["workouts"]), data["minutes"]
    return p


def known_pullups(user):
    """The most strict pull-ups the member has recorded or told us, or None when they never did."""
    p, test = user.profile, engine.latest_test(user, user.profile.today(), days=365)
    logged = SetResult.objects.filter(attempt__session__user=user, attempt__exercise__slug__in=F.STRICT, attempt__session__place="").aggregate(
        n=Max("actual"))["n"]
    found = [n for n in (p.current_pullups if p.pullups_known else None, test.count if test else None, logged) if n is not None]
    return max(found) if found else None


def prompt_for(user, answers):
    return F.prompt(answers, engine.inputs(as_trained(user.profile, answers)), known_pullups(user))


def check(user, data, answers=None):
    """(errors, warnings, canonical file or None) for this member now. Writes nothing."""
    inp = engine.inputs(as_trained(user.profile, answers))
    if answers:
        inp["limit_minutes"] = answers["minutes"]
    return F.check(data, inp, known_pullups(user))


@transaction.atomic
def _open_draft(user):
    Profile.objects.select_for_update().get(user=user)  # serial with every other change to this member's programs
    return Program.objects.filter(user=user, status="draft").first() or Program(user=user)


@transaction.atomic
def save_answers(user, answers):
    d = _open_draft(user)
    d.answers, d.data = answers, {}  # a file is checked against the answers, so new answers need it again
    d.save()
    return d


def save_file(user, raw, notes=None):
    """Read a file or a pasted answer and keep it for the preview, like `save_data`."""
    return save_data(user, F.parse(raw), notes)


@transaction.atomic
def save_data(user, data, notes=None):
    """Check a program and keep it for the preview. Returns the errors; with any, nothing is written.
    `notes` collects what was left out of the file: the preview reads the kept version, so it can't tell any more."""
    d = _open_draft(user)
    errors, warnings, clean = check(user, data, d.answers)
    if errors:
        return errors
    if notes is not None:
        notes += [w for w in warnings if "left out" in w]
    d.data = clean
    d.save()
    return []


def drop_draft(user):
    Program.objects.filter(user=user, status="draft").delete()


def token(program, profile=None):
    """What the preview was made from: this draft, the plan it replaces and every setting the program is checked against or changes.
    The approve button sends it back, so nothing starts that the member didn't see."""
    p, version = profile or program.user.profile, planner.latest_version(program.user)
    seen = [program.pk, program.data, program.answers, version.number if version else 0, engine.inputs(p), known_pullups(program.user),
            p.equipment, p.strength_gear, p.strength_days, p.session_minutes, p.training_focus,
            sorted(S.active_stages()), S.full_body_released()]
    return hashlib.sha256(json.dumps(seen, sort_keys=True).encode()).hexdigest()


# ---- templates --------------------------------------------------------------------------------------------------------

def _resolve(slug, inp):
    """`engine.resolve`, at a pull-up stage that is still open on this server: the rule `planner.resolve_exercise` applies to every session."""
    active = S.active_stages()
    return next((c for c in [slug, *engine.ALTERNATIVES.get(slug, [])] if engine.usable(c, inp) and engine.EXERCISES[c]["stage"] in active), None)


def _within_time(items):
    """An alternative can take longer than the exercise it replaces. The longest workout there is still holds: sets go first, then exercises."""
    items = [dict(i) for i in items]
    while engine.fullest(items) > engine.OWN_MAX_MINUTES * 60:
        most = max(items, key=lambda i: max(i["sets"], i.get("aim_sets", 0)))
        sets = max(most["sets"], most.get("aim_sets", 0)) - 1
        if not sets:
            items.pop()
            continue
        most["sets"] = min(most["sets"], sets)
        if "aim_sets" in most:
            most["aim_sets"] = sets
    return items


def template(program_id, data, k, starts, profile, carry=None, same_stage=False):
    """Stage k (from 0) of a file as an engine template for the profile. An exercise the member can no longer do gives way to
    its approved alternative, or is left out. `carry`: the template before it. Within the same stage it keeps the
    progress made; for a new stage only a working weight, and only where the new numbers ask for no more than it was used for."""
    inp, stage, top = engine.inputs(profile), data["stages"][k], max(S.active_stages())
    before = {}
    for day in (carry or {}).get("strength", []):
        for it in day.get("items", []):
            before[(day.get("day"), it["exercise"])] = it
    days, omitted, changed = [], [], []
    for w in stage["workouts"]:
        items = []
        for raw in w["exercises"]:
            slug = _resolve(raw["id"], inp)
            if slug is None or any(i["exercise"] == slug for i in items):
                omitted.append({"exercise": raw["id"], "why": "equipment or safety"})
                continue
            it = F.stored(raw, stage.get("move_on_when"))
            if slug != raw["id"]:
                changed.append(f"{engine.EXERCISES[slug]['name']} takes the place of {engine.EXERCISES[raw['id']]['name'].lower()} for now.")
                it["exercise"] = slug
            lim = engine.own_range(slug)
            for key in ("target", "up_to", "start"):
                it[key] = max(lim["lo"], min(lim["hi"], it[key]))
            for key in ("sets", "start_sets"):
                it[key] = max(lim["min_sets"], min(lim["max_sets"], it[key]))
            old = before.get((w["day"], slug)) if same_stage else None
            load = old.get("load", "") if old else next(
                (i.get("load", "") for i in engine.items_of(carry) if i["exercise"] == slug and int(i["target"]) >= it["target"]), "")
            if old and (not old.get("load") or loads.carry(slug, load, inp.get("gear"))):  # a weight no longer listed: start again
                it["sets"] = max(lim["min_sets"], min(lim["max_sets"], int(old["sets"])))
                it["target"] = max(lim["lo"], min(lim["hi"], int(old["target"])))
            if loads.carry(slug, load, inp.get("gear")):
                it["load"] = load
            items.append(it)
        items = _within_time(items)
        days.append({"title": w["title"], "day": w["day"], "items": items, "minutes": math.ceil(engine.day_seconds(items) / 60)})
    mobility = [{"title": m["title"], "items": [dict(i) for i in m["items"]], "minutes": 10} for m in S.MOBILITY]
    return {"schema": engine.TEMPLATE_SCHEMA, "strength": days, "mobility": mobility, "meta": {
        "stage": top, "mode": "build", "rules": RULES_VERSION, "inputs": inp, "frequency": len(days), "minutes": [d["minutes"] for d in days],
        "reasons": list(dict.fromkeys(changed)), "omitted": [o for i, o in enumerate(omitted) if o not in omitted[:i]], "review": "draft",
        "program": {"id": program_id, "stage": k + 1, "of": len(data["stages"]), "name": data["name"], "stage_name": stage["name"],
                    "starts": starts.isoformat()}}}


def running(program):
    """The file of a started program with its own exercises under the names they are stored by."""
    mine = {d["id"]: library.installed_slug(program.pk, d["id"]) for d in program.data.get("exercises") or []}
    if not mine:
        return program.data
    data = copy.deepcopy(program.data)
    for s in data["stages"]:
        for w in s["workouts"]:
            for x in w["exercises"]:
                x["id"] = mine.get(x["id"], x["id"])
        if s.get("move_on_when"):
            s["move_on_when"]["exercise"] = mine.get(s["move_on_when"]["exercise"], s["move_on_when"]["exercise"])
    return data


def _install(program):
    """The program's own exercises as private rows, with the video links the file gave. They live and go with the program."""
    from accounts.models import EQUIPMENT_LABELS
    for d in program.data.get("exercises") or []:
        words = [{"bench": "Sturdy bench"}.get(c) or EQUIPMENT_LABELS[c] for c in d["equipment"]]
        words += [" or ".join({"pair": "two dumbbells", "dumbbell": "a dumbbell", "kettlebell": "a kettlebell"}[k] for k in d["weights"])] if d["weights"] else []
        words += [d["other_equipment"]] if d["other_equipment"] else []
        entry = library.entry("", d)
        ex = Exercise.every.create(
            program=program, slug=library.installed_slug(program.pk, d["id"]), takes=entry["loads"], published=False, review_status="draft",
            equipment_label=", ".join(words)[:80] or "None", cue=d["steps"][0][:200], steps=d["steps"], stop_if=d["stop_if"],
            instructions="\n".join([*d["steps"], *([f"Stop if: {d['stop_if']}"] if d["stop_if"] else [])]),
            **{k: entry[k] for k in ("name", "pattern", "stage", "unit", "per_side", "equipment_any", "equipment_all", "overhead", "default_rest_seconds")})
        set_video(ex, d["video"])


def own_exercises(user):
    """The private exercises of the program the member follows."""
    return Exercise.every.filter(program__user=user, program__status="active").order_by("name")


def set_video(exercise, url):
    """Show this YouTube video with the member's own exercise, or none for an empty link. False when it isn't a link to one."""
    found = videos.linked_id(url) if url else None
    if url and not found:
        return False
    ExerciseVideo.objects.filter(exercise=exercise).delete()
    if found:
        ExerciseVideo.objects.create(exercise=exercise, provider_id=found, channel="Your program's link, not checked", review_state="approved",
                                     reviewed_by="The member's own link (not checked)")
    return True


def _of(user, own):
    return Program.objects.get(user=user, pk=own["id"])


def rebuilt(user, prev, profile):
    """The same stage for changed settings (equipment, weights, safety answers), keeping progress."""
    own = engine.own_program(prev.template)
    return template(own["id"], running(_of(user, own)), own["stage"] - 1, dt.date.fromisoformat(own["starts"]), profile, prev.template, True)


def next_stage(user, version):
    own = engine.own_program(version.template)
    return template(own["id"], running(_of(user, own)), own["stage"], dt.date.fromisoformat(own["starts"]), user.profile, version.template)


def rationale(t):
    m, own = t["meta"], engine.own_program(t)
    names = [engine.EXERCISES[o["exercise"]]["name"] for o in m.get("omitted") or [] if o["exercise"] in engine.EXERCISES]
    lines = [f"{own['name']}: stage {own['stage']} of {own['of']}, {own['stage_name']}."]
    lines += m.get("reasons") or []
    if names:
        lines.append("Left out because of your equipment or safety answers: " + ", ".join(names) + ".")
    return lines + ["You loaded this program from a file. Project12 checked that it can run it with your equipment and safety answers. "
                    "No exercise professional has reviewed it.",
                    "Each step up needs comfortable workouts, and your yes. Pain or illness holds every step up."]


# ---- starting and leaving --------------------------------------------------------------------------------------------

def approve(user, seen, start):
    """Start the draft the member previewed (`seen` is its token) on `start`. All of it or nothing. Pressing twice starts it once."""
    with library.starting(), transaction.atomic():
        return _approve(user, seen, start)


def _approve(user, seen, start):
    if not released():
        raise Refused("Your own program isn't available on this site right now.")
    user.profile = profile = Profile.objects.select_for_update().get(user=user)  # the lock every plan change takes
    new = Program.objects.select_for_update().filter(user=user, status="draft").first()
    if new is None or not new.data:
        now = current(user)
        if now and now.previous.get("seen") == seen:
            return now  # a second tap
        raise Refused("There is no program waiting. Load your file again.")
    if profile.paused_at:
        raise Refused("Your plan is paused, so a program can't start. It stays here until you resume your plan yourself.")
    if token(new, profile) != seen:
        raise Refused("Your draft, your plan or your settings changed since this preview. Nothing was started. This is how it looks now.")
    today = profile.today()
    if not today <= start <= today + dt.timedelta(days=START_WITHIN_DAYS):
        raise Refused("Choose a start date from today to four weeks ahead.")
    errors, _, data = check(user, new.data, new.answers)  # again: settings may have changed since the upload
    if errors:
        raise Refused("This program no longer fits your settings: " + " ".join(errors[:3]))
    old = current(user)
    previous = old.previous if old else {"strength_days": profile.strength_days, "session_minutes": profile.session_minutes,
                                         "training_focus": profile.training_focus}
    if old:
        old.status = "ended"
        old.save(update_fields=["status", "updated_at"])
    for f in ("equipment", "strength_gear", "strength_days", "session_minutes", "training_focus"):
        setattr(profile, f, getattr(as_trained(profile, new.answers, data), f))
    profile.save()
    new.status, new.data, new.previous, new.starts = "active", data, {**previous, "seen": seen}, start
    new.save()
    before = planner.latest_version(user)
    _install(new)
    t = template(new.pk, running(new), 0, start, profile, before.template if before else None)
    v = planner.new_version(user, t, "program", start, f"{data['name']}: started from your own file", stage=1)
    planner.regenerate(user, v, start)
    trim_before_start(user)
    return new


@transaction.atomic
def leave(user):
    """Back to the Project12 plan from today, at the stage the member had, with their own days and length from before."""
    user.profile = profile = Profile.objects.select_for_update().get(user=user)
    program = current(user)
    if program is None:
        return None
    was = program.previous
    profile.strength_days, profile.session_minutes = was["strength_days"], was["session_minutes"]
    from wellness.services import enabled
    profile.training_focus = "full_body" if was["training_focus"] == "full_body" and "strength" in enabled(user) else "pullups"
    profile.save(update_fields=["strength_days", "session_minutes", "training_focus"])
    program.status = "ended"
    program.save(update_fields=["status", "updated_at"])
    last = next(v for v in PlanVersion.objects.filter(user=user).order_by("-number") if not engine.own_program(v.template))
    today = profile.today()
    if (today - program.starts).days > engine.WINDOW_DAYS:  # its numbers are too old to continue from: the stage starts again
        last = copy.copy(last)
        last.template = {"meta": last.template.get("meta") or {}}
    t = planner.rebuilt_template(user, profile, last)
    v = planner.new_version(user, t, "settings", today, "Back to the Project12 plan", stage=t["meta"]["stage"])
    planner.regenerate(user, v, today)
    return v


def trim_before_start(user):
    """While a program waits for its start date, the days until then keep the sessions of the plan before it. What the member's
    settings no longer allow is taken out of them, since those sessions are not rebuilt."""
    today = user.profile.today()
    first = not_before(user, today)
    if first <= today:
        return
    for s in planner.future_unstarted(user, today).filter(date__lt=first).prefetch_related("attempts__exercise"):
        gone = [a for a in s.attempts.all() if (user.profile.gentle_start and a.exercise.overhead)
                or not a.exercise.usable_with(user.profile.has_at(s.place))]
        if len(gone) == len(s.attempts.all()):
            planner.skip(s, "plan changed")
        elif gone:
            SessionExercise.objects.filter(pk__in=[a.pk for a in gone]).delete()


# ---- where the member is ----------------------------------------------------------------------------------------------

def _stage_versions(versions, own):
    """The unbroken run of plan versions at this stage of this program, newest first."""
    out = []
    for v in versions:
        o = engine.own_program(v.template)
        if not o or (o["id"], o["stage"]) != (own["id"], own["stage"]):
            break
        out.append(v)
    return out


def status(user, versions, today):
    """`engine.stage_status` for a member's own program: the same shape, checks and decisions."""
    t = versions[0].template
    own = engine.own_program(t)
    data = running(_of(user, own))
    stage = data["stages"][own["stage"] - 1]
    out = {"stage": own["stage"], "name": own["stage_name"], "review": "own", "mode": "build", "checks": [], "next": None, "program": own["name"]}
    starts = dt.date.fromisoformat(own["starts"])
    if user.profile.paused_at:
        return {**out, "decision": "paused"}
    if today < starts:
        return {**out, "decision": "scheduled"}
    sessions = ScheduledSession.objects.filter(user=user)
    last = sessions.filter(started_at__isnull=False).order_by("-date").values_list("date", flat=True).first()
    if (today - max(last or starts, starts)).days >= engine.ABSENCE_DAYS:
        return {**out, "decision": "time_away"}
    run = _stage_versions(versions, own)
    full = sessions.filter(kind="strength", status="completed", finished_at__isnull=False, short=False, plan_version__in=run)
    done, inside, need = full.filter(place="").count(), full.exclude(place="").count(), F.sessions_needed(stage)
    if own["stage"] == own["of"]:
        return {**out, "decision": "program_end" if done >= need else "top"}
    checks = out["checks"]
    checks.append({"code": "sessions", "status": "met" if done >= need else "not_yet",
                   "label": f"{min(done, need)} of {need} full workouts in this stage" + (f" ({inside} indoor or bodyweight not counted)" if inside else "")})
    state, label = _move_on(user, run, stage["move_on_when"], today)
    checks.append({"code": "key_lift", "status": state, "label": label})
    pain = engine.pain_recent(user, today)
    checks.append({"code": "no_pain", "status": "blocked" if pain else "met",
                   "label": "Pain or illness in the last 14 days: no stage change" if pain else "No pain reported in the last 14 days"})
    after = next_stage(user, versions[0])
    if any(not d["items"] for d in after["strength"]):
        checks.append({"code": "equipment", "status": "blocked", "label": "The next stage has a workout you can't do with your equipment or safety answers. "
                                                                         "Ask your AI for a new version"})
    elif own["stage"] + 1 < own["of"] and not _key(after, data["stages"][own["stage"]]["move_on_when"]["exercise"]):
        checks.append({"code": "equipment", "status": "blocked", "label": "You can't do the exercise that ends the next stage with your equipment or safety answers. "
                                                                         "Ask your AI for a new version"})
    out["notes"] = [line for line in rationale(after)[1:-2]] + F.stage_notes(data["stages"], own["stage"], engine.inputs(user.profile), known_pullups(user))
    out["next"] = {"stage": own["stage"] + 1, "name": data["stages"][own["stage"]]["name"]}
    out["decision"] = "ready" if all(c["status"] == "met" for c in checks) else "not_yet"
    return out


def _key(t, slug):
    """The exercise a stage ends with as it is in this template: itself or the alternative that took over, else None."""
    there = {i["exercise"] for i in engine.items_of(t)}
    return next((s for s in [slug, *engine.ALTERNATIVES.get(slug, [])] if s in there), None)


def _move_on(user, run, done, today):
    """(status, label) of the file's own sign for moving on: the exercise comfortable at those numbers or more twice in a row, in this stage
    (`run`: its plan versions) and in the last four weeks. Read from the oldest workout to the newest:
    - at the mark or above and comfortable: one more in the row. A heavier weight taken up after reaching the mark is above it too,
      although its reps start lower again, so a step up that goes well keeps the row;
    - hard, under target, pain or not finished, at any numbers: the row starts again;
    - comfortable below the mark: the row starts again, unless it's a weekday that has never been at the mark in this stage. That is
      the lighter day of the file, which says nothing about the heavier one;
    - a shortened workout never counts for it, but does count against it when it was hard, under target or painful.
    If an alternative has taken over the exercise, it counts instead, at the most it can reach."""
    sets, target = done["sets"], done[F.unit_of(done["exercise"])]
    slug = _key(run[0].template, done["exercise"])
    if slug is None:
        return "blocked", f"{engine.EXERCISES[done['exercise']]['name']} isn't in your workouts because of your equipment or safety answers. Ask your AI for a new version"
    if slug != done["exercise"]:
        target = min([target, *(i["up_to"] for i in engine.items_of(run[0].template) if i["exercise"] == slug)])
    tried = SessionExercise.objects.filter(
        session__user=user, session__plan_version__in=run, session__kind="strength", session__finished_at__isnull=False,
        exercise__slug=slug, substituted_from__isnull=True).select_related("session").prefetch_related("sets").order_by("session__date", "session__pk")
    fresh, row, base, heavy_days = today - dt.timedelta(days=engine.WINDOW_DAYS), 0, "", set()
    for a in tried:
        s, kind = a.session, engine.classify(a)
        if engine.EXERCISES[slug]["pattern"] == engine.PULL and s.place and kind != "pain":
            continue  # indoor pulling is never evidence of pulling strength (#44)
        if s.short and kind in ("comfortable", "incomplete"):
            continue
        if kind != "comfortable":
            row = 0
            continue
        used = {x.load for x in a.sets.all() if not x.is_extra}
        load, day = next(iter(used)) if len(used) == 1 else "", (s.original_date or s.date).weekday()
        reached = a.target >= target
        if a.sets_planned >= sets and (reached or (base and load and loads.is_heavier(load, base))):
            row += s.date >= fresh
            base = load if reached else base
            heavy_days.add(day)
        elif day in heavy_days:
            row = 0
    e = engine.EXERCISES[slug]
    mark = f"{sets} × {target}{'s' if e.get('unit') == 'seconds' else ''}"
    if row >= 2:
        return "met", f"{e['name']} comfortable at {mark} or more, twice in a row"
    return "not_yet", f"{e['name']} comfortable at {mark} or more, twice in a row in the last four weeks"
