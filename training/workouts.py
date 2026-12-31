"""Workout execution: every write is atomic, owned by request.user, and never marks an unlogged set complete."""
import datetime as dt

from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from . import library, loads, planner
from accounts.models import Profile

from .models import ClientReceipt, ScheduledSession, SessionExercise, SetResult

MAX_HOLD_SECONDS = 3600
MAX_REPS = 99


OVERDUE_DAYS = 2  # an unstarted session can still be done this many days late (same window as Today)


class Refused(Exception):
    """A request that is understood but not allowed in the current state (409)."""


class Conflict(Refused):
    """A set submission that does not match what is already recorded. Nothing was saved; the client must reconcile."""

    def __init__(self, message, recorded=None):
        super().__init__(message)
        self.recorded = recorded or {}


def _mark_started(session, now):
    changed = []
    if session.started_at is None:
        session.started_at = now
        changed.append("started_at")
    if session.status in ("planned", "paused"):
        session.status = "in_progress"
        session.paused_at = None
        changed += ["status", "paused_at"]
    if changed:
        session.save(update_fields=changed)


def _check_open(session):
    if session.finished_at is not None or session.status in ("completed", "partial", "skipped"):
        raise Refused("This session is finished.")


def todays_session(user, today):
    """The one session Today offers: today's own, or else the most recent unstarted session from the last
    OVERDUE_DAYS days when nothing was trained since. Returns (session or None, overdue). Training writes accept
    only this session (or one already started today), so a stale or direct link can never stack a second workout.
    A session already started today comes first, whatever its date: an overdue workout begun today is today's
    workout (to resume, or to show as done) and nothing else is offered beside it."""
    tz = Profile.objects.get(user=user).tz
    day_start = dt.datetime.combine(today, dt.time.min, tzinfo=tz)
    started = (ScheduledSession.objects.filter(user=user, started_at__gte=day_start,
                                               started_at__lt=day_start + dt.timedelta(days=1))
               .exclude(status="skipped").order_by("-started_at").first())
    if started is not None:
        return started, started.date != today
    s = ScheduledSession.objects.filter(user=user, date=today).first()
    if s is not None and s.status != "skipped":
        return s, False
    overdue = (ScheduledSession.objects.filter(user=user, status="planned", started_at__isnull=True, date__lt=today,
                                               date__gte=today - dt.timedelta(days=OVERDUE_DAYS)).order_by("-date").first())
    if overdue and not ScheduledSession.objects.filter(user=user, date__gt=overdue.date, date__lte=today,
                                                       started_at__isnull=False).exists():
        return overdue, True
    return s, False


def _check_trainable(session):
    """Training writes (start, log, hold, next set, swap) need an open session, an active plan, and the session Today
    offers. Call with the session row locked. Viewing, finishing, correcting and undoing stay allowed while paused."""
    _check_open(session)
    profile = Profile.objects.get(user_id=session.user_id)  # fresh: a pause may have just been committed
    if profile.paused_at:
        raise Refused("Your plan is paused. Resume it on Today before training again.")
    today = profile.today()
    if session.started_at is not None:
        if session.started_at.astimezone(profile.tz).date() != today:
            raise Refused("That workout was from an earlier day and is closed. Today's plan is on Today.")
        return
    if session.date > today:
        raise Refused("This session is not due yet.")
    offered, _overdue = todays_session(session.user, today)
    if offered is None or offered.pk != session.pk:
        raise Refused("That isn't today's workout. Today shows what to train now.")


def close_stale(user):
    """Unfinished sessions started on an earlier local day are closed as partial: unfinished sets never carry over.
    Runs before every training write (and on Today) in its own transaction, locking each row it closes."""
    planner.withdraw_full_body(user)
    planner.withdraw_overhead(user)
    profile = Profile.objects.get(user=user)
    today = profile.today()
    with transaction.atomic():
        for s in ScheduledSession.objects.select_for_update().filter(user=user, finished_at__isnull=True,
                                                                     status__in=["in_progress", "paused"]):
            began = s.started_at.astimezone(profile.tz).date() if s.started_at else s.date
            if began < today:  # an overdue session started today is today's workout, not a stale one
                s.status = "partial"
                s.finished_at = timezone.now()
                s.save(update_fields=["status", "finished_at"])


