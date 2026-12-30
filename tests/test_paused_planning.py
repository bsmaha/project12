"""A paused plan prevents training, not planning: coming workouts can be changed and approved, nothing but the member's own
resume ends the pause, and what was changed is still there afterwards."""
import datetime as dt

import pytest
from django.urls import reverse
from django.utils import timezone

from coach import proposals
from coach.models import CoachProposal
from training import adjust, engine, indoor, planner, safety, views, workouts
from training.models import ScheduledSession, SetResult

pytestmark = pytest.mark.django_db
DAY = dt.timedelta(days=1)


@pytest.fixture
def paused(planned_user):
    planner.pause(planned_user, "pain")
    return planned_user


def ahead(user, kind="strength"):
    return list(planner.future_unstarted(user, user.profile.today() + DAY).filter(kind=kind).order_by("date"))


def draft(user, *ops, key="paused-draft-1", source="byok"):
    return proposals.create(user, source, key, {"plan_version": planner.latest_version(user).number, "rationale": "Easier while it hurts.", "operations": list(ops)})


def is_paused(user):
    return type(user.profile).objects.get(user=user).paused_at is not None


def doses(session):
    return [(a.exercise.slug, a.sets_planned, a.target, a.sets.count()) for a in session.attempts.select_related("exercise")]


def test_ai_changes_are_approved_without_resuming_and_survive_it(paused, client_for, settings):
    settings.PROJECT12_COACH_ENABLED = True
    easy, rest, swap, moved = ahead(paused)[:4]
    a = next(x for s in (swap, moved) for x in s.attempts.all() if x.exercise.slug == "incline-push-up")
    swap, moved = a.session, next(s for s in (swap, moved) if s.pk != a.session_id)
    was = moved.date
    p = draft(paused, {"op": "shorten", "session_id": easy.pk}, {"op": "recovery", "session_id": rest.pk},
              {"op": "swap", "session_id": swap.pk, "exercise": "incline-push-up", "alternative": "wall-push-up"})
    assert len(p.operations) == 3 and not p.refused
    c = client_for(paused)
    assert c.get(reverse("coach:proposal", args=[p.pk])).context["proposal"]["paused"]
    c.post(reverse("coach:decide", args=[p.pk]), {"decision": "approve"})
    p.refresh_from_db()
    assert p.status == "applied" and is_paused(paused)
    proposals.apply(paused, draft(paused, {"op": "postpone", "session_id": moved.pk}, key="paused-draft-2").pk)
    assert is_paused(paused)

    c.post(reverse("schedule:resume"))
    assert not is_paused(paused)
    for s in (easy, rest, swap, moved):
        s.refresh_from_db()
    assert easy.short and all(d[1] == d[3] == 1 for d in doses(easy))
    assert rest.kind == "mobility" and all(safety.is_mobility(d[0]) for d in doses(rest)) and doses(rest)
    assert "wall-push-up" in [d[0] for d in doses(swap)] and moved.date > was


def test_nothing_can_be_trained_until_the_member_resumes(paused):
    today = paused.profile.today()
    s = ahead(paused)[0]
    ScheduledSession.objects.filter(user=paused, date=today).delete()
    ScheduledSession.objects.filter(pk=s.pk).update(date=today)
    proposals.apply(paused, draft(paused, {"op": "shorten", "session_id": s.pk}).pk)
    with pytest.raises(workouts.Refused, match="paused"):
        workouts.start(paused, s.pk)
    with pytest.raises(workouts.Refused, match="paused"):
        workouts.log_set(paused, SetResult.objects.filter(attempt__session=s).first().pk, actual=3)
    planner.resume(paused)
    workouts.start(paused, s.pk)
    s.refresh_from_db()
    assert s.started_at and s.short


def test_a_draft_from_before_the_pause_can_still_be_approved(planned_user):
    s = ahead(planned_user)[0]
    p = draft(planned_user, {"op": "shorten", "session_id": s.pk})
    planner.pause(planned_user, "unwell")
    proposals.apply(planned_user, p.pk)
    s.refresh_from_db()
    assert s.short and is_paused(planned_user)


