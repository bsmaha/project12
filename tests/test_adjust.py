import datetime as dt

import pytest
from django.urls import reverse
from django.utils import timezone

from training import adjust, planner
from training.models import AdjustmentDecision, ScheduledSession, SetResult


def finish(session, difficulty="easy", discomfort="none", short=False, days_ago=0):
    """Record a finished session directly (the workout flow is tested elsewhere)."""
    today = session.user.profile.today()
    when = today - dt.timedelta(days=days_ago)
    ScheduledSession.objects.filter(user=session.user, date=when).exclude(pk=session.pk).update(
        date=dt.date(2099, 6, 1) + dt.timedelta(days=session.pk % 1000))
    session.date = when
    now = timezone.now()
    for st in SetResult.objects.filter(attempt__session=session):
        st.actual = st.target - 1 if short else st.target
        st.status = "partial" if short else "completed"
        st.logged_at = now
        st.save()
    session.started_at = session.finished_at = now
    session.status = "partial" if short else "completed"
    session.difficulty, session.discomfort = difficulty, discomfort
    session.save()
    return session


def two_rows(user, **kw):
    """Two finished strength sessions that both contain the low-bar row."""
    ss = [s for s in ScheduledSession.objects.filter(user=user, kind="strength").order_by("date")
          if s.attempts.filter(exercise__slug="low-bar-row").exists()][:2]
    return [finish(s, days_ago=d, **kw) for s, d in zip(ss, (4, 2))]


def row_targets(user):
    today = user.profile.today()
    return {a.target for s in planner.future_unstarted(user, today) for a in s.attempts.filter(exercise__slug="low-bar-row")}


@pytest.mark.django_db
def test_comfortable_twice_suggests_step_up_and_nothing_changes_until_accepted(planned_user, client_for):
    two_rows(planned_user)
    before = row_targets(planned_user)
    sug = [s for s in adjust.suggestions(planned_user) if s.get("slug") == "low-bar-row"]
    assert sug and sug[0]["kind"] == "progress" and sug[0]["change"] == {"target": 7}
    assert row_targets(planned_user) == before == {6}  # suggestion alone changes nothing
    c = client_for(planned_user)
    assert "suggestions" in c.get(reverse("plan")).context
    history = set(SetResult.objects.filter(attempt__session__finished_at__isnull=False).values_list("pk", "target"))
    c.post(reverse("plan_adjust"), {"key": sug[0]["key"], "decision": "accept"})
    assert row_targets(planned_user) == {7}
    assert set(SetResult.objects.filter(attempt__session__finished_at__isnull=False).values_list("pk", "target")) == history
    assert planner.latest_version(planned_user).source == "adjust"
    assert not [s for s in adjust.suggestions(planned_user) if s["key"] == sug[0]["key"]]  # never asked twice
    c.post(reverse("plan_adjust"), {"key": sug[0]["key"], "decision": "accept"})  # repeat: refused, no new version
    assert AdjustmentDecision.objects.filter(user=planned_user).count() == 1


@pytest.mark.django_db
def test_dismiss_keeps_plan(planned_user):
    two_rows(planned_user)
    key = next(s["key"] for s in adjust.suggestions(planned_user) if s.get("slug") == "low-bar-row")
    v = planner.latest_version(planned_user).number
    adjust.decide(planned_user, key, accept=False)
    assert planner.latest_version(planned_user).number == v and row_targets(planned_user) == {6}


@pytest.mark.django_db
@pytest.mark.parametrize("kw", [{"difficulty": "hard"}, {"discomfort": "mild"}, {"discomfort": "stopped"}])
def test_no_step_up_after_hard_or_discomfort(planned_user, kw):
    two_rows(planned_user, **kw)
    assert not [s for s in adjust.suggestions(planned_user) if s.get("slug") == "low-bar-row" and s["kind"] == "progress"]


@pytest.mark.django_db
def test_short_suggests_reduce_and_a_pause_keeps_only_what_eases_the_plan(planned_user):
    two_rows(planned_user, short=True)
    sug = [s for s in adjust.suggestions(planned_user) if s.get("slug") == "low-bar-row"]
    assert sug[0]["kind"] == "reduce" and sug[0]["change"] == {"target": 5}
    planner.pause(planned_user, "pain")
    left = adjust.suggestions(planned_user)
    assert sug[0]["key"] in [s["key"] for s in left] and {s["kind"] for s in left} == {"reduce"}
    adjust.decide(planned_user, sug[0]["key"], accept=True)
    planned_user.profile.refresh_from_db()
    assert planned_user.profile.paused_at


@pytest.mark.django_db
def test_stale_suggestion_after_plan_change_is_refused(planned_user):
    two_rows(planned_user)
    key = next(s["key"] for s in adjust.suggestions(planned_user) if s.get("slug") == "low-bar-row")
    adjust.decide(planned_user, key, accept=True)
    with pytest.raises(adjust.Stale):
        adjust.decide(planned_user, key, accept=False)


@pytest.mark.django_db
def test_absence_offers_reduced_restart_without_makeup(planned_user):
    s = ScheduledSession.objects.filter(user=planned_user, kind="strength").order_by("date").first()
    finish(s, days_ago=20)
    sug = [x for x in adjust.suggestions(planned_user) if x["kind"] == "restart"]
    assert sug
    adjust.decide(planned_user, sug[0]["key"], accept=True)
    today = planned_user.profile.today()
    assert not ScheduledSession.objects.filter(user=planned_user, date__lt=today, status="planned").exists()
    nxt = list(planner.future_unstarted(planned_user, today).filter(kind="strength").order_by("date")[:3])
    assert all(x.short for x in nxt)
    assert all(a.sets_planned == 1 for x in nxt for a in x.attempts.all())


@pytest.mark.django_db
def test_other_users_evidence_never_counts(planned_user):
    from conftest import make_user
    other = make_user("o@example.com")
    planner.start_plan(other, planned_user.profile.today() - dt.timedelta(days=7))
    two_rows(other)
    assert not [s for s in adjust.suggestions(planned_user) if s.get("slug") == "low-bar-row"]
