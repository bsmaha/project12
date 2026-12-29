"""Indoor and bodyweight-only alternatives for one session (#44). Synthetic data only."""
import csv
import datetime as dt
import io
import threading

import pytest
from django.db import connection
from django.urls import reverse
from django.utils import timezone

from accounts.models import WEEKDAY_CODES
from coach import context, proposals
from conftest import due, make_user
from training import adjust, engine, exchange, indoor, planner, safety, workouts
from training import catalog as c
from training.models import Exercise, ExerciseAlternative, PlanVersion, ScheduledSession, SetResult
from wellness import services as wellness

pytestmark = pytest.mark.django_db
OUTDOOR = ["low_bar", "band", "high_bar", "step"]


@pytest.fixture(autouse=True)
def stages(settings):
    settings.P12_ACTIVE_STAGES = "1,2,3,4,5"
    settings.P12_FULL_BODY = False


def member(pullups=0, email="a@example.com", indoors=None, **kw):
    c.load_catalog(Exercise, ExerciseAlternative)
    today = timezone.now().weekday()  # a strength day whatever the date: a rebuilt plan switches only strength days again
    days = ",".join(WEEKDAY_CODES[d] for d in sorted((today + n) % 7 for n in (0, 2, 4)))
    u = make_user(email, **{"equipment": OUTDOOR, "current_pullups": pullups, "session_minutes": 20, "indoor_equipment": indoors,
                            "strength_days": days, **kw})
    planner.start_plan(u, u.profile.today())
    return u


def first(user, slug=None):
    qs = ScheduledSession.objects.filter(user=user, kind="strength", status="planned", date__gte=user.profile.today()).order_by("date")
    return due((qs.filter(attempts__exercise__slug=slug) if slug else qs).first())


def items(s):
    return [(a.exercise.slug, a.sets_planned, a.target, a.rest_seconds, a.load, a.substituted_from_id, a.sets.count())
            for a in s.attempts.select_related("exercise")]


def slugs(s):
    return [x[0] for x in items(s)]


def use(user, s, place):
    s.refresh_from_db()
    s = indoor.switch(user, s.pk, place, indoor.build(s, user.profile, place)["digest"])
    s.refresh_from_db()
    return s


def do(s, difficulty="easy", days_ago=0, **kw):
    now = timezone.now()
    for r in SetResult.objects.filter(attempt__session=s):
        r.actual, r.status, r.logged_at = r.target, "completed", now
        r.save()
    ScheduledSession.objects.filter(pk=s.pk).update(started_at=now, finished_at=now, status="completed", difficulty=difficulty, **{
        "date": s.user.profile.today() - dt.timedelta(days=days_ago), **kw})
    s.refresh_from_db()
    return s


# ---- what is prescribed --------------------------------------------------------------------------------------------------

PLACES = [("bodyweight", None), ("indoor", []), ("indoor", ["rings"]), ("indoor", ["band"]), ("indoor", ["high_bar", "dumbbell"]),
          ("indoor", ["low_bar", "rings", "band", "dumbbell"])]


def seconds(rows):
    return engine.day_seconds([{"exercise": x[0], "sets": x[1], "target": x[2], "rest_seconds": x[3]} for x in rows])


