"""The server accepts training only for the session Today offers (owner's RC review, item 2): no stacking through
stale or direct links, sessions closed across the local day boundary, and train/stop writes serialised."""
import datetime as dt
from zoneinfo import ZoneInfo
import threading

import pytest
from django.db import connection, transaction
from django.urls import reverse
from django.utils import timezone

from conftest import due
from training import workouts
from training.models import ClientReceipt, ScheduledSession, SetResult


def strength(user):
    return ScheduledSession.objects.filter(user=user, kind="strength").order_by("date")


def move(session, date, **extra):
    """Put a session on a date (one session per day: whatever is there moves far away)."""
    ScheduledSession.objects.filter(user=session.user, date=date).exclude(pk=session.pk).update(
        date=dt.date(2099, 1, 1) + dt.timedelta(days=session.pk % 3000 + 7))
    ScheduledSession.objects.filter(pk=session.pk).update(date=date, **extra)
    session.refresh_from_db()
    return session


def first_set(session):
    return SetResult.objects.filter(attempt__session=session).order_by("attempt__order", "number").first()


@pytest.mark.django_db
def test_direct_link_to_another_session_cannot_stack_a_second_workout(planned_user):
    today_s, other = strength(planned_user)[:2]
    due(today_s)
    workouts.start(planned_user, today_s.pk)
    workouts.log_set(planned_user, first_set(today_s).pk, actual=8)
    workouts.finish(planned_user, today_s.pk)
    # A session from yesterday that Today no longer offers (today's was trained), reached by URL.
    move(other, today_s.date - dt.timedelta(days=1))
    with pytest.raises(workouts.Refused):
        workouts.start(planned_user, other.pk)
    with pytest.raises(workouts.Refused):
        workouts.log_set(planned_user, first_set(other).pk, actual=8, client_id="direct-1")
    other.refresh_from_db()
    assert other.started_at is None and first_set(other).status == "pending"


@pytest.mark.django_db
def test_overdue_session_is_trainable_only_when_today_offers_it(planned_user):
    today = planned_user.profile.today()
    ScheduledSession.objects.filter(user=planned_user, date=today).update(date=dt.date(2099, 1, 1))
    older, newer = strength(planned_user).exclude(date=dt.date(2099, 1, 1))[:2]
    move(older, today - dt.timedelta(days=2), status="planned", started_at=None)
    move(newer, today - dt.timedelta(days=1), status="planned", started_at=None)
    offered, overdue = workouts.todays_session(planned_user, today)
    assert overdue and offered.pk == newer.pk  # the most recent missed one, never both
    with pytest.raises(workouts.Refused):
        workouts.start(planned_user, older.pk)
    workouts.start(planned_user, newer.pk)
    workouts.log_set(planned_user, first_set(newer).pk, actual=8)  # started today: trainable although dated yesterday


@pytest.mark.django_db
def test_overdue_workout_started_today_stays_todays_through_resume_and_finish(planned_user, client_for):
    """Owner review of 391fc20: leaving and reopening Today must offer Resume, then show it done, never rest."""
    today = planned_user.profile.today()
    ScheduledSession.objects.filter(user=planned_user, date=today).update(date=dt.date(2099, 1, 1))
    older, newer = strength(planned_user).exclude(date=dt.date(2099, 1, 1))[:2]
    move(older, today - dt.timedelta(days=2), status="planned", started_at=None)
    move(newer, today - dt.timedelta(days=1), status="planned", started_at=None)
    web = client_for(planned_user)
    web.post(reverse("workouts:start", args=[newer.pk]))
    workouts.log_set(planned_user, first_set(newer).pk, actual=8)
    day = web.get(reverse("today")).context["day"]  # the user left the workout and came back
    assert (day["pk"], day["state"]) == (newer.pk, "resumed")
    with pytest.raises(workouts.Refused):
        workouts.start(planned_user, older.pk)  # still no second workout today
    web.post(reverse("workouts:finish", args=[newer.pk]))
    day = web.get(reverse("today")).context["day"]
    assert (day["pk"], day["state"]) == (newer.pk, "done")
    with pytest.raises(workouts.Refused):
        workouts.start(planned_user, older.pk)