def _locked_attempt(user, attempt_pk):
    session_pk = SessionExercise.objects.values_list("session_id", flat=True).get(pk=attempt_pk, session__user=user)
    _lock_session(user, session_pk)
    return SessionExercise.objects.select_for_update().select_related("session").get(pk=attempt_pk)


def _lock_session(user, session_pk):
    """Every write to a session locks its row first, so train, stop, undo and finish on one session are serialised
    (and always in the same order: session, then its exercises and sets)."""
    return ScheduledSession.objects.select_for_update().get(pk=session_pk, user=user)


def start(user, session_pk):
    close_stale(user)
    try:
        return _start(user, session_pk)
    except ScheduledSession.DoesNotExist:
        raise Refused("Your plan changed. Today shows what to train now.") from None


@transaction.atomic
def _start(user, session_pk):
    session = _lock_session(user, session_pk)
    if session.finished_at is None:
        _check_trainable(session)
        _mark_started(session, timezone.now())
    return session, next_open_attempt(session)


def next_open_attempt(session, after=None):
    attempts = list(session.attempts.prefetch_related("sets"))
    if after is not None:
        later = [a for a in attempts if a.order > after.order]
        attempts = later + [a for a in attempts if a.order <= after.order and a.pk != after.pk]
    for a in attempts:
        if any(s.status == "pending" for s in a.sets.all()):
            return a
    return None


def _payload(set_pk, actual, skipped):
    return f"{set_pk}:{'skip' if skipped else ('' if actual is None else int(actual))}"


def _replayed(prior, set_pk, payload):
    """A client_id seen before. Acknowledge only the identical submission; it is never re-applied, so a set the user
    undid (or an extra set they deleted) after it was saved stays undone."""
    if prior.set_pk != int(set_pk) or prior.payload != payload:
        raise Conflict("This entry id was already used for a different set or value.")
    return prior.set_result, True


def log_set(user, set_pk, actual=None, skipped=False, client_id=""):
    """Returns (set_result, duplicate). The submission applies to exactly set_pk, never to another set.
    Raises SetResult.DoesNotExist for a set that isn't the user's, Conflict, Refused, ValueError."""
    client_id = (client_id or "").strip()[:64]
    payload = _payload(set_pk, actual, skipped)
    if client_id:
        prior = ClientReceipt.objects.filter(user=user, client_id=client_id).select_related("set_result").first()
        if prior:
            return _replayed(prior, set_pk, payload)  # acknowledged before: answered the same way, even a day later
    close_stale(user)
    try:
        with transaction.atomic():
            receipt = (ClientReceipt.objects.create(user=user, client_id=client_id, set_pk=int(set_pk), payload=payload)
                       if client_id else None)
            result = _log_set_locked(user, set_pk, actual, skipped)
            if receipt:
                receipt.set_result = result[0]
                receipt.save(update_fields=["set_result"])
            return result
    except IntegrityError:
        # The same client_id committed concurrently: answer as the first request did, without logging twice.
        prior = ClientReceipt.objects.filter(user=user, client_id=client_id).select_related("set_result").first()
        if prior:
            return _replayed(prior, set_pk, payload)
        raise


def _recorded(target, unit):
    return {"set": target.number, "status": target.status, "actual": target.actual, "unit": unit}