@pytest.mark.parametrize("pullups", [0, 1, 4, 8])
@pytest.mark.parametrize("gentle", [False, True])
def test_every_alternative_keeps_the_rules_the_time_and_the_plan(pullups, gentle):
    u = member(pullups, gentle_start=gentle)
    versions, switched = PlanVersion.objects.count(), 0
    week = list(ScheduledSession.objects.filter(user=u, kind="strength").order_by("-date")[:3])
    for place, indoors in PLACES:
        indoor.save_equipment(u, indoors or [], False)
        has = set(indoors or [])
        for s in week:
            before, minutes, stage = items(s), s.minutes, safety.member_stage(s.plan_version)
            try:
                new = indoor.build(s, u.profile, place)
            except workouts.Refused:  # only when every planned exercise needs something that isn't there
                assert not any(Exercise.objects.get(slug=x[0]).usable_with(has) for x in before)
                continue
            switched += 1
            s = use(u, s, place)
            after = items(s)
            assert after and len({x[0] for x in after}) == len(after) and all(x[1] == x[6] for x in after)
            assert s.minutes <= minutes and seconds(after) <= seconds(before) and sum(x[1] for x in after) <= sum(x[1] for x in before)
            for a in s.attempts.select_related("exercise"):
                assert a.exercise.usable_with(has) and safety.stage_allowed(a.exercise.stage, stage)
                assert not (gentle and a.exercise.overhead) and a.exercise.slug not in c.FULL_BODY
                assert not safety.dose_error(a.exercise.slug, a.sets_planned, a.target, stage)
            assert {engine.EXERCISES[x]["name"] for x in s.planned["missing"]} <= {r["name"] for r in new["rows"] if r["status"] == "missing"}
            s = use_planned(u, s)
            assert items(s) == before and s.minutes == minutes
    assert switched >= 12 and PlanVersion.objects.count() == versions


def use_planned(user, s):
    indoor.switch(user, s.pk, "")
    s.refresh_from_db()
    assert (s.place, s.planned) == ("", {})
    return s


def test_no_pull_up_equivalent_is_said_and_nothing_fills_the_gap():
    u = member(4)
    s = first(u, "pull-up")
    planned = slugs(s)
    new = indoor.build(s, u.profile, "bodyweight")
    status = {r["name"]: r["status"] for r in new["rows"]}
    assert status["Strict pull-up"] == status["Low-bar row"] == "missing" and new["no_pulling"] and new["shorter"]
    assert len(new["rows"]) == len(planned) and {i["exercise"] for i in new["items"]} == set(planned) - set(new["missing"])


@pytest.mark.parametrize("pullups", [0, 1, 4, 8])
@pytest.mark.parametrize("place,indoors", [("bodyweight", None), ("indoor", ["rings", "dumbbell"])])
def test_indoor_days_in_a_row_never_add_load(pullups, place, indoors):
    """Rain all month: every session switched. Each day holds only its own exercises or what replaced them, set for set."""
    u = member(pullups, indoors=indoors)
    switched = list(ScheduledSession.objects.filter(user=u, kind="strength").order_by("date"))
    planned = {s.pk: {x[0]: x[1:3] for x in items(s)} for s in switched}
    assert len(switched) >= 8
    done = 0
    for s in switched:
        try:
            s = use(u, s, place)
        except workouts.Refused:  # a pulling day with nothing left: not switched, and nothing put in its place
            assert {x[0]: x[1:3] for x in items(s)} == planned[s.pk] and {e.exercise.pattern for e in s.attempts.all()} <= {"Pull", "Shoulder care"}
            continue
        done += 1
        for a in s.attempts.select_related("exercise", "substituted_from"):
            source = a.substituted_from or a.exercise
            assert planned[s.pk][source.slug] == (a.sets_planned, a.target)
        assert s.attempts.count() + len(s.planned["missing"]) <= len(planned[s.pk])
    assert done >= 4


@pytest.mark.parametrize("shorten_first", [True, False])
def test_a_shortened_session_gains_nothing_when_switched(shorten_first):
    u = member(4)
    s = first(u, "pull-up")
    planned = set(slugs(s))
    if shorten_first:
        planner.shorten(s)
        s = use(u, s, "bodyweight")
    else:
        s = use(u, s, "bodyweight")
        planner.shorten(s)
        s = use(u, s, "bodyweight")
    assert s.short and set(slugs(s)) < planned and all(x[1] == 1 for x in items(s))


def test_a_gentle_restart_gains_nothing_when_switched():
    u = member(4)
    planner.restart(u, reduced=True)
    for s in ScheduledSession.objects.filter(user=u, kind="strength", short=True):
        planned = set(slugs(s))
        s = use(u, s, "bodyweight")
        assert set(slugs(s)) <= planned and all(x[1] == 1 for x in items(s))


