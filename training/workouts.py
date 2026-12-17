"""Workout execution: every write is atomic, owned by request.user, and never marks an unlogged set complete."""
import datetime as dt

from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from . import planner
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


def _check_trainable(session):
    """Training writes (start, log, hold, next set, swap) need an open session, an active plan and an eligible date.
    Viewing, finishing, correcting and undoing stay allowed while the plan is paused."""
    _check_open(session)
    profile = Profile.objects.get(user_id=session.user_id)  # fresh: a pause may have just been saved
    if profile.paused_at:
        raise Refused("Your plan is paused. Resume it on Today before training again.")
    today = profile.today()
    if session.date > today:
        raise Refused("This session is not due yet.")
    if session.started_at is None and session.date < today - dt.timedelta(days=OVERDUE_DAYS):
        raise Refused("This session is too far in the past to start now.")


@transaction.atomic
def start(user, session_pk):
    session = ScheduledSession.objects.select_for_update().get(pk=session_pk, user=user)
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
            return _replayed(prior, set_pk, payload)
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
    target = SetResult.objects.select_related("attempt__session").get(pk=set_pk, attempt__session__user=user)
    attempt = SessionExercise.objects.select_for_update().get(pk=target.attempt_id)
    session = attempt.session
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
    target.logged_at = now
    target.save(update_fields=["status", "actual", "logged_at"])
    _mark_started(session, now)
    has_pending = attempt.sets.filter(status="pending").exists()
    attempt.resting_until = now + dt.timedelta(seconds=attempt.rest_seconds) if has_pending and not skipped else None
    attempt.save(update_fields=["resting_until"])
    return target, False


@transaction.atomic
def start_hold(user, set_pk):
    s = SetResult.objects.select_for_update().select_related("attempt__session").get(pk=set_pk, attempt__session__user=user)
    _check_trainable(s.attempt.session)
    if s.status == "pending" and s.started_at is None:
        s.started_at = timezone.now()
        s.save(update_fields=["started_at"])
        _mark_started(s.attempt.session, s.started_at)
    return s


@transaction.atomic
def next_set(user, attempt_pk):
    a = SessionExercise.objects.select_for_update().select_related("session").get(pk=attempt_pk, session__user=user)
    _check_trainable(a.session)
    a.resting_until = None
    a.save(update_fields=["resting_until"])
    return a


@transaction.atomic
def undo_last(user, attempt_pk):
    a = SessionExercise.objects.select_for_update().select_related("session").get(pk=attempt_pk, session__user=user)
    _check_open(a.session)
    last = a.sets.exclude(status="pending").order_by("-logged_at", "-number").first()
    if last is None:
        return a
    if last.is_extra:
        last.delete()
    else:
        last.status, last.actual, last.logged_at, last.started_at = "pending", None, None, None
        last.save(update_fields=["status", "actual", "logged_at", "started_at"])
    a.resting_until = None
    a.save(update_fields=["resting_until"])
    return a


@transaction.atomic
def edit_set(user, set_pk, actual):
    """Correct a number on the recap. Finished sessions stay editable for 24 hours, then they are history."""
    s = SetResult.objects.select_for_update().select_related("attempt__session").get(pk=set_pk, attempt__session__user=user)
    session = s.attempt.session
    if session.finished_at and timezone.now() - session.finished_at > dt.timedelta(hours=24):
        raise Refused("Sessions can be corrected for 24 hours after finishing.")
    if s.status in ("pending", "skipped", "stopped"):
        raise Refused("Only logged sets can be corrected here.")
    limit = MAX_HOLD_SECONDS if s.attempt.unit == "seconds" else MAX_REPS
    actual = int(actual)
    if not 0 <= actual <= limit:
        raise ValueError("actual out of range")
    s.actual = actual
    s.status = "completed" if actual >= s.target else "partial"
    s.save(update_fields=["actual", "status"])
    if session.finished_at is not None:
        session.status = "completed" if is_complete(session) else "partial"
        session.save(update_fields=["status"])
    return s


@transaction.atomic
def swap(user, attempt_pk, alternative, reason=""):
    """Use an approved alternative. Sets already logged stay with the original exercise."""
    a = SessionExercise.objects.select_for_update().select_related("session").get(pk=attempt_pk, session__user=user)
    _check_trainable(a.session)
    if not a.exercise.alternative_links.filter(alternative=alternative).exists():
        raise Refused("Not an approved alternative.")
    original = a.substituted_from or a.exercise
    pending = list(a.sets.filter(status="pending").order_by("number"))
    if not pending:
        raise Refused("Every set of this exercise is already logged.")
    if len(pending) == a.sets.count():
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
        sets_planned=len(pending), target=a.target, unit=alternative.unit, rest_seconds=a.rest_seconds)
    for i, s in enumerate(pending, start=1):
        s.delete()
        SetResult.objects.create(attempt=new, number=i, target=a.target)
    a.sets_planned = a.sets.count()
    a.resting_until = None
    a.save(update_fields=["sets_planned", "resting_until"])
    return new


@transaction.atomic
def stop(user, session_pk, reason, current_attempt=None):
    """pain or unwell: stop every remaining set, pause the plan, go to the recap. time: go to the recap.
    pause: come back today. Unlogged sets are never marked complete."""
    session = ScheduledSession.objects.select_for_update().get(pk=session_pk, user=user)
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
    session = ScheduledSession.objects.select_for_update().get(pk=session_pk, user=user)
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
