"""Plan generation and rescheduling. Every write here is transactional and touches only future, unstarted sessions.

Rules (docs/WORKOUTS.md):
- Rest days never move. Postponing moves a session to the next slot of the SAME kind, and every later unstarted
  session of that kind moves one slot along, so recovery spacing between strength days is kept and nothing doubles up.
- Started, finished or skipped sessions are history and are never changed by plan revisions.
- Pain or illness pauses the plan: no make-up sessions, no increases, review before restarting. A pause stops training
  (training.workouts refuses it), not planning: the calendar goes on, and what is changed in it meanwhile is still there
  after resuming. Only `resume` ends a pause.
"""
import datetime as dt

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from accounts.models import WEEKDAY_CODES

from . import catalog, loads
from .models import Exercise, PlanVersion, ScheduledSession, SessionExercise, SetResult

HORIZON_DAYS = 28
MIN_AHEAD_DAYS = 14


# ---- weekly slots -------------------------------------------------------------------------------------------------

def rest_day(strength):
    if "sun" not in strength:
        return "sun"
    free = [d for d in WEEKDAY_CODES if d not in strength]
    return free[-1] if free else None


def slot_kind(profile, day):
    code = WEEKDAY_CODES[day.weekday()]
    strength = profile.strength_day_list
    if code in strength:
        return "strength"
    if code == rest_day(strength):
        return "rest"
    return "mobility"


def back_to_back(codes):
    idx = sorted(WEEKDAY_CODES.index(c) for c in codes if c in WEEKDAY_CODES)
    if len(idx) < 2:
        return False
    pairs = list(zip(idx, idx[1:], strict=False)) + [(idx[-1], idx[0] + 7)]  # includes Sun -> Mon
    return any(b - a == 1 for a, b in pairs)


def next_slot(profile, kind, after, taken):
    d = after + dt.timedelta(days=1)
    for _ in range(60):
        if slot_kind(profile, d) == kind and d not in taken:
            return d
        d += dt.timedelta(days=1)
    raise ValueError("no slot found")


# ---- plan versions and materialisation ----------------------------------------------------------------------------

def latest_version(user):
    return PlanVersion.objects.filter(user=user).order_by("-number").first()


def plan_anchor(user):
    first = PlanVersion.objects.filter(user=user).order_by("number").first()
    start = first.effective_date if first else timezone.now().date()
    return start - dt.timedelta(days=start.weekday())


def new_version(user, template, source, effective_date, rationale="", stage=None):
    prev = latest_version(user)
    return PlanVersion.objects.create(
        user=user, number=(prev.number + 1) if prev else 1, stage=stage or (prev.stage if prev else 1),
        source=source, template=template, rationale=rationale, effective_date=effective_date)


def exercises_for(user):
    """{slug: Exercise} of the catalog and the member's own programs, never anyone else's."""
    return {e.slug: e for e in Exercise.every.filter(Q(program__isnull=True) | Q(program__user=user)).prefetch_related("alternative_links__alternative")}


def resolve_exercise(slug, profile, exercises, stage=1, place="", fits=None):
    """The prescribed exercise, or its first approved alternative the person can do safely, at an allowed stage and
    measured in the same unit (so the dose carries over unchanged); None = omit, never improvise.
    `place`: where the session is done (Profile.has_at). `fits(exercise)`: an extra condition on every candidate."""
    from . import safety
    ex = exercises.get(slug)
    if ex is None:
        return None
    candidates = [ex] + [link.alternative for link in ex.alternative_links.all() if link.alternative.unit == ex.unit]
    for c in candidates:
        if not safety.stage_allowed(c.stage, stage):
            continue
        if c.slug in catalog.FULL_BODY and not profile.full_body:
            continue
        if profile.gentle_start and c.overhead:
            continue
        if c.usable_with(profile.has_at(place)) and (fits is None or fits(c)):
            return c
    return None


def within_limits(ex, it, kind, stage, profile, own=False):
    """A stored item with its sets and target inside the exercise's limits: stored data never exceeds them.
    `own`: from the member's own program, which has wider ones."""
    from . import engine
    lim = engine.own_range(ex.slug) if own else engine.item_limits(ex.slug, ex.unit, {"stage": stage, "inputs": engine.inputs(profile)})
    lo_s = lim["min_sets"] if kind == "strength" else 1
    return {**it, "sets": max(lo_s, min(max(lim["max_sets"], lo_s), int(it["sets"]))),
            "target": max(lim["lo"], min(lim["hi"], int(it["target"])))}