def test_nothing_usable_offers_postpone_or_skip(client_for):
    u = member(4)
    s = first(u, "pull-up")
    s.attempts.exclude(exercise__pattern="Pull").delete()
    page = client_for(u).get(reverse("schedule:indoor", args=[s.pk]) + "?place=bodyweight").content.decode()
    assert "Nothing in this session" in page and "Use for this session" not in page
    assert reverse("schedule:cant_train", args=[s.pk]) in page
    with pytest.raises(workouts.Refused, match="postpone or skip"):
        indoor.switch(u, s.pk, "bodyweight", "")


def test_replaced_exercise_records_what_it_stands_for():
    u = member(0, indoors=["rings", "dumbbell"])
    s = use(u, first(u, "low-bar-row"), "indoor")
    a = s.attempts.get(exercise__slug="ring-row")
    assert a.substituted_from.slug == "low-bar-row" and a.substitution_reason == "indoor"
    assert indoor.summary(s) == {"label": "Indoor", "missing": []}


def test_draft_exercises_stay_behind_the_release_switch(settings):
    gear = {"unit": "kg", "pairs": [5, 8], "bench": True}
    u = member(0, indoors=["band"], training_focus="full_body", strength_gear=gear, indoor_weights=True)
    for s in ScheduledSession.objects.filter(user=u, kind="strength"):
        for place in ("indoor", "bodyweight"):
            assert not {i["exercise"] for i in indoor.build(s, u.profile, place)["items"]} & c.FULL_BODY
    settings.P12_FULL_BODY = True
    wellness.set_enabled(u, ["strength"])
    planner.revise_from_settings(u)
    s = first(u, "dumbbell-bench-press")
    assert "dumbbell-bench-press" in {i["exercise"] for i in indoor.build(s, u.profile, "indoor")["items"]}
    u.profile.indoor_weights = False
    assert not {i["exercise"] for i in indoor.build(s, u.profile, "indoor")["items"]} & set(c.LOADED)
    u.profile.indoor_weights = True
    s = use(u, s, "indoor")
    settings.P12_FULL_BODY = False  # withdrawn: the switched day stays switched, without them
    planner.withdraw_full_body(u)
    s = ScheduledSession.objects.get(user=u, date=s.date)
    assert s.place == "indoor" and not set(slugs(s)) & c.FULL_BODY
    assert not {i["exercise"] for i in s.planned["items"]} & c.FULL_BODY


# ---- one session only ------------------------------------------------------------------------------------------------------

def test_only_this_session_changes_and_repeating_it_is_harmless():
    u = member(4)
    s = first(u, "pull-up")
    others = {x.pk: items(x) for x in ScheduledSession.objects.filter(user=u).exclude(pk=s.pk)}
    s = use(u, s, "bodyweight")
    pks = list(s.attempts.values_list("pk", flat=True))
    s = use(u, s, "bodyweight")
    assert list(s.attempts.values_list("pk", flat=True)) == pks
    assert {x.pk: items(x) for x in ScheduledSession.objects.filter(user=u).exclude(pk=s.pk)} == others
    assert planner.latest_version(u).number == 1


def test_a_changed_preview_is_refused():
    u = member(0, indoors=["rings"])
    s = first(u, "low-bar-row")
    seen = indoor.build(s, u.profile, "indoor")["digest"]
    before = items(s)
    indoor.save_equipment(u, [], False)
    with pytest.raises(workouts.Refused, match="changed since this preview"):
        indoor.switch(u, s.pk, "indoor", seen)
    s.refresh_from_db()
    assert not s.place and items(s) == before