def test_no_step_up_while_paused_not_for_an_ai_and_not_by_hand(planned_user, client_for):
    from tests.test_adjust import two_rows
    two_rows(planned_user)
    up = next(s for s in adjust.suggestions(planned_user) if s["kind"] == "progress")
    planner.pause(planned_user, "pain")
    assert all(adjust.ai_may_accept(s) for s in adjust.suggestions(planned_user))
    with pytest.raises(adjust.Stale):
        adjust.decide(planned_user, up["key"], accept=True)
    version = planner.latest_version(planned_user).number
    client_for(planned_user).post(reverse("plan_adjust"), {"key": up["key"], "decision": "accept"})
    with pytest.raises(proposals.Invalid):
        draft(planned_user, {"op": "accept_suggestion", "suggestion_key": up["key"]})
    with pytest.raises(proposals.Invalid):
        draft(planned_user, {"op": "resume"})
    assert planner.latest_version(planned_user).number == version and is_paused(planned_user)
    assert engine.stage_status(planned_user)["decision"] == "paused"


def test_recovery_only_replaces_a_strength_day_that_has_not_started(planned_user):
    mobility, s = ahead(planned_user, "mobility")[0], ahead(planned_user)[0]
    with pytest.raises(proposals.Invalid, match="already a recovery day"):
        draft(planned_user, {"op": "recovery", "session_id": mobility.pk})
    p = draft(planned_user, {"op": "recovery", "session_id": s.pk})
    ScheduledSession.objects.filter(pk=s.pk).update(started_at=timezone.now(), status="in_progress")
    with pytest.raises(proposals.Stale):
        proposals.apply(planned_user, p.pk)
    s.refresh_from_db()
    assert s.kind == "strength" and CoachProposal.objects.get(pk=p.pk).status == "stale"


def test_a_long_pause_keeps_a_plan_ahead_and_makes_nothing_up(paused, client_for):
    today = paused.profile.today()
    ScheduledSession.objects.filter(user=paused).delete()  # as after a pause longer than the calendar reached
    planner.ensure_horizon(paused)
    found = ScheduledSession.objects.filter(user=paused)
    assert found.filter(date__gte=today + 14 * DAY).exists() and not found.filter(date__lt=today).exists()
    assert is_paused(paused)
    assert client_for(paused).get(reverse("plan")).status_code == 200


def test_days_in_the_pause_are_not_missed(paused, client_for):
    type(paused.profile).objects.filter(user=paused).update(paused_at=timezone.now() - 20 * DAY)
    paused.profile.refresh_from_db()
    s = ahead(paused)[0]
    ScheduledSession.objects.filter(user=paused, date=paused.profile.today() - DAY).delete()
    ScheduledSession.objects.filter(pk=s.pk).update(date=paused.profile.today() - DAY)
    days = [d for w in client_for(paused).get(reverse("plan")).context["weeks"] for d in w["days"]]
    assert next(d for d in days if d["date"] == paused.profile.today() - DAY)["status_label"] == "Paused"
    assert not [x for x in adjust.suggestions(paused) if x["kind"] in ("frequency", "restart")]


def test_the_calendar_and_the_history_say_the_same_after_resuming(paused, client_for):
    today = paused.profile.today()
    before, during, trained = ahead(paused)[:3]
    ScheduledSession.objects.filter(user=paused, date__lt=today).delete()
    ScheduledSession.objects.filter(pk=before.pk).update(date=today - 5 * DAY)
    ScheduledSession.objects.filter(pk=during.pk).update(date=today - 2 * DAY)
    ScheduledSession.objects.filter(pk=trained.pk).update(date=today - 4 * DAY, status="completed", started_at=timezone.now() - 4 * DAY)
    type(paused.profile).objects.filter(user=paused).update(paused_at=timezone.now() - 3 * DAY)
    paused.profile.refresh_from_db()
    for resumed in (False, True):
        if resumed:
            planner.resume(paused)
        k = client_for(paused)
        calendar = {d["session"].pk: d["status_label"] for d in views.calendar_days(paused, today - 6 * DAY, today) if d.get("session")}
        listed = {s["pk"]: s["status_label"] for g in k.get(reverse("history")).context["groups"] for s in g["sessions"]}
        for shown in (calendar, listed):
            assert [shown[s.pk] for s in (before, during, trained)] == ["Missed", "Paused", "Done"]


