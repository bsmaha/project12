import datetime as dt
import json

import pytest
from django.urls import reverse
from django.utils import timezone

from conftest import make_user
from training import planner, workouts
from training.models import ClientReceipt, ScheduledSession, SetResult


def first_session(user, kind="strength"):
    return ScheduledSession.objects.filter(user=user, kind=kind).order_by("date").first()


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


@pytest.mark.django_db
def test_client_id_ack_is_exactly_once(planned_user, client_for):
    c = client_for(planned_user)
    st = first_set(first_session(planned_user))
    url = reverse("workouts:log_set", args=[st.pk])
    for _ in range(2):
        r = c.post(url, {"actual": st.target, "client_id": "abc"}, HTTP_ACCEPT="application/json")
        assert r.json() == {"saved": True, "client_id": "abc"}
    assert SetResult.objects.filter(attempt=st.attempt).exclude(status="pending").count() == 1
    # a second queued tap on the same (now logged) form logs the next set instead of being dropped
    r = c.post(url, {"actual": 4, "client_id": "def"}, HTTP_ACCEPT="application/json")
    assert r.json()["saved"] is True
    assert SetResult.objects.filter(attempt=st.attempt).exclude(status="pending").count() == 2
    assert ClientReceipt.objects.filter(user=planned_user).count() == 2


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
    c.get(reverse("workouts:start", args=[s.pk]))
    c.post(reverse("workouts:stop", args=[s.pk]), {"reason": "pain"})
    planned_user.profile.refresh_from_db()
    assert planned_user.profile.paused_at
    assert planner.extend(planned_user) == 0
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
