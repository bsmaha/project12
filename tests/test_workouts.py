import datetime as dt
import json

import pytest
from django.urls import reverse
from django.utils import timezone

from conftest import due, make_user
from training import planner, workouts
from training.models import ClientReceipt, ScheduledSession, SetResult


def first_session(user, kind="strength"):
    return due(ScheduledSession.objects.filter(user=user, kind=kind).order_by("date").first())


def first_set(session, unit="reps"):
    return SetResult.objects.filter(attempt__session=session, attempt__unit=unit).order_by("attempt__order", "number").first()


@pytest.mark.django_db
def test_one_tap_partial_zero_and_skip(planned_user, client_for):
    c = client_for(planned_user)
    s = first_session(planned_user)
    a = s.attempts.filter(unit="reps").first()
    s1, s2 = list(a.sets.all())[:2]
    c.post(reverse("workouts:log_set", args=[s1.pk]), {"actual": s1.target})
    c.post(reverse("workouts:log_set", args=[s2.pk]), {"actual": 0})
    s1.refresh_from_db(); s2.refresh_from_db()
    assert (s1.status, s1.actual) == ("completed", s1.target)
    assert (s2.status, s2.actual) == ("partial", 0)  # zero recorded, not null
    other = SetResult.objects.filter(attempt__session=s).exclude(pk__in=[s1.pk, s2.pk]).first()
    assert other.actual is None and other.status == "pending"
    c.post(reverse("workouts:log_set", args=[other.pk]), {"status": "skipped"})
    other.refresh_from_db()
    assert other.status == "skipped" and other.actual is None
    # 5/6 partial
    b = s.attempts.exclude(pk=a.pk).filter(unit="reps").first()
    x = b.sets.filter(status="pending").first()
    c.post(reverse("workouts:log_set", args=[x.pk]), {"actual": x.target - 1})
    x.refresh_from_db()
    assert x.status == "partial"


@pytest.mark.django_db
def test_other_account_cannot_touch_sets_or_sessions(planned_user, client_for):
    intruder = make_user("b@example.com")
    planner.start_plan(intruder, timezone.now().date())
    c = client_for(intruder)
    s = first_session(planned_user)
    st = first_set(s)
    r = c.post(reverse("workouts:log_set", args=[st.pk]), {"actual": 3, "client_id": "x1"}, HTTP_ACCEPT="application/json")
    assert r.status_code == 403
    assert c.post(reverse("workouts:log_set", args=[st.pk]), {"actual": 3}).status_code == 404
    for name, pk in [("workouts:recap", s.pk), ("workouts:attempt", st.attempt_id), ("workouts:swap", st.attempt_id)]:
        assert c.get(reverse(name, args=[pk])).status_code == 404
    assert c.post(reverse("workouts:stop", args=[s.pk]), {"reason": "pause"}).status_code == 404
    assert c.post(reverse("schedule:cant_train", args=[s.pk]), {"reason": "busy", "confirm": "1"}).status_code == 404
    st.refresh_from_db()
    assert st.status == "pending"
    export = json.loads(c.get(reverse("data:export") + "?format=json&include=sessions").content)
    assert {x["id"] for x in export["sessions"]}.isdisjoint(set(ScheduledSession.objects.filter(user=planned_user).values_list("pk", flat=True)))


def post_json(c, st, **data):
    return c.post(reverse("workouts:log_set", args=[st.pk]), data, HTTP_ACCEPT="application/json")


@pytest.mark.django_db
def test_client_id_ack_is_exactly_once(planned_user, client_for):
    c = client_for(planned_user)
    st = first_set(first_session(planned_user))
    for _ in range(2):
        assert post_json(c, st, actual=st.target, client_id="abc").json() == {"saved": True, "client_id": "abc"}
    assert SetResult.objects.filter(attempt=st.attempt).exclude(status="pending").count() == 1


@pytest.mark.django_db
def test_stale_offline_entry_never_moves_to_another_set(planned_user, client_for):
    """Online tab logged set 1 as 6; an offline entry for set 1 says 4. It must not become set 2 or an extra set."""
    c = client_for(planned_user)
    st = first_set(first_session(planned_user))
    before = SetResult.objects.filter(attempt=st.attempt).count()
    c.post(reverse("workouts:log_set", args=[st.pk]), {"actual": st.target})
    r = post_json(c, st, actual=4, client_id="offline-1")
    assert r.status_code == 409 and r.json()["conflict"] is True and r.json()["saved"] is False
    assert r.json()["recorded"]["actual"] == st.target
    assert SetResult.objects.filter(attempt=st.attempt).count() == before  # no extra set
    assert SetResult.objects.filter(attempt=st.attempt).exclude(status="pending").count() == 1
    assert not ClientReceipt.objects.filter(client_id="offline-1").exists()
    st.refresh_from_db()
    assert st.actual == st.target