@pytest.mark.parametrize("missed", [3, 4])
def test_days_in_a_pause_never_count_towards_training_fewer_days(paused, missed):
    """Four missed of seven asks for two days a week. The four days in the pause, and a stop for pain, never tip it either way."""
    today = paused.profile.today()
    ScheduledSession.objects.filter(user=paused).delete()

    def day(ago, **kw):
        return ScheduledSession.objects.create(user=paused, date=today - ago * DAY, kind="strength", title="Strength", week=1, day_number=1, seq=ago,
                                               plan_version=planner.latest_version(paused), **kw)
    for ago in range(20, 20 - missed, -1):
        day(ago)
    for ago in range(14, 12, -1):
        day(ago, status="completed", started_at=timezone.now() - ago * DAY)
    day(12, status="skipped", status_reason="pain")
    for ago in range(9, 5, -1):
        day(ago)
    type(paused.profile).objects.filter(user=paused).update(paused_at=timezone.now() - 10 * DAY)
    paused.profile.refresh_from_db()

    def asked():
        s = adjust._frequency_suggestion(paused, paused.profile, today, planner.latest_version(paused))
        return s and s["text"].split(" strength")[0]
    now = asked()
    assert now == ("4 of your last 7" if missed == 4 else None)
    planner.resume(paused)
    assert asked() == now


def test_settings_changed_in_a_pause_keep_the_plan_ahead(paused):
    planner.revise_from_settings(paused)
    assert ahead(paused) and is_paused(paused)


def test_an_indoor_alternative_can_be_planned_while_paused(paused):
    s = ahead(paused)[0]
    seen = indoor.build(s, paused.profile, "bodyweight")["digest"]
    indoor.switch(paused, s.pk, "bodyweight", seen)
    planner.resume(paused, reduced=True)
    s.refresh_from_db()
    assert s.place == "bodyweight" and s.short


def test_a_gentle_restart_does_not_halve_a_short_session_twice(paused):
    s = ahead(paused)[0]
    planner.shorten(s)
    minutes = s.minutes
    planner.resume(paused, reduced=True)
    s.refresh_from_db()
    assert s.minutes == minutes


def test_days_in_a_pause_are_never_missed_in_what_an_ai_or_a_chart_gets(paused):
    from coach import context
    from health import charts
    today = paused.profile.today()
    a, b = ahead(paused)[:2]
    ScheduledSession.objects.filter(user=paused, date__lt=today).delete()
    ScheduledSession.objects.filter(pk=a.pk).update(date=today - 5 * DAY)  # before the pause: missed
    ScheduledSession.objects.filter(pk=b.pk).update(date=today - 2 * DAY)
    type(paused.profile).objects.filter(user=paused).update(paused_at=timezone.now() - 3 * DAY)
    for resumed in (False, True):
        paused.refresh_from_db()
        if resumed:
            planner.resume(paused)
        ctx, used = context.build(paused)
        found = {h["session_id"]: h["status"] for h in ctx["history"]}
        assert found == {a.pk: "skipped" if resumed else "missed", b.pk: "plan_paused"}
        assert sum(w["sessions_skipped"] for w in ctx["weekly_totals"]) == sum(w["sessions_in_pause"] for w in ctx["weekly_totals"]) == 1
        assert sum(w["sessions_done"] for w in ctx["weekly_totals"]) == 0
        assert [t and t["status"] for t in charts.training_by_day(paused, today - 5 * DAY, 5)] == [found[a.pk], None, None, "paused", None]


def order(user):
    return list(ScheduledSession.objects.filter(user=user, kind="strength").order_by("date").values_list("seq", flat=True))


def test_the_workouts_keep_their_order_when_the_last_day_became_recovery(paused):
    *_, before, last = ahead(paused)
    was, title = last.seq, last.title
    planner.recover(last)
    planner.extend(paused, until=last.date + 14 * DAY)
    after = [s for s in ahead(paused) if s.date > last.date]
    assert after[0].seq == was and after[0].title == title, "the workout that gave way comes next"
    assert before.seq == was - 1 and order(paused) == sorted(set(order(paused))), "none twice in a row"


def test_recovery_in_the_middle_a_moved_day_and_a_gentle_restart_together(paused):
    first, second, third, fourth = ahead(paused)[:4]
    planner.recover(second)
    planner.postpone(first)
    kept = {s.pk: s.date for s in ahead(paused)}
    planner.resume(paused, reduced=True)
    now = ahead(paused)
    assert {s.pk: s.date for s in now if s.pk in kept} == kept
    assert order(paused) == sorted(set(order(paused)))
    second.refresh_from_db()
    assert second.kind == "mobility" and not second.short  # the restart eases the next three strength days, not this one
    due = list(planner.future_unstarted(paused, paused.profile.today()).filter(kind="strength").order_by("date"))
    assert [s.short for s in due[:4]] == [True, True, True, False]
    dates = [s.date for s in ScheduledSession.objects.filter(user=paused)]
    assert len(dates) == len(set(dates))
    planner.extend(paused, until=now[-1].date + 14 * DAY)
    assert order(paused) == sorted(set(order(paused)))