def add_attempt(session, order, ex, sets, target, rest_seconds, **kw):
    a = SessionExercise.objects.create(session=session, order=order, exercise=ex, sets_planned=sets, target=target, unit=ex.unit,
                                       rest_seconds=rest_seconds, **kw)
    SetResult.objects.bulk_create([SetResult(attempt=a, number=n, target=target) for n in range(1, sets + 1)])
    return a


def prescription(version, profile, day, kind, seq, week, exercises):
    """(title, minutes, [(exercise, item)]) of one day as the plan prescribes it for this member now, or None."""
    days = version.template.get(kind) or []
    if not days:
        return None
    program = version.template["meta"].get("program") if version.template.get("meta") else None
    spec = days[seq % len(days)]
    if program and kind == "strength":  # each workout of a member's own program has its own weekday
        spec = next((d for d in days if d.get("day") == WEEKDAY_CODES[day.weekday()]), spec)
    items = [i for i in spec.get("items", []) if week >= int(i.get("from_week", 1))]
    from . import engine, safety
    stage = safety.member_stage(version)
    resolved = []
    for it in items:
        ex = resolve_exercise(it["exercise"], profile, exercises, stage)
        if ex is not None and kind == "mobility" and not safety.is_mobility(ex.slug):
            continue  # recovery days carry mobility work only, whatever a stored template says
        if ex is not None and all(r[0].pk != ex.pk for r in resolved):
            resolved.append((ex, within_limits(ex, it, kind, stage, profile, bool(program) and kind == "strength")))
    if profile.session_minutes <= 10 and kind == "strength" and not version.template.get("meta"):
        resolved = resolved[:3]  # pre-engine templates only; the engine already fitted v2 templates to the time
    elif version.template.get("meta") and not (program and kind == "strength"):  # an own program was checked to fit when it was approved
        # a stored day that no longer fits (settings changed, or written before this check): drop items from the end,
        # never the stage's key or required ones, rather than overrun the member's time
        budget = (profile.session_minutes * 60) if kind == "strength" else safety.MOBILITY_BUDGET_S

        def secs(rows):
            return engine.day_seconds([{**it, "exercise": ex.slug} for ex, it in rows])
        while len(resolved) > 1 and secs(resolved) > budget:
            drop = safety.first_to_drop([(ex.slug, it) for ex, it in resolved], stage)
            if drop is None:
                break
            resolved.pop(drop)
    if not resolved:
        return None
    minutes = spec.get("minutes") or (profile.session_minutes if kind == "strength" else 10)  # engine estimate when known
    return spec.get("title", kind.title()), minutes, resolved


def _add_attempts(session, resolved, profile):
    for order, (ex, it) in enumerate(resolved, start=1):
        add_attempt(session, order, ex, int(it["sets"]), int(it["target"]), int(it.get("rest_seconds") or ex.default_rest_seconds),
                    load=loads.carry(ex.slug, it.get("load"), profile.strength_gear))


def build_session(user, version, profile, day, kind, seq, week, day_number, exercises):
    found = prescription(version, profile, day, kind, seq, week, exercises)
    if found is None:
        return None
    title, minutes, resolved = found
    s = ScheduledSession.objects.create(user=user, plan_version=version, date=day, kind=kind, title=title, week=week,
                                        day_number=day_number, seq=seq, minutes=minutes)
    _add_attempts(s, resolved, profile)
    return s