def test_not_started_paused_mobility_past_or_someone_elses(client_for):
    u, other = member(0), member(0, "b@example.com")
    s = first(u)
    url = reverse("schedule:indoor", args=[s.pk])
    assert client_for(other).get(url).status_code == client_for(other).post(url, {"place": ""}).status_code == 404
    with pytest.raises(workouts.Refused):
        indoor.switch(other, s.pk, "bodyweight", "")
    seen = indoor.build(s, u.profile, "bodyweight")["digest"]
    mobility = ScheduledSession.objects.filter(user=u, kind="mobility", date__gt=u.profile.today()).first()
    with pytest.raises(workouts.Refused, match="Mobility"):
        indoor.switch(u, mobility.pk, "bodyweight", "")
    planner.pause(u, "pain")
    with pytest.raises(workouts.Refused, match="paused"):
        indoor.switch(u, s.pk, "bodyweight", seen)
    assert client_for(u).get(url).status_code == 302
    type(u.profile).objects.filter(user=u).update(paused_at=None, pause_reason="")
    workouts.start(u, s.pk)
    with pytest.raises(workouts.Refused, match="started"):
        indoor.switch(u, s.pk, "bodyweight", seen)


def test_plan_changes_keep_the_switch_on_that_day_only():
    u = member(4, indoors=["rings"])
    s = use(u, first(u, "pull-up"), "bodyweight")
    planner.revise_from_settings(u)
    again = ScheduledSession.objects.get(user=u, date=s.date)
    assert again.pk != s.pk and again.place == "bodyweight" and "pull-up" not in slugs(again)
    assert ScheduledSession.objects.filter(user=u).exclude(place="").count() == 1
    planner.restart(u, reduced=True)
    again = ScheduledSession.objects.get(user=u, date=s.date)
    assert again.place == "bodyweight" and again.short and all(x[1] == 1 for x in items(again))
    assert all(x[1] == 1 for x in items(use_planned(u, again)))