@pytest.mark.django_db
def test_identical_repeat_with_new_id_is_acknowledged_not_duplicated(planned_user, client_for):
    c = client_for(planned_user)
    st = first_set(first_session(planned_user))
    assert post_json(c, st, actual=5, client_id="t1").json()["saved"] is True
    assert post_json(c, st, actual=5, client_id="t2").json() == {"saved": True, "client_id": "t2"}
    assert SetResult.objects.filter(attempt=st.attempt).exclude(status="pending").count() == 1


@pytest.mark.django_db
def test_client_id_reuse_with_different_set_or_value_is_refused(planned_user, client_for):
    c = client_for(planned_user)
    st = first_set(first_session(planned_user))
    other = SetResult.objects.filter(attempt=st.attempt).exclude(pk=st.pk).first()
    assert post_json(c, st, actual=3, client_id="same").json()["saved"] is True
    r = post_json(c, other, actual=3, client_id="same")
    assert r.status_code == 409
    r = post_json(c, st, actual=6, client_id="same")
    assert r.status_code == 409
    other.refresh_from_db(); st.refresh_from_db()
    assert other.status == "pending" and st.actual == 3


@pytest.mark.django_db
def test_replay_after_undo_does_not_relog(planned_user, client_for):
    """The user undid a set that was saved; a late duplicate of the same entry is acknowledged, not re-applied."""
    c = client_for(planned_user)
    st = first_set(first_session(planned_user))
    assert post_json(c, st, actual=4, client_id="u1").json()["saved"] is True
    c.post(reverse("workouts:undo_set", args=[st.attempt_id]))
    st.refresh_from_db()
    assert st.status == "pending"
    assert post_json(c, st, actual=4, client_id="u1").json() == {"saved": True, "client_id": "u1"}
    st.refresh_from_db()
    assert st.status == "pending" and st.actual is None


@pytest.mark.django_db
def test_partial_set_replay_keeps_partial(planned_user, client_for):
    c = client_for(planned_user)
    st = first_set(first_session(planned_user))
    for _ in range(3):
        post_json(c, st, actual=st.target - 1, client_id="p1")
    st.refresh_from_db()
    assert (st.status, st.actual) == ("partial", st.target - 1)