@transaction.atomic
def extend(user, until=None, start=None):
    """Create sessions after the last existing one, up to `until`. Never fills gaps (postponed origins stay empty)."""
    profile = user.profile
    version = latest_version(user)
    if version is None:
        return 0
    today = profile.today()
    until = until or today + dt.timedelta(days=HORIZON_DAYS)
    existing = ScheduledSession.objects.filter(user=user)
    last = existing.order_by("-date").values_list("date", flat=True).first()
    day = max(start or version.effective_date, (last + dt.timedelta(days=1)) if last else version.effective_date)
    from . import programs
    day = programs.not_before(user, day)
    seqs = {k: existing.filter(kind=k).count() for k in ("strength", "mobility")}
    newest = existing.filter(kind="strength").order_by("-seq").values_list("seq", flat=True).first()
    if newest is not None:
        seqs["strength"] = max(seqs["strength"], newest + 1)  # a day turned into recovery doesn't repeat the workout after it
    anchor = plan_anchor(user)
    exercises = exercises_for(user)
    made = 0
    while day <= until:
        kind = slot_kind(profile, day)
        if kind != "rest":
            week = (day - anchor).days // 7 + 1
            week_start = day - dt.timedelta(days=day.weekday())
            day_number = ScheduledSession.objects.filter(user=user, date__gte=week_start, date__lt=day).count() + 1
            if build_session(user, version, profile, day, kind, seqs[kind], week, day_number, exercises):
                seqs[kind] += 1
                made += 1
        day += dt.timedelta(days=1)
    return made


def ensure_horizon(user):
    withdraw_full_body(user)
    withdraw_overhead(user)
    profile = user.profile
    if not profile.onboarded_at:
        return
    last = ScheduledSession.objects.filter(user=user).order_by("-date").values_list("date", flat=True).first()
    if last is None or last < profile.today() + dt.timedelta(days=MIN_AHEAD_DAYS):
        extend(user, start=profile.today() if profile.paused_at else None)  # no missed workouts are made up for a pause


def future_unstarted(user, from_date):
    return ScheduledSession.objects.filter(user=user, date__gte=from_date, status="planned", started_at__isnull=True)


@transaction.atomic
def start_plan(user, start_date):
    from . import engine
    profile = user.profile
    template = engine.build(engine.inputs(profile))
    version = new_version(user, template, "starter", start_date, stage=template["meta"]["stage"],
                          rationale=" ".join(engine.rationale(template)))
    profile.onboarded_at = timezone.now()
    profile.save(update_fields=["onboarded_at"])
    extend(user, start=start_date)
    return version


@transaction.atomic
def regenerate(user, version, from_date):
    """Replace future unstarted sessions (plan revision, settings change). History is untouched. A day the member had
    switched to an indoor alternative stays switched, worked out again from the new session."""
    from . import indoor, programs
    from_date = programs.not_before(user, from_date)
    future = future_unstarted(user, from_date)
    places = dict(future.exclude(place="").values_list("date", "place"))
    future.delete()
    extend(user, start=from_date)
    indoor.reapply(user, places)


def is_full_body(version):
    from . import engine
    return version is not None and bool((engine.meta_of(version.template).get("inputs") or {}).get("full_body"))


def _carry(user, prev, profile):
    """The template whose progress a rebuilt plan keeps. Changing focus drops exercises, so progress on them is looked
    up in the last plan of the other focus while it is still recent enough to count as evidence."""
    from . import engine
    if is_full_body(prev) == profile.full_body:
        return prev.template
    after = prev
    for v in PlanVersion.objects.filter(user=user, number__lt=prev.number).order_by("-number"):
        if engine.own_program(v.template):
            continue
        if is_full_body(v) == profile.full_body:
            if (profile.today() - after.effective_date).days <= engine.WINDOW_DAYS:
                return {"strength": [*prev.template.get("strength", []), *v.template.get("strength", [])]}
            break
        after = v
    return prev.template


def rebuilt_template(user, profile=None, prev=None):
    """The current stage's template rebuilt for the (possibly changed) inputs, keeping progress already earned. `prev`: the
    plan version to continue from, the latest one if not given."""
    from . import engine, programs
    prev = prev or latest_version(user)
    profile = profile or user.profile
    if engine.own_program(prev.template):
        return programs.rebuilt(user, prev, profile)
    m = engine.meta_of(prev.template, prev.stage)
    inp = engine.inputs(profile)
    n, mode, reasons = m["stage"], m["mode"], []
    # a change can remove what the current stage needs (equipment, overhead): drop to the highest stage still safe
    while n > 1 and (n not in engine.S.active_stages() or any(st == "blocked" for _, st, _ in engine.stage_gates(n, inp))):
        n -= 1
    if n < m["stage"]:
        reasons.append(f"Stage {m['stage']} isn't available with your new answers, so the plan continues at Stage {n}.")
    if mode == "maintain":
        test = engine.latest_test(user, profile.today(), days=365)
        if test is None or test.count < inp["goal"]:
            mode = "build"  # a new, higher goal: building again, from the progress already earned
            reasons.append(f"Your new goal of {inp['goal']} is above your last recorded check, so the plan builds again.")
    t = engine.build(inp, n=n, mode=mode, carry=_carry(user, prev, profile))
    t["meta"]["reasons"] = reasons + t["meta"].get("reasons", [])
    return t