def _log_set_locked(user, set_pk, actual, skipped):
    target = SetResult.objects.select_related("attempt").get(pk=set_pk, attempt__session__user=user)
    session = _lock_session(user, target.attempt.session_id)
    attempt = SessionExercise.objects.select_for_update().get(pk=target.attempt_id)
    _check_trainable(session)
    target.refresh_from_db()
    if target.status != "pending":
        # Already recorded (another tab, a repeated tap, an older offline entry). The identical submission is a
        # harmless repeat; anything else is a conflict. It is never moved onto another set.
        same = (target.status == "skipped") if skipped else (
            target.status in ("completed", "partial") and (actual is None or target.actual == int(actual)))
        if same:
            return target, True
        raise Conflict(f"Set {target.number} was already recorded.", _recorded(target, attempt.unit))
    now = timezone.now()
    if skipped:
        target.status, target.actual = "skipped", None
    else:
        if attempt.unit == "seconds" and target.started_at and actual is None:
            actual = int(round((now - target.started_at).total_seconds()))
        if actual is None:
            raise ValueError("actual is required")
        actual = int(actual)
        limit = MAX_HOLD_SECONDS if attempt.unit == "seconds" else MAX_REPS
        if actual < 0 or actual > limit:
            raise ValueError("actual out of range")
        target.actual = actual  # zero is stored as zero, never as null
        target.status = "completed" if actual >= target.target else "partial"
        target.load = attempt.weight
    target.logged_at = now
    target.save(update_fields=["status", "actual", "logged_at", "load"])
    _mark_started(session, now)
    has_pending = attempt.sets.filter(status="pending").exists()
    attempt.resting_until = now + dt.timedelta(seconds=attempt.rest_seconds) if has_pending and not skipped else None
    attempt.save(update_fields=["resting_until"])
    return target, False


def start_hold(user, set_pk):
    close_stale(user)
    return _start_hold(user, set_pk)


@transaction.atomic
def _start_hold(user, set_pk):
    s = SetResult.objects.select_related("attempt").get(pk=set_pk, attempt__session__user=user)
    session = _lock_session(user, s.attempt.session_id)
    s = SetResult.objects.select_for_update().select_related("attempt__session").get(pk=set_pk)
    _check_trainable(session)
    if s.status == "pending" and s.started_at is None:
        s.started_at = timezone.now()
        s.save(update_fields=["started_at"])
        _mark_started(s.attempt.session, s.started_at)
    return s


def next_set(user, attempt_pk):
    close_stale(user)
    return _next_set(user, attempt_pk)


@transaction.atomic
def _next_set(user, attempt_pk):
    a = _locked_attempt(user, attempt_pk)
    _check_trainable(a.session)
    a.resting_until = None
    a.save(update_fields=["resting_until"])
    return a


@transaction.atomic
def undo_last(user, attempt_pk):
    a = _locked_attempt(user, attempt_pk)
    _check_open(a.session)
    last = a.sets.exclude(status="pending").order_by("-logged_at", "-number").first()
    if last is None or a.stop_reason == "withdrawn":  # those sets were closed by the server and must not reopen
        return a
    if a.exercise.overhead and Profile.objects.get(user=user).gentle_start:  # nor may one the safety answers now rule out
        return a
    if last.is_extra:
        last.delete()
    else:
        last.status, last.actual, last.logged_at, last.started_at, last.load = "pending", None, None, None, ""
        last.save(update_fields=["status", "actual", "logged_at", "started_at", "load"])
    a.resting_until = None
    a.save(update_fields=["resting_until"])
    return a


def reopen_set(user, set_pk):
    close_stale(user)
    return _reopen_set(user, set_pk)


@transaction.atomic
def _reopen_set(user, set_pk):
    """Go back to a set the member skipped, whichever it was, and do it now. A repeated tap changes nothing."""
    s = SetResult.objects.get(pk=set_pk, attempt__session__user=user)
    a = _locked_attempt(user, s.attempt_id)
    _check_trainable(a.session)
    s.refresh_from_db()
    if s.status != "skipped":
        return s
    if not can_reopen(a, Profile.objects.get(user=user)):
        raise Refused("That exercise isn't available to you now.")
    a.sets.filter(status="pending").update(started_at=None)  # a hold left running starts again when its turn comes
    s.status, s.logged_at, s.started_at = "pending", None, None
    s.save(update_fields=["status", "logged_at", "started_at"])
    a.resting_until = None
    a.save(update_fields=["resting_until"])
    return s


def can_reopen(attempt, profile):
    """Sets the server closed never reopen, nor an exercise the safety answers now rule out."""
    return attempt.stop_reason != "withdrawn" and not (attempt.exercise.overhead and profile.gentle_start)