def test_shorten_postpone_and_skip_a_switched_session():
    u = member(4)
    s = first(u, "pull-up")
    full = s.minutes
    s = use(u, s, "bodyweight")
    date = s.date
    planner.shorten(s)
    s = use(u, s, "bodyweight")
    assert s.short and all(x[1] == 1 for x in items(s))
    planner.postpone(s)
    s.refresh_from_db()
    assert s.date > date and s.place == "bodyweight"
    s = use_planned(u, s)
    assert s.short and s.minutes == max(5, full // 2) and all(x[1] == 1 for x in items(s)) and "pull-up" in slugs(s)
    s = use(u, s, "bodyweight")
    planner.skip(s, "other")
    with pytest.raises(workouts.Refused):
        indoor.switch(u, s.pk, "")


def test_editing_the_indoor_list_updates_switched_sessions_not_the_plan():
    u = member(0, indoors=["rings"])
    s = use(u, first(u, "low-bar-row"), "indoor")
    assert "ring-row" in slugs(s)
    before = {x.pk: items(x) for x in ScheduledSession.objects.filter(user=u).exclude(pk=s.pk)}
    assert indoor.save_equipment(u, ["band"], False) == 0
    s.refresh_from_db()
    assert "ring-row" not in slugs(s) and s.planned["missing"] == ["low-bar-row"]
    assert {x.pk: items(x) for x in ScheduledSession.objects.filter(user=u).exclude(pk=s.pk)} == before
    assert planner.latest_version(u).number == 1 and u.profile.equipment == OUTDOOR


def test_swaps_inside_an_indoor_workout_use_the_indoor_list(client_for):
    u = member(0, indoors=["low_bar"], equipment=["low_bar", "rings", "band"])
    s = use(u, first(u, "low-bar-row"), "indoor")
    a = s.attempts.get(exercise__slug="low-bar-row")
    rings = Exercise.objects.get(slug="ring-row")
    assert client_for(u).get(reverse("workouts:swap", args=[a.pk])).context["alternatives"] == []
    workouts.start(u, s.pk)
    with pytest.raises(workouts.Refused):
        workouts.swap(u, a.pk, rings)
    up = next(x for x in context.build(u)[0]["upcoming"] if x["session_id"] == s.pk)
    assert up["place"] == "indoor" and next(e for e in up["exercises"] if e["exercise"] == "low-bar-row")["alternatives"] == []


def test_an_ai_swap_uses_the_indoor_list():
    u = member(0, indoors=["low_bar"], equipment=["low_bar", "rings", "band"])
    s = first(u, "low-bar-row")
    op = {"plan_version": 1, "rationale": "x", "operations": [
        {"op": "swap", "session_id": s.pk, "exercise": "low-bar-row", "alternative": "ring-row"}]}
    assert proposals.validate(u, op)[0]
    use(u, s, "indoor")
    with pytest.raises(proposals.Invalid, match="equipment"):
        proposals.validate(u, op)


# ---- evidence ------------------------------------------------------------------------------------------------------------------

def checks(u):
    return {x["code"]: x for x in engine.stage_status(u)["checks"]}


def test_indoor_sessions_are_training_done_but_not_stage_evidence():
    u = member(0, indoors=OUTDOOR)  # the same equipment indoors: nothing changes but where it is done
    sessions = list(ScheduledSession.objects.filter(user=u, kind="strength").order_by("date"))
    assert len(sessions) >= 8
    sessions = [use(u, s, "indoor") for s in sessions[:8]]
    for i, s in enumerate(sessions):
        do(s, days_ago=2 * i + 1)
    row = next(i for i in engine.items_of(planner.latest_version(u).template) if i["exercise"] == "low-bar-row")
    args = (u, "low-bar-row", row["sets"], row["target"], 1, u.profile.today())
    assert engine.comparable(*args) == []
    status = checks(u)
    assert status["sessions"]["status"] == "not_yet" and "0 of 8" in status["sessions"]["label"]
    assert "8 indoor or bodyweight not counted" in status["sessions"]["label"]
    assert engine.stage_status(u)["decision"] != "time_away"
    kinds = {x.get("slug") for x in adjust.suggestions(u) if x["kind"] == "progress"}
    assert "low-bar-row" not in kinds and "squat" in kinds  # the same squat at the same dose still counts for squats
    ScheduledSession.objects.filter(user=u).update(place="", planned={})
    assert len(engine.comparable(*args)) >= 2 and checks(u)["sessions"]["status"] == "met"


def test_pain_indoors_still_holds_progress():
    u = member(0, indoors=OUTDOOR)
    days = [s for s in ScheduledSession.objects.filter(user=u, kind="strength").order_by("date") if "low-bar-row" in slugs(s)][:3]
    hurt = use(u, days[0], "indoor")
    do(hurt, days_ago=1, discomfort="stopped")
    do(days[1], days_ago=3)
    do(days[2], days_ago=5)
    assert checks(u)["no_pain"]["status"] == "blocked"
    assert "low-bar-row" not in {x.get("slug") for x in adjust.suggestions(u) if x["kind"] == "progress"}


def test_an_indoor_session_ends_time_away():
    u = member(0)
    PlanVersion.objects.filter(user=u).update(effective_date=u.profile.today() - dt.timedelta(days=20))
    assert engine.stage_status(u)["decision"] == "time_away"
    do(use(u, first(u), "bodyweight"))
    assert engine.stage_status(u)["decision"] != "time_away"


def test_progress_and_history_pages(client_for):
    u = member(4, indoors=OUTDOOR)
    do(use(u, first(u, "pull-up"), "indoor"), days_ago=1)
    cl = client_for(u)
    ctx = cl.get(reverse("progress")).context
    assert ctx["stats"][0][1] == 1 and "Strict pull-up" not in {b["name"] for b in ctx["best_sets"]}
    assert "Indoor · " in cl.get(reverse("history")).content.decode()


# ---- data out, and an imported plan ------------------------------------------------------------------------------------------

def test_export_api_csv_and_ai_context_say_where(client_for):
    u = member(4, indoors=["rings"])
    plain = exchange.build_export(u, {"profile", "sessions"})
    assert all("place" not in s for s in plain["sessions"]) and "place" not in exchange.build_csv(u, False).splitlines()[0]
    s = do(use(u, first(u, "pull-up"), "bodyweight"), days_ago=1)
    out = exchange.build_export(u, {"profile", "sessions"})
    assert out["indoor_equipment"] == {"items": [{"id": "rings", "label": "Rings or suspension straps"}], "listed_weights": False}
    row = next(x for x in out["sessions"] if x["id"] == s.pk)
    assert row["place"] == "bodyweight" and "pull-up" in row["planned"]["missing"]
    assert {r["place"] for r in csv.DictReader(io.StringIO(exchange.build_csv(u, False)))} == {"bodyweight"}
    assert client_for(u).get(f"/api/v1/sessions/{s.pk}").json()["place"] == "bodyweight"
    ctx = context.build(u)[0]
    assert next(h for h in ctx["history"] if h["session_id"] == s.pk)["place"] == "bodyweight"
    assert any("never evidence of pull-up ability" in r for r in ctx["rules"])


def test_a_plan_import_keeps_the_list_and_the_switched_day():
    u = member(0, indoors=["rings"])
    s = use(u, first(u, "low-bar-row"), "indoor")
    t = planner.latest_version(u).template
    audit, errors, _ = exchange.create_audit(u, {"schema_version": exchange.IMPORT_SCHEMA, "base_plan_version": 1, "template": t,
                                                 "effective_date": u.profile.today().isoformat(), "rationale": "x"}, "x.json")
    assert not errors and exchange.apply_audit(u, audit.token)[0].number == 2
    s = ScheduledSession.objects.get(user=u, date=s.date)
    u.profile.refresh_from_db()
    assert s.place == "indoor" and s.plan_version.number == 2 and u.profile.indoor_equipment == ["rings"]


# ---- pages -----------------------------------------------------------------------------------------------------------------------

def test_pages_for_every_state(client_for):
    u = member(4)
    s, cl = first(u, "pull-up"), client_for(u)
    url = reverse("schedule:indoor", args=[s.pk])
    assert "Indoor alternative" in cl.get(reverse("today")).content.decode()
    assert "Set up indoor equipment" in cl.get(url + "?place=indoor").content.decode()
    r = cl.post(reverse("settings_indoor") + f"?session={s.pk}", {"equipment": ["high_bar", "nonsense"]})
    assert r.url == url + "?place=indoor"
    u.profile.refresh_from_db()
    assert u.profile.indoor_equipment == ["high_bar"]
    page = cl.get(url + "?place=bodyweight")
    assert "No equivalent" in page.content.decode() and "No pulling exercise" in page.content.decode()
    cl.post(url, {"place": "bodyweight", "seen": "old"})
    s.refresh_from_db()
    assert s.place == ""
    cl.post(url, {"place": "bodyweight", "seen": page.context["new"]["digest"]})
    s.refresh_from_db()
    assert s.place == "bodyweight"
    assert "Bodyweight only" in cl.get(reverse("today")).content.decode()
    assert "Strength · Bodyweight only" in cl.get(reverse("plan")).content.decode()
    cl.post(url, {"place": ""})
    s.refresh_from_db()
    assert s.place == "" and "pull-up" in slugs(s)


@pytest.mark.django_db(transaction=True)
def test_two_taps_at_once_leave_one_session():
    u = member(4)
    s = first(u, "pull-up")
    seen, results, gate = indoor.build(s, u.profile, "bodyweight")["digest"], [], threading.Barrier(3)

    def go():
        try:
            gate.wait()
            indoor.switch(type(u).objects.get(pk=u.pk), s.pk, "bodyweight", seen)
            results.append("ok")
        except workouts.Refused as e:
            results.append(str(e))
        finally:
            connection.close()
    threads = [threading.Thread(target=go) for _ in range(3)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    s.refresh_from_db()
    assert results == ["ok"] * 3 and s.place == "bodyweight"
    assert [x[0] for x in items(s)] == [i["exercise"] for i in indoor.build(s, u.profile, "bodyweight")["items"]]