@transaction.atomic
def revise_from_settings(user, rationale="Settings changed"):
    prev = latest_version(user)
    if prev is None:
        return None
    from . import engine, programs
    today = user.profile.today()
    template = rebuilt_template(user)
    program = engine.own_program(template)
    v = new_version(user, template, "settings", today, rationale, stage=program["stage"] if program else template["meta"]["stage"])
    regenerate(user, v, today)
    if program:
        programs.trim_before_start(user)
    return v


class Refused(Exception):
    """A settings change that no longer applies. The message is safe to show; nothing was changed."""


def apply_settings(user, changes, base, reason, gear=None, answers=None):
    version = _apply_settings(user, changes, base, reason, gear, answers)
    withdraw_overhead(user)  # after the commit: it locks a session first, like the workout, and the profile never
    return version


@transaction.atomic
def _apply_settings(user, changes, base, reason, gear, answers):
    """Save previewed settings and rebuild the plan. Everything is re-checked under the member's lock, which turning a
    module off and deleting its weights also take, so an old preview can't bring either back."""
    from wellness.services import ModuleOff, require_on
    strength = bool(changes.keys() & {"training_focus", "strength_gear"})
    if strength and user.profile.training_focus != "program":  # before the profile, the order `wellness.services.set_enabled` locks in
        try:
            require_on(user, "strength")
        except ModuleOff:
            raise Refused("Full-body training was turned off since this preview. Nothing was changed.") from None
    profile = type(user.profile).objects.select_for_update().get(user=user)
    if latest_version(user).number != base:
        raise Refused("Your plan changed since this preview. Nothing was changed; try again.")
    if strength and (profile.strength_gear or {}) != (gear or {}):
        raise Refused("Your listed weights changed since this preview. Nothing was changed; try again.")
    if changes.keys() & {"safety_answers", "gentle_start"} and (profile.safety_answers or {}) != (answers or {}):
        raise Refused("Your safety answers changed since this preview. Nothing was changed; try again.")
    for k, v in changes.items():
        setattr(profile, k, dt.date.fromisoformat(v) if k == "target_date" and v else v)
    profile.save()
    user.profile = profile
    if (strength and changes.keys() <= {"training_focus", "strength_gear"} and not profile.full_body
            and not is_full_body(latest_version(user))):
        return None  # saved for later: nothing in the plan depends on it
    if changes.get("gentle_start"):
        _skip_missed(user, exercise__overhead=True)
    return revise_from_settings(user, reason)


def _skip_missed(user, **exercises):
    """A missed day could still be offered late on Today. One with these exercises stays in history as skipped instead."""
    ScheduledSession.objects.filter(
        user=user, date__lt=user.profile.today(), status="planned", started_at__isnull=True,
        pk__in=SessionExercise.objects.filter(session__user=user, **exercises).values("session"),
    ).update(status="skipped", status_reason="plan changed")


def _close_open_sets(user, **exercises):
    """The sets of these exercises still open in a started workout close as skipped. Logged sets stay."""
    pending = SetResult.objects.filter(status="pending", **{f"attempt__exercise__{k}": v for k, v in exercises.items()})
    started = ScheduledSession.objects.filter(user=user, started_at__isnull=False, finished_at__isnull=True,
                                              pk__in=pending.values("attempt__session"))
    if started.exists():
        with transaction.atomic():  # session before sets, the order the workout itself locks in
            held = [s.pk for s in started.order_by("pk").select_for_update()]
            open_sets = pending.filter(attempt__session__in=held)
            attempts = list(open_sets.values_list("attempt_id", flat=True))
            open_sets.update(status="skipped", logged_at=timezone.now())
            SessionExercise.objects.filter(pk__in=attempts).update(resting_until=None, stop_reason="withdrawn")