@transaction.atomic
def mark_done(user, set_pk):
    """A set skipped by mistake was done: logged at its target. Never overwrites a number already logged."""
    s = SetResult.objects.select_related("attempt").get(pk=set_pk, attempt__session__user=user)
    _lock_session(user, s.attempt.session_id)
    s.refresh_from_db()
    return edit_set(user, set_pk, s.target) if s.status == "skipped" else s


@transaction.atomic
def edit_set(user, set_pk, actual):
    """Correct a number on the recap, or give a skipped set the one it was done with. Finished sessions stay editable for 24 hours, then they are history."""
    s = SetResult.objects.select_related("attempt").get(pk=set_pk, attempt__session__user=user)
    session = _lock_session(user, s.attempt.session_id)
    s = SetResult.objects.select_for_update().select_related("attempt__session").get(pk=set_pk)
    if session.finished_at and timezone.now() - session.finished_at > dt.timedelta(hours=24):
        raise Refused("Sessions can be corrected for 24 hours after finishing.")
    if s.status in ("pending", "stopped") or (s.status == "skipped" and s.attempt.stop_reason == "withdrawn"):
        raise Refused("Only logged or skipped sets can be corrected here.")
    limit = MAX_HOLD_SECONDS if s.attempt.unit == "seconds" else MAX_REPS
    actual = int(actual)
    if not 0 <= actual <= limit:
        raise ValueError("actual out of range")
    if s.status == "skipped":  # done after all: from here on it counts like any set logged with its weight
        s.load = s.attempt.weight
        if session.finished_at is None:
            s.logged_at = timezone.now()
    s.actual = actual
    s.status = "completed" if actual >= s.target else "partial"
    s.save(update_fields=["actual", "status", "load", "logged_at"])
    if session.finished_at is not None:
        session.status = "completed" if is_complete(session) else "partial"
        session.save(update_fields=["status"])
    return s


def weight_options(attempt, profile):
    """The listed weights the member may use here. A planned weight is a ceiling: lighter is always fine, heavier comes
    from an accepted suggestion."""
    listed = loads.options(attempt.exercise.slug, profile.strength_gear)
    return [o for o in listed if not attempt.load or not loads.is_heavier(o, attempt.load)]


def choose_weight(user, attempt_pk, label):
    close_stale(user)
    return _choose_weight(user, attempt_pk, label)


@transaction.atomic
def _choose_weight(user, attempt_pk, label):
    """The weight for the sets still to do. Sets already logged keep the weight they were done with."""
    a = _locked_attempt(user, attempt_pk)
    _check_trainable(a.session)
    if a.stop_reason == "withdrawn":
        raise Refused("That exercise isn't available yet.")
    if not library.takes(a.exercise.slug) or label not in weight_options(a, Profile.objects.get(user=user)):
        raise Refused("Choose one of the weights shown.")
    a.load_chosen = label
    a.save(update_fields=["load_chosen"])
    return a


def carry_weight(attempt, alternative, profile):
    """(load, load_chosen) when another exercise takes over: kept only where that one can use the same weight."""
    return tuple(loads.carry(alternative.slug, x, profile.strength_gear) for x in (attempt.load, attempt.load_chosen))


def swap(user, attempt_pk, alternative, reason=""):
    close_stale(user)
    try:
        return _swap(user, attempt_pk, alternative, reason)
    except SessionExercise.DoesNotExist:
        raise Refused("Your plan changed. Today shows what to train now.") from None