@pytest.mark.django_db
def test_session_started_yesterday_is_closed_not_continued(planned_user):
    s = due(strength(planned_user)[0])
    workouts.start(planned_user, s.pk)
    done = first_set(s)
    workouts.log_set(planned_user, done.pk, actual=8, client_id="before-midnight")
    # The local day rolls over with the session still open (Today hasn't been opened since).
    move(s, s.date - dt.timedelta(days=1), started_at=timezone.now() - dt.timedelta(days=1))
    pending = SetResult.objects.filter(attempt__session=s, status="pending").first()
    with pytest.raises(workouts.Refused):
        workouts.log_set(planned_user, pending.pk, actual=8, client_id="after-midnight")
    s.refresh_from_db()
    assert s.status == "partial" and s.finished_at is not None
    done.refresh_from_db()
    assert done.status == "completed" and done.actual == 8  # what was recorded stays recorded
    pending.refresh_from_db()
    assert pending.status == "pending"  # an unlogged set is never marked done
    # The entry acknowledged before midnight is still acknowledged the same way when replayed.
    result, duplicate = workouts.log_set(planned_user, done.pk, actual=8, client_id="before-midnight")
    assert duplicate and result.pk == done.pk


@pytest.mark.django_db
def test_today_closes_stale_session_and_offers_today(planned_user, client_for):
    s = due(strength(planned_user)[0])
    workouts.start(planned_user, s.pk)
    move(s, s.date - dt.timedelta(days=1), started_at=timezone.now() - dt.timedelta(days=1))
    r = client_for(planned_user).get(reverse("today"))
    assert r.status_code == 200
    assert ScheduledSession.objects.get(pk=s.pk).status == "partial"


@pytest.mark.django_db
def test_pain_stop_on_a_closed_session_still_pauses_the_plan(planned_user):
    s = due(strength(planned_user)[0])
    workouts.start(planned_user, s.pk)
    workouts.log_set(planned_user, first_set(s).pk, actual=8)
    workouts.finish(planned_user, s.pk)
    assert workouts.stop(planned_user, s.pk, "pain") == "recap"
    planned_user.profile.refresh_from_db()
    assert planned_user.profile.paused_at is not None


@pytest.mark.django_db(transaction=True)
def test_set_logged_during_a_pain_stop_waits_and_is_refused(planned_user):
    s = due(strength(planned_user)[0])
    workouts.start(planned_user, s.pk)
    target = first_set(s)
    outcome = {}

    def log_from_other_tab():
        try:
            workouts.log_set(planned_user, target.pk, actual=8, client_id="racing-tab")
            outcome["result"] = "saved"
        except workouts.Refused as e:
            outcome["result"] = f"refused: {e}"
        finally:
            connection.close()

    with transaction.atomic():
        workouts._stop(planned_user, s.pk, "pain")  # holds the session lock until this block commits
        other = threading.Thread(target=log_from_other_tab)
        other.start()
        other.join(timeout=1.5)
        assert other.is_alive(), "the log must wait for the stop instead of writing beside it"
    other.join(timeout=10)
    assert outcome["result"].startswith("refused")
    target.refresh_from_db()
    assert target.status == "stopped" and target.actual is None
    assert not ClientReceipt.objects.filter(client_id="racing-tab").exists()  # never acknowledged


@pytest.mark.django_db
def test_today_says_when_the_workout_started_in_the_members_own_time(planned_user, client_for):
    zone = ZoneInfo("Pacific/Kiritimati")  # 14 hours ahead of the server, so the date differs too for most of the day
    planned_user.profile.timezone = str(zone)
    planned_user.profile.save(update_fields=["timezone"])
    s = strength(planned_user).first()
    web = client_for(planned_user)
    move(s, planned_user.profile.today(), status="planned", started_at=None)
    ScheduledSession.objects.filter(user=planned_user, date=s.date).exclude(pk=s.pk).update(date=dt.date(2099, 1, 1))
    web.post(reverse("workouts:start", args=[s.pk]))
    s.refresh_from_db()
    assert f"Started {s.started_at.astimezone(zone):%-H:%M}." in web.get(reverse("today")).content.decode()