def withdraw_overhead(user):
    """Runs when the safety answers change, on Today and before every training write: while they rule out hanging
    and overhead work, none of it stays open in a started workout."""
    if type(user.profile).objects.filter(user=user, gentle_start=True).exists():
        _close_open_sets(user, overhead=True)


def _back_to_pull_ups(user, reason):
    """Future sessions follow the plan as it is without the full-body exercises."""
    _skip_missed(user, exercise__slug__in=catalog.FULL_BODY)
    revise_from_settings(user, reason)


def withdraw_full_body(user):
    """Runs before every page and training write. On a server without the full-body release, a plan made while it had one
    goes back to pull-ups, and the full-body sets still open in a started workout close as skipped. Logged sets,
    finished sessions, the member's choice and their weights stay."""
    from .stages import full_body_released
    if full_body_released():
        return
    _close_open_sets(user, slug__in=catalog.FULL_BODY)
    from . import engine
    if user.profile.training_focus == "program":
        if any(i["exercise"] in catalog.FULL_BODY for i in engine.items_of(latest_version(user).template)):
            with transaction.atomic():
                user.profile = type(user.profile).objects.select_for_update().get(user=user)
                _back_to_pull_ups(user, "Some exercises of your program aren't available, so it continues without them")
        return
    if user.profile.training_focus == "full_body" and is_full_body(latest_version(user)):
        with transaction.atomic():
            user.profile = type(user.profile).objects.select_for_update().get(user=user)
            if is_full_body(latest_version(user)):
                _back_to_pull_ups(user, "Full-body training isn't available yet, so the plan is back to pull-ups")


@transaction.atomic
def stop_full_body(user):
    """The strength module was turned off: future sessions go back to the pull-up plan. Listed weights are kept."""
    profile = type(user.profile).objects.select_for_update().get(user=user)
    if profile.training_focus != "full_body":
        return
    profile.training_focus = "pullups"
    profile.save(update_fields=["training_focus"])
    user.profile = profile
    if is_full_body(latest_version(user)):
        _back_to_pull_ups(user, "Full-body training turned off")


@transaction.atomic
def forget_gear(user):
    """Delete the listed weights. A full-body plan continues with the versions that need none."""
    profile = type(user.profile).objects.select_for_update().get(user=user)
    if not profile.strength_gear:
        return 0
    n, profile.strength_gear = loads.count(profile.strength_gear), {}
    profile.save(update_fields=["strength_gear"])
    user.profile = profile
    if profile.full_body:
        revise_from_settings(user, "Listed weights deleted")
    return n


# ---- can't train today ---------------------------------------------------------------------------------------------

def postpone_plan(session):
    """[(session, new_date)] for this session and every later unstarted one of the same kind."""
    profile = session.user.profile
    chain = list(future_unstarted(session.user, session.date).filter(kind=session.kind).order_by("date"))
    if not chain or chain[0].pk != session.pk:
        return []
    taken = set(ScheduledSession.objects.filter(user=session.user).exclude(pk__in=[c.pk for c in chain]).values_list("date", flat=True))
    dates = [c.date for c in chain]
    new = dates[1:] + [next_slot(profile, session.kind, dates[-1], taken | set(dates))]
    return list(zip(chain, new, strict=False))


def preview(session, action):
    """The next 7 days as they would look. Each: {date, label, changed}."""
    profile = session.user.profile
    start = session.date
    moves = {s.pk: d for s, d in postpone_plan(session)} if action == "postpone" else {}
    sessions = list(ScheduledSession.objects.filter(user=session.user, date__gte=start, date__lt=start + dt.timedelta(days=14)))
    by_date = {}
    for s in sessions:
        d = moves.get(s.pk, s.date)
        by_date[d] = s
    out = []
    for i in range(7):
        d = start + dt.timedelta(days=i)
        s = by_date.get(d)
        if s is None:
            label = "Postponed from here" if (action == "postpone" and d == start) else ("Rest" if slot_kind(profile, d) == "rest" else "Free")
            out.append({"date": d, "label": label, "changed": action == "postpone" and d == start})
        else:
            label = f"{s.get_kind_display()} · Week {s.week} Day {s.day_number}"
            if action == "skip" and s.pk == session.pk:
                label = "Skipped"
            if action == "shorter" and s.pk == session.pk:
                label += " · shorter"
            out.append({"date": d, "label": label, "changed": s.pk in moves and moves[s.pk] != s.date or (action != "postpone" and s.pk == session.pk)})
    return out