@transaction.atomic
def _swap(user, attempt_pk, alternative, reason=""):
    """Use an approved alternative. Sets already logged stay with the original exercise."""
    a = _locked_attempt(user, attempt_pk)
    _check_trainable(a.session)
    if a.unit != alternative.unit or not a.exercise.approved_alternatives().filter(alternative=alternative).exists():
        raise Refused("Not an approved alternative.")
    from . import safety
    why = safety.swap_error(a, alternative)
    if why:
        raise Refused(why)
    profile = Profile.objects.get(user=user)
    if not alternative.usable_with(profile.has_at(a.session.place)) or (profile.gentle_start and alternative.overhead):
        raise Refused("That alternative needs equipment you haven't listed, or your safety answers rule it out.")
    original = a.substituted_from or a.exercise
    pending = list(a.sets.filter(status="pending").order_by("number"))
    if not pending:
        raise Refused("Every set of this exercise is already logged.")
    load, chosen = carry_weight(a, alternative, profile)
    if len(pending) == a.sets.count():
        a.load, a.load_chosen = load, chosen
        a.substituted_from = original
        a.exercise = alternative
        a.unit = alternative.unit
        a.substitution_reason = reason[:12]
        a.resting_until = None
        a.save()
        return a
    SessionExercise.objects.filter(session=a.session, order__gt=a.order).update(order=F("order") + 1)
    new = SessionExercise.objects.create(
        session=a.session, order=a.order + 1, exercise=alternative, substituted_from=original, substitution_reason=reason[:12],
        sets_planned=len(pending), target=a.target, unit=alternative.unit, rest_seconds=a.rest_seconds,
        load=load, load_chosen=chosen)
    for i, s in enumerate(pending, start=1):
        s.delete()
        SetResult.objects.create(attempt=new, number=i, target=a.target)
    a.sets_planned = a.sets.count()
    a.resting_until = None
    a.save(update_fields=["sets_planned", "resting_until"])
    return new


def stop(user, session_pk, reason, current_attempt=None):
    close_stale(user)
    return _stop(user, session_pk, reason, current_attempt)


@transaction.atomic
def _stop(user, session_pk, reason, current_attempt=None):
    """pain or unwell: stop every remaining set, pause the plan, go to the recap. time: go to the recap.
    pause: come back today. Unlogged sets are never marked complete."""
    session = _lock_session(user, session_pk)
    if reason in ("pain", "unwell") and (session.finished_at is not None or session.status == "skipped"):
        # A safety stop is never refused: on a session that is already closed it still pauses the plan.
        planner.pause(user, reason)
        return "recap"
    _check_open(session)
    now = timezone.now()
    if reason in ("pain", "unwell"):
        # No training continues after pain or illness: not the next exercise, not the next session, until the
        # user explicitly resumes the plan.
        attempt = current_attempt or next_open_attempt(session)
        if reason == "pain" and attempt is not None:
            attempt.stop_reason = "pain"
            attempt.save(update_fields=["stop_reason"])
        for a in session.attempts.all():
            a.sets.filter(status="pending").update(status="stopped", logged_at=now)
        session.attempts.update(resting_until=None)
        planner.pause(user, reason)
        session.status_reason = reason
        session.save(update_fields=["status_reason"])
        return "recap"
    if reason == "time":
        return "recap"
    if reason == "pause":
        session.status = "paused"
        session.paused_at = now
        session.save(update_fields=["status", "paused_at"])
        return "today"
    raise ValueError("unknown reason")


def is_complete(session):
    """Full completion: every planned set met its target. 5/6 or 0/6 is recorded, but it is partial."""
    sets = SetResult.objects.filter(attempt__session=session)
    return sets.exists() and not sets.exclude(status="completed").exists()


@transaction.atomic
def finish(user, session_pk, difficulty="", discomfort="", note=""):
    """Idempotent: a second finish (double tap, back button) returns the session unchanged."""
    session = _lock_session(user, session_pk)
    if session.finished_at is not None:
        return session
    if session.status == "skipped" or session.started_at is None:
        raise Refused("Only a session you started can be finished.")
    session.finished_at = timezone.now()
    session.status = "completed" if is_complete(session) else "partial"
    session.difficulty = difficulty if difficulty in dict(ScheduledSession.DIFFICULTY) else ""
    session.discomfort = discomfort if discomfort in dict(ScheduledSession.DISCOMFORT) else ""
    session.note = (note or "")[:2000]
    session.save()
    if session.discomfort == "stopped":
        planner.pause(user, "pain")
    return session