@pytest.mark.django_db(transaction=True)
def test_concurrent_same_client_id_logs_once(planned_user):
    import threading
    from django.db import connection
    st = first_set(first_session(planned_user))
    results, errors = [], []

    def go():
        try:
            results.append(workouts.log_set(planned_user, st.pk, actual=st.target, client_id="race"))
        except Exception as e:  # noqa: BLE001
            errors.append(e)
        finally:
            connection.close()
    threads = [threading.Thread(target=go) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors
    assert ClientReceipt.objects.filter(client_id="race").count() == 1
    assert SetResult.objects.filter(attempt_id=st.attempt_id).exclude(status="pending").count() == 1


@pytest.mark.django_db
def test_double_submit_without_client_id_is_noop(planned_user, client_for):
    c = client_for(planned_user)
    st = first_set(first_session(planned_user))
    for _ in range(2):
        c.post(reverse("workouts:log_set", args=[st.pk]), {"actual": st.target})
    assert SetResult.objects.filter(attempt=st.attempt).exclude(status="pending").count() == 1


@pytest.mark.django_db
def test_hold_time_measured_on_server_and_never_auto_completes(planned_user, client_for):
    c = client_for(planned_user)
    st = SetResult.objects.filter(attempt__session__user=planned_user, attempt__unit="seconds").first()
    due(st.attempt.session)
    c.post(reverse("workouts:start_hold", args=[st.pk]))
    st.refresh_from_db()
    assert st.started_at and st.status == "pending"
    SetResult.objects.filter(pk=st.pk).update(started_at=timezone.now() - dt.timedelta(seconds=14))
    c.post(reverse("workouts:log_set", args=[st.pk]))
    st.refresh_from_db()
    assert st.actual in (14, 15) and st.status == "partial"


@pytest.mark.django_db
def test_rest_phase_waits_for_user(planned_user, client_for):
    c = client_for(planned_user)
    st = first_set(first_session(planned_user))
    c.post(reverse("workouts:log_set", args=[st.pk]), {"actual": st.target})
    r = c.get(reverse("workouts:attempt", args=[st.attempt_id]))
    assert r.context["phase"] == "rest"
    c.post(reverse("workouts:next_set", args=[st.attempt_id]))
    assert c.get(reverse("workouts:attempt", args=[st.attempt_id])).context["phase"] == "set"


@pytest.mark.django_db
def test_postpone_keeps_rest_days_and_kinds(planned_user):
    p = planned_user.profile
    s = ScheduledSession.objects.filter(user=planned_user, kind="strength", date__gte=p.today()).order_by("date").first()
    chain = list(ScheduledSession.objects.filter(user=planned_user, kind="strength", date__gte=s.date).order_by("date"))
    before = [(x.pk, x.date) for x in chain]
    planner.postpone(s)
    for i, (pk, _d) in enumerate(before[:-1]):
        assert ScheduledSession.objects.get(pk=pk).date == before[i + 1][1]
    for x in ScheduledSession.objects.filter(user=planned_user):
        assert planner.slot_kind(p, x.date) == x.kind  # never on a rest day, never in another kind's slot
    assert ScheduledSession.objects.get(pk=s.pk).original_date == before[0][1]


@pytest.mark.django_db
def test_pain_pauses_plan_and_resume_never_makes_up(planned_user, client_for):
    c = client_for(planned_user)
    s = first_session(planned_user)
    c.post(reverse("workouts:start", args=[s.pk]))
    c.post(reverse("workouts:stop", args=[s.pk]), {"reason": "pain"})
    planned_user.profile.refresh_from_db()
    assert planned_user.profile.paused_at
    assert c.get(reverse("today")).context["day"]["state"] == "paused"
    c.post(reverse("schedule:resume"), {"reduced": "1"})
    planned_user.profile.refresh_from_db()
    assert planned_user.profile.paused_at is None
    today = planned_user.profile.today()
    assert not ScheduledSession.objects.filter(user=planned_user, date__lt=today, status="planned").exists()


@pytest.mark.django_db
def test_finish_partial_never_completes_unlogged(planned_user, client_for):
    c = client_for(planned_user)
    s = first_session(planned_user)
    st = first_set(s)
    c.post(reverse("workouts:log_set", args=[st.pk]), {"actual": st.target})
    c.post(reverse("workouts:finish", args=[s.pk]), {"difficulty": "easy"})
    s.refresh_from_db()
    assert s.status == "partial"
    assert SetResult.objects.filter(attempt__session=s, status="pending", actual__isnull=True).exists()


@pytest.mark.django_db
def test_swap_keeps_logged_sets_with_original(planned_user, client_for):
    c = client_for(planned_user)
    planned_user.profile.equipment = ["low_bar", "rings", "band", "high_bar"]
    planned_user.profile.save()
    a = next(x for x in first_session(planned_user).attempts.all() if x.exercise.slug == "low-bar-row")
    st = a.sets.first()
    c.post(reverse("workouts:log_set", args=[st.pk]), {"actual": st.target})
    from training.models import Exercise
    ring = Exercise.objects.get(slug="ring-row")
    r = c.post(reverse("workouts:swap", args=[a.pk]), {"alternative": ring.pk, "reason": "comfort"})
    assert r.status_code == 302
    a.refresh_from_db()
    assert a.exercise.slug == "low-bar-row" and a.sets.count() == 1
    new = a.session.attempts.get(exercise=ring)
    assert new.substituted_from.slug == "low-bar-row" and new.sets.filter(status="pending").count() == 1


@pytest.mark.django_db
def test_done_phase_renders_after_last_set(planned_user, client_for):
    c = client_for(planned_user)
    a = first_session(planned_user).attempts.filter(unit="reps").first()
    for st in a.sets.all():
        c.post(reverse("workouts:log_set", args=[st.pk]), {"actual": st.target})
    r = c.get(reverse("workouts:attempt", args=[a.pk]))
    assert r.status_code == 200 and r.context["phase"] == "done"


# ---- pause enforcement -----------------------------------------------------------------------------------------------

@pytest.mark.django_db
def test_pain_stop_with_exercises_left_goes_to_recap_and_stops_everything(planned_user, client_for):
    c = client_for(planned_user)
    s = first_session(planned_user)
    assert s.attempts.count() > 1
    c.post(reverse("workouts:start", args=[s.pk]))
    first = s.attempts.order_by("order").first()
    r = c.post(reverse("workouts:stop", args=[s.pk]), {"reason": "pain", "attempt": first.pk})
    assert r["Location"] == reverse("workouts:recap", args=[s.pk])
    assert not SetResult.objects.filter(attempt__session=s, status="pending").exists()
    assert not SetResult.objects.filter(attempt__session=s, status="completed").exists()  # nothing marked done
    recap = c.get(reverse("workouts:recap", args=[s.pk]))
    assert recap.context["next_attempt"] is None and recap.context["session"]["plan_paused"]
    c.post(reverse("workouts:finish", args=[s.pk]), {"discomfort": "stopped"})  # finishing is still allowed
    s.refresh_from_db()
    assert s.finished_at and s.status == "partial"


@pytest.mark.django_db
def test_paused_plan_refuses_every_training_write(planned_user, client_for):
    c = client_for(planned_user)
    s = first_session(planned_user)
    a = s.attempts.filter(unit="reps").first()
    st = a.sets.first()
    hold = SetResult.objects.filter(attempt__session=s, attempt__unit="seconds").first()
    planner.pause(planned_user, "unwell")
    assert c.get(reverse("workouts:start", args=[s.pk])).status_code == 405  # GET never mutates
    c.post(reverse("workouts:start", args=[s.pk]))
    s.refresh_from_db()
    assert s.started_at is None
    assert post_json(c, st, actual=5, client_id="p").status_code == 409
    assert c.post(reverse("workouts:log_set", args=[st.pk]), {"actual": 5}).status_code == 302
    if hold:
        c.post(reverse("workouts:start_hold", args=[hold.pk]))
        hold.refresh_from_db()
        assert hold.started_at is None
    alt = a.exercise.alternative_links.first()
    if alt:
        c.post(reverse("workouts:swap", args=[a.pk]), {"alternative": alt.alternative.pk})
    a.refresh_from_db()
    assert a.substituted_from is None
    assert c.get(reverse("workouts:attempt", args=[a.pk]))["Location"] == reverse("workouts:recap", args=[s.pk])
    assert not SetResult.objects.filter(attempt__session__user=planned_user).exclude(status="pending").exists()
    assert not ClientReceipt.objects.filter(user=planned_user).exists()
    # explicit resume first, then training works
    c.post(reverse("schedule:resume"))
    s2 = due(ScheduledSession.objects.filter(user=planned_user, kind="strength", status="planned",
                                             date__gte=planned_user.profile.today()).order_by("date").first())
    st2 = first_set(s2)
    assert post_json(c, st2, actual=5, client_id="after").json()["saved"] is True


@pytest.mark.django_db
def test_future_session_cannot_be_trained(planned_user, client_for):
    c = client_for(planned_user)
    today = planned_user.profile.today()
    fut = ScheduledSession.objects.filter(user=planned_user, date__gt=today, kind="strength").order_by("date").first()
    st = first_set(fut)
    c.post(reverse("workouts:start", args=[fut.pk]))
    assert post_json(c, st, actual=3, client_id="f").status_code == 409
    fut.refresh_from_db(); st.refresh_from_db()
    assert fut.started_at is None and st.status == "pending"


# ---- session status ---------------------------------------------------------------------------------------------------

def log_all(c, s, short_by=0):
    for st in SetResult.objects.filter(attempt__session=s).order_by("attempt__order", "number"):
        target = st.target - short_by if st.attempt.unit == "reps" else st.target
        c.post(reverse("workouts:log_set", args=[st.pk]), {"actual": max(0, target)})


@pytest.mark.django_db
def test_every_set_recorded_but_short_is_partial_not_full(planned_user, client_for):
    c = client_for(planned_user)
    s = first_session(planned_user)
    log_all(c, s, short_by=1)  # e.g. 5/6 everywhere
    assert c.get(reverse("workouts:recap", args=[s.pk])).context["session"]["is_complete"] is False
    c.post(reverse("workouts:finish", args=[s.pk]))
    s.refresh_from_db()
    assert s.status == "partial"
    assert c.get(reverse("progress")).context["stats"][0][1] == 1
    week = c.get(reverse("progress")).context["weeks"][-1]
    assert (week["completed"], week["partial"]) == (0, 1)


@pytest.mark.django_db
def test_full_session_is_completed_and_finish_is_idempotent(planned_user, client_for):
    c = client_for(planned_user)
    s = first_session(planned_user)
    log_all(c, s)
    c.post(reverse("workouts:finish", args=[s.pk]), {"difficulty": "easy", "note": "first"})
    c.post(reverse("workouts:finish", args=[s.pk]), {"difficulty": "hard", "note": "second"})
    s.refresh_from_db()
    assert (s.status, s.difficulty, s.note) == ("completed", "easy", "first")
    # a correction to 0 within 24 h makes it partial; it never stays "completed"
    st = first_set(s)
    workouts.edit_set(planned_user, st.pk, 0)
    s.refresh_from_db()
    assert s.status == "partial"


@pytest.mark.django_db
def test_skipped_or_unstarted_session_cannot_be_finished(planned_user, client_for):
    c = client_for(planned_user)
    s = first_session(planned_user)
    c.post(reverse("workouts:finish", args=[s.pk]))
    s.refresh_from_db()
    assert s.finished_at is None and s.status == "planned"
    planner.skip(s, "busy")
    c.post(reverse("workouts:finish", args=[s.pk]))
    s.refresh_from_db()
    assert s.status == "skipped" and s.finished_at is None


@pytest.mark.django_db
def test_a_set_skipped_by_mistake_can_be_done_or_marked_done(planned_user, client_for):
    c = client_for(planned_user)
    s = first_session(planned_user)
    a = s.attempts.filter(unit="reps").first()
    s1, s2 = list(a.sets.all())[:2]
    c.post(reverse("workouts:log_set", args=[s1.pk]), {"status": "skipped"})
    c.post(reverse("workouts:log_set", args=[s2.pk]), {"actual": s2.target})
    # go back: the earlier set is the current one again, and is logged like any other
    c.post(reverse("workouts:reopen_set", args=[s1.pk]))
    r = c.get(reverse("workouts:attempt", args=[a.pk]))
    assert r.context["phase"] == "set" and r.context["current_set"]["pk"] == s1.pk
    c.post(reverse("workouts:log_set", args=[s1.pk]), {"actual": s1.target - 1})
    # neither button touches a set that has a number, such as from a second tap
    c.post(reverse("workouts:reopen_set", args=[s1.pk]))
    c.post(reverse("workouts:mark_done", args=[s1.pk]))
    s1.refresh_from_db()
    assert (s1.status, s1.actual) == ("partial", s1.target - 1)
    # mark done: in one tap, a timed hold included
    hold = first_set(s, "seconds")
    c.post(reverse("workouts:log_set", args=[hold.pk]), {"status": "skipped"})
    c.post(reverse("workouts:mark_done", args=[hold.pk]))
    hold.refresh_from_db()
    assert (hold.status, hold.actual) == ("completed", hold.target)


@pytest.mark.django_db
def test_a_skipped_set_after_finishing_and_the_limits(planned_user, client_for):
    c = client_for(planned_user)
    s = first_session(planned_user)
    a = s.attempts.filter(unit="reps").first()
    x = a.sets.first()
    c.post(reverse("workouts:log_set", args=[x.pk]), {"status": "skipped"})
    log_all(c, s)
    c.post(reverse("workouts:finish", args=[s.pk]))
    s.refresh_from_db()
    assert s.status == "partial"
    with pytest.raises(workouts.Refused):
        workouts.reopen_set(planned_user, x.pk)  # a finished workout doesn't start again
    edit = reverse("workouts:edit_attempt", args=[a.pk])
    c.post(edit, {f"set_{x.pk}": x.target})  # not ticked: stays skipped
    x.refresh_from_db()
    assert x.status == "skipped"
    c.post(edit, {f"set_{x.pk}": x.target, f"did_{x.pk}": "1"})
    x.refresh_from_db(); s.refresh_from_db()
    assert x.status == "completed" and s.status == "completed"
    # another member can't touch it, and after a day it is history
    SetResult.objects.filter(pk=x.pk).update(status="skipped", actual=None)
    other = client_for(make_user("other@example.com", onboarded_at=timezone.now()))
    for name in ("reopen_set", "mark_done"):
        assert other.post(reverse(f"workouts:{name}", args=[x.pk])).status_code == 404
    ScheduledSession.objects.filter(pk=s.pk).update(finished_at=timezone.now() - dt.timedelta(hours=25))
    with pytest.raises(workouts.Refused):
        workouts.mark_done(planned_user, x.pk)