@transaction.atomic
def postpone(session):
    moves = postpone_plan(session)
    for s, new_date in reversed(moves):  # last first, so the (user, date) constraint never collides
        if s.original_date is None:
            s.original_date = s.date
        s.date = new_date
        s.save(update_fields=["date", "original_date"])
    return len(moves)


@transaction.atomic
def skip(session, reason=""):
    session.status = "skipped"
    session.status_reason = reason[:20]
    session.save(update_fields=["status", "status_reason"])


@transaction.atomic
def shorten(session):
    """Approved shorter variant: one set of each exercise. Only before the session starts."""
    if session.started_at or session.short:
        return
    for a in session.attempts.all():
        a.sets.filter(number__gt=1, status="pending").delete()
        a.sets_planned = 1
        a.save(update_fields=["sets_planned"])
    session.short = True
    session.minutes = max(5, session.minutes // 2)
    session.save(update_fields=["short", "minutes"])


def recovery(session):
    """What this strength session would be as a recovery day: the plan's own mobility day, or None if there is none."""
    if session.kind != "strength":
        return None
    return prescription(session.plan_version, session.user.profile, session.date, "mobility", 0, session.week, exercises_for(session.user))


@transaction.atomic
def recover(session):
    """This day becomes a recovery day: mobility instead of strength. Only before the session starts."""
    found = None if session.started_at else recovery(session)
    if found is None:
        raise ValueError("no recovery day for this session")
    session.attempts.all().delete()
    session.title, session.minutes, resolved = found
    session.kind, session.short, session.place, session.planned = "mobility", False, "", {}
    session.save(update_fields=["title", "minutes", "kind", "short", "place", "planned"])
    _add_attempts(session, resolved, session.user.profile)


def paused_on(profile):
    """The member's local day on which the current pause began, or None."""
    return profile.paused_at.astimezone(profile.tz).date() if profile.paused_at else None


def in_pause(session, profile):
    """Whether this past day went by untrained because the plan was paused. It wasn't missed, now or after resuming."""
    if session.started_at:
        return False
    if session.status == "skipped":
        return session.status_reason == "paused"
    since = paused_on(profile)
    return session.status == "planned" and since is not None and since <= session.date < profile.today()


@transaction.atomic
def pause(user, reason, session=None):
    profile = user.profile
    profile.paused_at = timezone.now()
    profile.pause_reason = reason
    profile.save(update_fields=["paused_at", "pause_reason"])
    if session is not None and session.status == "planned" and not session.started_at:
        skip(session, reason)


@transaction.atomic
def restart(user, reduced=False, reason="paused"):
    """Missed days stay as skipped records; the plan continues from today at the same level, optionally reduced.
    Never makes up missed sessions and never increases anything. The sessions ahead stay as they are, with every change
    the member made or approved in them."""
    profile = user.profile
    today = profile.today()
    ScheduledSession.objects.filter(user=user, date__lt=today, status="planned", started_at__isnull=True).update(
        status="skipped", status_reason=reason)
    extend(user, start=today)
    if reduced:
        for s in future_unstarted(user, today).filter(kind="strength").order_by("date")[:3]:
            shorten(s)


@transaction.atomic
def resume(user, reduced=False):
    """Restart after a pain or illness pause, explicitly chosen by the user."""
    profile = user.profile
    since = paused_on(profile)
    if since:  # what was missed before the pause stays missed; `restart` marks only the days in it as paused
        ScheduledSession.objects.filter(user=user, date__lt=since, status="planned", started_at__isnull=True).update(
            status="skipped", status_reason="missed")
    profile.paused_at = None
    profile.pause_reason = ""
    profile.save(update_fields=["paused_at", "pause_reason"])
    restart(user, reduced=reduced, reason="paused")
