"""Optional full-body training and listed weights (#29). Synthetic data only."""
import copy
import datetime as dt
import itertools
import json
import pathlib
import re
import threading

import pytest
from django.core.management import call_command
from django.db import connection, transaction
from django.urls import reverse
from django.utils import timezone

from conftest import due, make_user
from .test_engine import Member, simulated_user
from training import adjust, catalog as cat, engine, exchange, loads, planner, safety, workouts
from training import stages as S
from training.models import Exercise, ExerciseAlternative, PlanVersion, ScheduledSession, SessionExercise, SetResult
from wellness import services

ALL = "1,2,3,4,5"
GEAR = {"unit": "kg", "pairs": [5, 8], "singles": [10], "kettlebells": [12], "bench": False}


@pytest.fixture(autouse=True)
def released(settings):
    """These tests are about the feature itself, so the server switch is on. It is off by default: see the last section."""
    settings.P12_FULL_BODY = True


def inp(full=True, gear=None, **kw):
    d = dict(baseline=0, goal=12, aspiration_date=None, experience="new", days=["mon", "wed", "fri"], minutes=20,
             equipment=["band", "low_bar"], overhead_restricted=False)
    d.update(kw)
    if full:
        d.update(full_body=True, gear=gear or {}, equipment=sorted({*d["equipment"], *loads.codes(gear)}))
    return d


def slugs(t):
    return [i["exercise"] for i in engine.items_of(t)]


def sets(t):
    return sum(i["sets"] for i in engine.items_of(t))


# ---- weights ---------------------------------------------------------------------------------------------------------

def test_weights_are_read_exactly_or_refused():
    assert loads.parse("10 5, 7.5 5", "kg") == [5, 7.5, 10]
    assert loads.parse("", "kg") == []
    for bad in ("7,5", "5kg", "0", "101", "-5", "heavy", "1e2", " ".join(str(n) for n in range(1, 30))):
        with pytest.raises(ValueError):
            loads.parse(bad, "kg")
    assert loads.parse("200", "lb") == [200]


def test_options_follow_what_each_exercise_can_use():
    assert loads.options("goblet-squat", GEAR) == ["5 kg dumbbell", "8 kg dumbbell", "10 kg dumbbell", "12 kg kettlebell"]
    assert loads.options("dumbbell-floor-press", GEAR) == ["2 × 5 kg dumbbells", "2 × 8 kg dumbbells"]  # pairs only
    assert loads.options("squat", GEAR) == [] and loads.options("goblet-squat", {}) == []


def test_next_weight_up_is_a_bounded_step():
    gear = {"unit": "kg", "singles": [2, 4, 5, 10, 14], "kettlebells": [16, 24, 40]}
    up = lambda w: loads.heavier("goblet-squat", w, gear)  # noqa: E731
    assert up("2 kg dumbbell") == "4 kg dumbbell"  # small weights: up to 2.5 kg more
    assert up("5 kg dumbbell") is None  # 10 is double
    assert up("10 kg dumbbell") == "14 kg dumbbell" and up("16 kg kettlebell") == "24 kg kettlebell"
    assert up("24 kg kettlebell") is None and up("40 kg kettlebell") is None
    assert loads.lighter("goblet-squat", "5 kg dumbbell", gear) == "4 kg dumbbell"
    assert loads.lighter("goblet-squat", "2 kg dumbbell", gear) is None


# ---- the plan --------------------------------------------------------------------------------------------------------

def test_full_body_never_reaches_a_plan_that_did_not_choose_it(settings):
    settings.P12_ACTIVE_STAGES = ALL
    for b, n in itertools.product((0, 1, 4, 8), (2, 3)):
        plain = inp(full=False, baseline=b, days=["mon", "wed", "fri"][:n], equipment=["band", "low_bar", "high_bar", "step"])
        t = engine.build(plain)
        assert not set(slugs(t)) & cat.FULL_BODY and "load" not in json.dumps(t) and "full" not in json.dumps(t).lower()
        # weights in the equipment list alone change nothing
        assert engine.build({**plain, "equipment": sorted([*plain["equipment"], *loads.codes({**GEAR, "bench": True})])})["strength"] == t["strength"]


def test_every_combination_is_safe_fits_and_stays_bounded(settings):
    settings.P12_ACTIVE_STAGES = ALL
    kits = [[], ["band"], ["low_bar", "band"], ["high_bar", "low_bar", "band", "step"], ["rings", "high_bar"]]
    gears = [{}, GEAR, {**GEAR, "bench": True}, {"unit": "lb", "kettlebells": [35]}]
    for b, kit, gear, days, minutes, over in itertools.product(
            (None, 0, 1, 4, 8), kits, gears, (["mon", "thu"], ["mon", "wed", "fri"]), (10, 15, 20), (False, True)):
        i = inp(gear=gear, baseline=b, equipment=kit, days=days, minutes=minutes, overhead_restricted=over)
        t = engine.build(i)
        plain = engine.build({k: v for k, v in i.items() if k not in ("full_body", "gear")})
        assert t == engine.build(i) and t["meta"]["stage"] == plain["meta"]["stage"]
        assert sets(t) <= 1.5 * sets(plain) or (not kit and sets(t) <= 20), (sets(t), sets(plain), i)
        for day, was in zip(t["strength"], plain["strength"], strict=True):
            names = [x["exercise"] for x in day["items"]]
            assert names and len(names) == len(set(names))
            assert all(engine.usable(s, i) for s in names)  # nothing that needs gear they don't have
            keys = [x for x in day["items"] if x.get("main") or x.get("required")]
            assert keys == [x for x in was["items"] if x.get("main") or x.get("required")] or minutes < 20  # pull-up work intact
            trusted = safety.trusted_flags(t["meta"]["stage"])
            assert engine.day_seconds(day["items"]) <= minutes * 60 or set(names) <= set(trusted)
        assert not any("load" in x for x in engine.items_of(t))  # no weight is ever guessed


def test_equipment_decides_the_version(settings):
    t = engine.build(inp(gear={**GEAR, "bench": True}))
    assert {"goblet-squat", "romanian-deadlift", "dumbbell-bench-press", "dumbbell-row", "split-squat", "low-bar-row"} <= set(slugs(t))
    assert "dumbbell-floor-press" in slugs(engine.build(inp(gear=GEAR)))
    single = slugs(engine.build(inp(gear={"unit": "kg", "singles": [8]})))
    assert "goblet-squat" in single and not {"dumbbell-floor-press", "dumbbell-bench-press"} & set(single)
    none = engine.build(inp(equipment=[]))
    assert {"squat", "glute-bridge", "incline-push-up", "split-squat"} <= set(slugs(none)) and not set(slugs(none)) & set(cat.LOADED)
    assert any("No weights are listed" in r for r in none["meta"]["reasons"])
    assert "no exercise professional has reviewed them" in " ".join(engine.rationale(t))


def test_the_catalog_backs_every_new_exercise(catalog):
    videos = pathlib.Path(cat.__file__).with_name("exercise_videos.json")
    listed = {v["exercise"] for v in json.loads(videos.read_text())["videos"] if v.get("publish")}
    for slug in cat.FULL_BODY:
        e = Exercise.objects.get(slug=slug)
        assert e.review_status == "draft" and not e.published and e.steps and e.stop_if and slug in S.LIMITS and slug in listed
        for link in e.approved_alternatives():
            assert link.alternative.unit == e.unit
            if e.stage == 1:
                assert safety.dose_error(link.alternative.slug, 2, 8, 1) is None
            else:  # the starting numbers carry over
                start = next(i["target"] for new in S.FULL_BODY_NEW.values() for v in new.values()
                             for i in (v if isinstance(v, list) else [v]) if i["exercise"] == slug)
                assert safety.dose_error(link.alternative.slug, 2, start, e.stage) is None
    assert set(cat.LOADED) <= cat.FULL_BODY


def test_the_public_library_lists_what_the_server_offers(catalog, client, settings):
    """All of it, every stage, once full-body training is released; only the core program before that."""
    def listed(slug):
        link = reverse("exercise", args=[slug])
        return (f'href="{link}"' in client.get(reverse("exercises")).content.decode(),
                f"{link}</loc>" in client.get(reverse("sitemap")).content.decode(), client.get(link).status_code == 200)
    core = {e.slug for e in Exercise.objects.filter(published=True)}
    assert core | cat.FULL_BODY == {e["slug"] for e in cat.EXERCISES}
    for slug in core | cat.FULL_BODY:
        assert listed(slug) == (True,) * 3, slug
    page = client.get(reverse("exercises"))
    shown = page.context["exercises"]
    assert len(shown) == len(cat.EXERCISES) and {x["stage_label"] for x in shown} == {f"Stage {n}" for n in range(1, 6)}
    assert "pending review" not in page.content.decode() and "No exercise professional has reviewed" in page.content.decode()
    assert {x["pattern"] for x in client.get(reverse("exercises") + "?pattern=Legs").context["exercises"]} == {"Legs"}
    program, gear = (client.get(reverse(n)).content.decode() for n in ("program", "equipment"))
    assert 'id="full-body"' in program and "Goblet squat" in program and "Flat bench" in gear
    for e in catalog.values():  # everything a later stage brings in is named there, with a link
        assert e.stage == 1 or f'href="{reverse("exercise", args=[e.slug])}"' in program, e.slug
    settings.P12_FULL_BODY = False
    program, gear = (client.get(reverse(n)).content.decode() for n in ("program", "equipment"))
    assert 'id="full-body"' not in program and "Chin-up" not in program and "Strict pull-up" in program and "Flat bench" not in gear
    for slug in core:
        assert listed(slug) == (True,) * 3, slug
    for slug in cat.FULL_BODY:
        assert listed(slug) == (False,) * 3, slug
    assert "Full body" not in client.get(reverse("exercises")).content.decode()


# ---- the year: something new in every stage, core work every week ------------------------------------------------------------

@pytest.mark.parametrize("minutes", [15, 20])
def test_every_stage_brings_something_new(settings, minutes):
    settings.P12_ACTIVE_STAGES = ALL
    i = inp(gear={**GEAR, "bench": True}, minutes=20, equipment=["band", "low_bar", "high_bar", "step"])
    seen, new = set(slugs(engine.build(i, n=1))), {}
    for n in range(2, 6):
        now = set(slugs(engine.build(i, n=n)))
        new[n] = (now - seen) & cat.FULL_BODY
        seen |= now
    assert new == {2: {"step-up", "side-plank"}, 3: {"suitcase-carry"}, 4: {"chin-up"}, 5: {"reverse-lunge"}}
    for n, days in itertools.product(range(1, 6), (["mon", "thu"], ["mon", "wed", "fri"])):
        t = engine.build({**i, "minutes": minutes, "days": days}, n=n)
        assert len(days) == 2 and minutes == 15 or any(x.get("weekly") for x in engine.items_of(t))  # there the key lift fills the time
        bar = [any(x["exercise"] in ("pull-up", "assisted-pull-up", "chin-up") for x in d["items"]) for d in t["strength"]]
        assert n == 1 or sum(bar) == 2  # chin-ups never add a third day on the bar


def test_growing_never_pushes_the_core_exercise_or_another_one_out():
    i = inp(gear={**GEAR, "bench": True}, equipment=["band", "low_bar", "high_bar", "step"])
    t = engine.build(i, n=1)
    core = next(x for x in engine.items_of(t) if x.get("weekly"))
    day = next(d for d in t["strength"] if core in d["items"])
    row = [(x["exercise"], x) for x in day["items"]]
    assert day["items"][safety.first_to_drop(row, 1)] is not core
    assert safety.first_to_drop([("low-bar-row", {}), (core["exercise"], core)], 1) == 1  # last of the optional work, never the key lift
    press = next(x for x in day["items"] if x["exercise"] == "dumbbell-bench-press")
    args = ("dumbbell-bench-press", press["sets"], press["target"])
    assert engine.room_for_set(t, *args, 40) and not engine.room_for_set(t, *args, 20)
    old = copy.deepcopy(t)
    for x in engine.items_of(old):
        x.pop("weekly", None)
    assert engine.room_for_set(old, *args, 10)  # a plan from before keeps its rule until the member accepts a new one
    meta, top = {"stage": 1, "inputs": i}, ["comfortable"] * 2
    assert engine.decide_item("incline-push-up", "reps", 2, 12, top, meta)[1] == {"sets": 3}
    assert engine.decide_item("incline-push-up", "reps", 2, 12, top, {**meta, "stage": 3}, room=False)[1]["exercise"] == "push-up"


@pytest.mark.django_db
@pytest.mark.parametrize("minutes", [15, 20])
def test_core_and_leg_work_stay_in_every_month_of_the_year(catalog, settings, minutes):
    from training import year
    settings.P12_ACTIVE_STAGES = ALL
    u = make_user(session_minutes=minutes, equipment=["low_bar", "band", "high_bar", "step"])
    planner.start_plan(u, u.profile.today())
    choose(u, {**GEAR, "bench": True})
    names = {p: {e["name"] for e in cat.EXERCISES if e["pattern"] == p} for p in ("Core", "Legs")}
    for m in year.outlook(u)["months"][1:]:
        rows = [r for w in m["week"] for r in w["rows"]]
        for pattern, wanted in names.items():
            assert any(r.startswith(tuple(wanted)) for r in rows), (m["label"], pattern, rows)


@pytest.mark.django_db
def test_an_older_plan_stays_as_it_is_until_the_member_changes_it(lifter, clock):
    u = lifter
    v = planner.latest_version(u)
    for x in engine.items_of(v.template):
        x.pop("weekly", None)
    v.save()
    before = copy.deepcopy(v.template)
    train(u, clock)
    planner.ensure_horizon(u)
    v.refresh_from_db()
    assert planner.latest_version(u) == v and v.template == before


@pytest.mark.django_db
def test_a_weighted_carry_is_picked_timed_and_steps_up(catalog, clock, settings):
    settings.P12_ACTIVE_STAGES = ALL
    u = make_user(session_minutes=20, equipment=["low_bar", "band", "high_bar", "step"], current_pullups=1)
    planner.start_plan(u, clock.day)
    choose(u)
    s = train(u, clock, slug="suitcase-carry")
    a = s.attempts.get(exercise__slug="suitcase-carry")
    assert a.unit == "seconds" and set(a.sets.values_list("load", flat=True)) == {"8 kg dumbbell"}
    adjust.decide(u, offer(u, "suitcase-carry")["key"], accept=True)
    train(u, clock, slug="suitcase-carry")
    train(u, clock, slug="suitcase-carry")
    assert offer(u, "suitcase-carry")["change"] == {"target": 25}
    assert item(u, "suitcase-carry")["load"] == "8 kg dumbbell"


# ---- a member ---------------------------------------------------------------------------------------------------------

class Clock:
    def __init__(self, day):
        self.day = day

    def now(self):
        return dt.datetime.combine(self.day, dt.time(12), tzinfo=dt.UTC)


@pytest.fixture
def clock(monkeypatch):
    c = Clock(dt.date(2027, 1, 4))  # a Monday
    monkeypatch.setattr(timezone, "now", c.now)
    return c


@pytest.fixture
def lifter(catalog, clock):
    """A member whose plan already includes full body, with weights listed."""
    u = make_user(session_minutes=20, equipment=["low_bar", "band"])
    planner.start_plan(u, clock.day)
    choose(u)
    return u


def choose(u, gear=GEAR, focus="full_body"):
    services.set_enabled(u, ["strength"])
    u.profile.training_focus, u.profile.strength_gear = focus, gear
    u.profile.save()
    planner.revise_from_settings(u)


def train(u, clock, weight="8 kg dumbbell", difficulty="easy", short_by=0, slug="goblet-squat", discomfort="none"):
    """Do the next session with this exercise on its day; every set at target minus short_by."""
    for _ in range(15):
        planner.ensure_horizon(u)
        s = ScheduledSession.objects.filter(user=u, date=clock.day, kind="strength", status="planned").first()
        if s and s.attempts.filter(exercise__slug=slug).exists():
            break
        if s:
            finish_all(u, s)
        clock.day += dt.timedelta(days=1)
    a = s.attempts.get(exercise__slug=slug)
    workouts.start(u, s.pk)
    if weight and a.exercise.slug in cat.LOADED:
        workouts.choose_weight(u, a.pk, weight)
    finish_all(u, s, {slug: short_by}, difficulty, discomfort)
    clock.day += dt.timedelta(days=1)
    return s


def finish_all(u, s, short=None, difficulty="easy", discomfort="none"):
    for a in s.attempts.select_related("exercise"):
        for r in a.sets.all():
            workouts.log_set(u, r.pk, actual=r.target - (short or {}).get(a.exercise.slug, 0))
    workouts.finish(u, s.pk, difficulty, discomfort)


def offer(u, slug="goblet-squat"):
    found = [x for x in adjust.suggestions(u) if x.get("slug") == slug]
    assert len(found) <= 1
    return found[0] if found else None


def item(u, slug="goblet-squat"):
    return next((i for i in engine.items_of(planner.latest_version(u).template) if i["exercise"] == slug), None)


@pytest.mark.django_db
def test_first_session_sets_a_working_weight_and_progress_is_one_step(lifter, clock):
    u = lifter
    assert "load" not in item(u)
    first = train(u, clock, "8 kg dumbbell")
    assert set(first.attempts.get(exercise__slug="goblet-squat").sets.values_list("load", flat=True)) == {"8 kg dumbbell"}
    s = offer(u)
    assert s["kind"] == "load" and s["change"] == {"load": "8 kg dumbbell"} and not adjust.ai_may_accept(s)
    adjust.decide(u, s["key"], accept=True)
    assert item(u) == {"exercise": "goblet-squat", "sets": 2, "target": 8, "load": "8 kg dumbbell"}
    planned = SessionExercise.objects.filter(session__user=u, session__status="planned", exercise__slug="goblet-squat")
    assert planned and all(a.load == "8 kg dumbbell" for a in planned)
    assert offer(u) is None  # the baseline session is not counted again
    train(u, clock)
    assert offer(u) is None  # one session is not enough
    train(u, clock)
    s = offer(u)
    assert (s["kind"], s["change"]) == ("progress", {"target": 10}) and not adjust.ai_may_accept(s)
    first.refresh_from_db()
    assert first.attempts.get(exercise__slug="goblet-squat").load == ""  # history keeps what was planned then


@pytest.mark.django_db
def test_top_of_the_range_moves_to_the_next_weight_at_fewer_reps(lifter, clock):
    u = lifter
    v = planner.latest_version(u)
    t = copy.deepcopy(v.template)
    next(i for i in engine.items_of(t) if i["exercise"] == "goblet-squat").update(target=12, load="8 kg dumbbell")
    planner.regenerate(u, planner.new_version(u, t, "adjust", clock.day), clock.day)
    train(u, clock)
    train(u, clock)
    s = offer(u)
    assert s["change"] == {"load": "10 kg dumbbell", "target": 6} and "10 kg dumbbell" in s["text"]
    adjust.decide(u, s["key"], accept=True)
    assert item(u)["load"] == "10 kg dumbbell" and item(u)["target"] == 6


@pytest.mark.parametrize("weight,kw,change", [
    ("8 kg dumbbell", {"difficulty": "hard"}, {"load": "5 kg dumbbell"}),
    ("8 kg dumbbell", {"short_by": 3}, {"load": "5 kg dumbbell"}),
    ("5 kg dumbbell", {"difficulty": "hard"}, None),
    ("5 kg dumbbell", {"short_by": 3}, {"exercise": "squat", "sets": 2, "target": 10}),
    ("8 kg dumbbell", {"difficulty": ""}, None),
])
@pytest.mark.django_db
def test_a_hard_first_session_only_ever_gets_easier(lifter, clock, weight, kw, change):
    train(lifter, clock, weight, **kw)
    s = offer(lifter)
    assert (s and s["change"]) == change
    if change and "exercise" in change:
        adjust.decide(lifter, s["key"], accept=True)
        assert item(lifter) is None and "load" not in item(lifter, "squat")


def test_under_target_at_the_floor_goes_lighter_then_unweighted():
    meta = {"stage": 1, "inputs": inp(gear=GEAR)}
    under = ["under", "under"]
    assert engine.decide_item("goblet-squat", "reps", 2, 8, under, meta, "8 kg dumbbell")[1] == {"target": 6}
    assert engine.decide_item("goblet-squat", "reps", 2, 6, under, meta, "8 kg dumbbell")[1] == {"load": "5 kg dumbbell"}
    assert engine.decide_item("goblet-squat", "reps", 2, 6, under, meta, "5 kg dumbbell")[1]["exercise"] == "squat"
    top = ["comfortable", "comfortable"]
    assert engine.decide_item("goblet-squat", "reps", 2, 12, top, meta, "12 kg kettlebell")[1] == {"sets": 3}  # nothing heavier
    assert engine.decide_item("goblet-squat", "reps", 2, 12, top, {**meta, "mode": "maintain"}, "8 kg dumbbell")[0] == "hold"
    # without full body, a bodyweight squat at its ceiling stays there
    assert engine.decide_item("squat", "reps", 3, 15, top, {"stage": 1, "inputs": inp(full=False, equipment=["dumbbells"])})[0] == "ceiling"


@pytest.mark.django_db
def test_pain_stops_every_step_up(lifter, clock):
    u = lifter
    train(u, clock)
    assert offer(u)["kind"] == "load"
    pull = train(u, clock, None, slug="split-squat")  # another day, another exercise
    pull.next_day_feeling = "pain"
    pull.save()
    assert offer(u) is None
    s = ScheduledSession.objects.filter(user=u, status="planned", date__gte=clock.day, kind="strength").first()
    clock.day = s.date
    workouts.start(u, s.pk)
    workouts.stop(u, s.pk, "pain")
    u.profile.refresh_from_db()
    assert u.profile.paused_at and adjust.suggestions(u) == []


@pytest.mark.django_db
def test_other_weights_are_not_evidence_and_heavier_is_refused(lifter, clock):
    u = lifter
    train(u, clock)
    adjust.decide(u, offer(u)["key"], accept=True)
    train(u, clock, "5 kg dumbbell")
    train(u, clock, "5 kg dumbbell")
    assert offer(u) is None  # two easy sessions, but lighter than planned
    a = SessionExercise.objects.filter(session__user=u, session__status="planned", exercise__slug="goblet-squat").first()
    due(a.session)
    workouts.start(u, a.session_id)
    for label in ("10 kg dumbbell", "20 kg dumbbell", "", "2 × 8 kg dumbbells"):
        with pytest.raises(workouts.Refused):
            workouts.choose_weight(u, a.pk, label)
    one, two = a.sets.all()
    workouts.log_set(u, one.pk, actual=8)
    workouts.choose_weight(u, a.pk, "5 kg dumbbell")  # lighter part-way: the first set keeps its weight
    workouts.log_set(u, two.pk, actual=8)
    assert list(a.sets.values_list("load", flat=True)) == ["8 kg dumbbell", "5 kg dumbbell"]
    workouts.undo_last(u, a.pk)
    assert SetResult.objects.get(pk=two.pk).load == ""
    a.refresh_from_db()
    new = workouts.swap(u, a.pk, Exercise.objects.get(slug="squat"))
    assert (new.exercise.slug, new.weight) == ("squat", "")


@pytest.mark.django_db
def test_swapping_a_press_keeps_the_same_pair(catalog, clock):
    u = make_user(session_minutes=20, equipment=["low_bar", "band"])
    planner.start_plan(u, clock.day)
    choose(u, {**GEAR, "bench": True})
    a = SessionExercise.objects.filter(session__user=u, exercise__slug="dumbbell-bench-press").first()
    clock.day = a.session.date
    workouts.start(u, a.session_id)
    workouts.choose_weight(u, a.pk, "2 × 5 kg dumbbells")
    assert workouts.swap(u, a.pk, Exercise.objects.get(slug="dumbbell-floor-press")).weight == "2 × 5 kg dumbbells"


@pytest.mark.django_db
def test_the_same_pull_up_stages_and_gates_apply(catalog, clock, settings):
    settings.P12_ACTIVE_STAGES = ALL
    u = simulated_user(clock, session_minutes=20)
    choose(u, {})
    m = Member(u, clock)
    assert m.run(330, until=lambda m: m.stage["stage"] == 3)
    assert m.stages == [1, 2, 3] and m.stage["inputs"]["full_body"]
    t = planner.latest_version(u).template
    assert "side-plank" in slugs(t) and not {"suitcase-carry", "split-squat"} & set(slugs(t))  # no weights listed: the version without
    assert [i["exercise"] for i in t["strength"][0]["items"]][:2] == ["pull-up", "band-external-rotation"]


# ---- turning it on and off ----------------------------------------------------------------------------------------------

@pytest.mark.django_db
def test_choosing_it_previews_first_and_turning_it_off_restores_pull_ups(planned_user, client_for):
    u, c = planned_user, client_for(planned_user)
    url, before = reverse("settings_full_body"), planner.latest_version(u)
    assert c.get(url).status_code == c.post(url, {"focus": "full_body"}).status_code == 403
    assert "Full-body training" not in c.get(reverse("profile")).content.decode()
    on = c.post(reverse("settings_features"), {"modules": ["strength"]})
    assert on.url == url + "?focus=full_body"  # straight to the choice
    page = c.get(on.url).content.decode()
    assert re.search(r'value="full_body" checked', page) and "No exercise professional has reviewed these exercises" in page
    assert planner.latest_version(u).pk == before.pk  # the switch alone changes nothing
    assert c.post(reverse("settings_features"), {"modules": ["strength"]}).url == reverse("profile")  # it was on already
    bad = c.post(url, {"focus": "full_body", "unit": "kg", "pairs": "7,5"})
    assert bad.status_code == 200 and "dot for halves" in bad.content.decode() and 'value="7,5"' in bad.content.decode()
    r = c.post(url, {"focus": "full_body", "unit": "kg", "pairs": "5 8", "kettlebells": "12"}, follow=True)
    page = r.content.decode()
    assert "Review your plan" in page and "Goblet squat 2 × 8 · choose a weight" in page and "sets a week" in page
    assert planner.latest_version(u).pk == before.pk
    done = set(ScheduledSession.objects.filter(user=u, date__lt=u.profile.today()).values_list("pk", flat=True))
    c.post(reverse("settings_review_decide"), {"decision": "apply"})
    u.profile.refresh_from_db()
    assert u.profile.full_body and "goblet-squat" in slugs(planner.latest_version(u).template)
    assert "Full-body training" in c.get(reverse("profile")).content.decode()
    c.post(reverse("settings_features"), {})
    u.profile.refresh_from_db()
    t = planner.latest_version(u).template
    assert not u.profile.full_body and u.profile.strength_gear["pairs"] == [5, 8]
    assert set(slugs(t)) == set(slugs(before.template)) and "full_body" not in t["meta"]["inputs"]
    future = ScheduledSession.objects.filter(user=u, date__gte=u.profile.today(), status="planned")
    assert future and not SessionExercise.objects.filter(session__in=future, exercise__slug__in=cat.FULL_BODY).exists()
    assert done <= set(ScheduledSession.objects.filter(user=u).values_list("pk", flat=True))
    n = PlanVersion.objects.filter(user=u).count()
    c.post(reverse("settings_features"), {"modules": ["strength"]})
    assert PlanVersion.objects.filter(user=u).count() == n  # on again: nothing until it is chosen again


@pytest.mark.django_db
def test_a_preview_left_open_is_refused_after_the_module_goes_off(planned_user, client_for):
    u, c = planned_user, client_for(planned_user)
    services.set_enabled(u, ["strength"])
    c.post(reverse("settings_full_body"), {"focus": "full_body", "unit": "kg"})
    services.set_enabled(u, [])
    n = planner.latest_version(u).number
    c.post(reverse("settings_review_decide"), {"decision": "apply"})
    u.profile.refresh_from_db()
    assert not u.profile.full_body and planner.latest_version(u).number == n


@pytest.mark.django_db
def test_the_service_itself_refuses_a_module_that_is_off_and_deleted_weights(planned_user):
    u = planned_user
    base, full = planner.latest_version(u).number, {"training_focus": "full_body", "strength_gear": GEAR}
    with pytest.raises(planner.Refused, match="turned off"):
        planner.apply_settings(u, full, base, "x")
    services.set_enabled(u, ["strength"])
    u.profile.strength_gear = {"unit": "kg", "singles": [4]}
    u.profile.save()
    services.delete_entries(u, "strength")  # the preview was made before this
    with pytest.raises(planner.Refused, match="weights changed"):
        planner.apply_settings(u, full, base, "x", gear={"unit": "kg", "singles": [4]})
    u.profile.refresh_from_db()
    assert not u.profile.full_body and u.profile.strength_gear == {} and planner.latest_version(u).number == base
    assert planner.apply_settings(u, full, base, "x", gear={}).number == base + 1


@pytest.mark.django_db
def test_turning_it_off_never_offers_a_missed_full_body_day(lifter, clock):
    u = lifter
    missed = ScheduledSession.objects.get(user=u, date=clock.day)
    clock.day += dt.timedelta(days=1)
    services.set_enabled(u, [])
    missed.refresh_from_db()
    assert (missed.status, missed.status_reason) == ("skipped", "plan changed")
    offered = workouts.todays_session(u, clock.day)[0]
    assert offered is None or not offered.attempts.filter(exercise__slug__in=cat.FULL_BODY).exists()


@pytest.mark.django_db
def test_turning_it_off_mid_workout_keeps_the_logged_sets(lifter, clock):
    u = lifter
    a = SessionExercise.objects.get(session__user=u, session__date=clock.day, exercise__slug="goblet-squat")
    workouts.start(u, a.session_id)
    workouts.choose_weight(u, a.pk, "8 kg dumbbell")
    one, two = a.sets.all()
    workouts.log_set(u, one.pk, actual=8)
    services.set_enabled(u, [])
    workouts.log_set(u, two.pk, actual=7)
    assert list(a.sets.values_list("actual", "load")) == [(8, "8 kg dumbbell"), (7, "8 kg dumbbell")]


@pytest.mark.django_db
def test_pull_up_progress_survives_a_change_of_focus(catalog, clock):
    u = make_user(session_minutes=20, equipment=["low_bar", "band"])
    planner.start_plan(u, clock.day)
    t = copy.deepcopy(planner.latest_version(u).template)
    for i in engine.items_of(t):
        if i["exercise"] in ("low-bar-row", "squat"):
            i["target"] = 9 if i["exercise"] == "low-bar-row" else 14
    planner.new_version(u, t, "adjust", clock.day)
    choose(u)
    assert item(u, "low-bar-row")["target"] == 9 and item(u, "squat") is None
    clock.day += dt.timedelta(days=20)
    services.set_enabled(u, [])
    assert item(u, "low-bar-row")["target"] == 9 and item(u, "squat")["target"] == 14
    choose(u)
    clock.day += dt.timedelta(days=60)
    services.set_enabled(u, [])
    assert item(u, "squat")["target"] == 12  # too long ago to count: back to the start


@pytest.mark.django_db
def test_removing_a_weight_starts_that_exercise_again(lifter, clock):
    u = lifter
    train(u, clock)
    adjust.decide(u, offer(u)["key"], accept=True)
    choose(u, {"unit": "kg", "pairs": [5]})
    assert item(u) == {"exercise": "goblet-squat", "sets": 2, "target": 8}
    assert services.stored(u) == [("strength", "Full-body strength training", 1)]
    assert services.delete_entries(u, "strength") == 1
    assert item(u) is None and item(u, "squat") and services.stored(u) == []


# ---- the other ways into a plan ---------------------------------------------------------------------------------------------

def revision(u, **goblet):
    t = copy.deepcopy(planner.latest_version(u).template)
    next(i for i in engine.items_of(t) if i["exercise"] == "goblet-squat").update(goblet)
    return {"schema_version": exchange.IMPORT_SCHEMA, "base_plan_version": planner.latest_version(u).number,
            "effective_date": u.profile.today().isoformat(), "template": t, "rationale": "Synthetic"}


@pytest.mark.django_db
def test_import_and_rollback_use_the_same_rules(lifter, clock, client_for):
    u = lifter
    errors = exchange.validate(u, revision(u, load="8 kg dumbbell"))[0]
    assert len(errors) == 1 and "no working weight" in errors[0]
    train(u, clock)
    adjust.decide(u, offer(u)["key"], accept=True)
    with_weight = planner.latest_version(u).number
    assert exchange.validate(u, revision(u))[0] == []  # what was exported imports unchanged
    assert exchange.validate(u, revision(u, load="5 kg dumbbell"))[0] == []
    for load, why in (("10 kg dumbbell", "heavier"), ("9 kg dumbbell", "isn't one"), (8, "load must"), ("2 × 8 kg dumbbells", "isn't one")):
        errors = exchange.validate(u, revision(u, load=load))[0]
        assert len(errors) == 1 and why in errors[0]
    audit, errors, _ = exchange.create_audit(u, revision(u, load="5 kg dumbbell"), "x.json")
    assert exchange.apply_audit(u, audit.token)[0] and item(u)["load"] == "5 kg dumbbell"
    c = client_for(u)
    assert c.post(reverse("data:rollback", args=[with_weight])).status_code == 400  # would be heavier again
    assert c.post(reverse("data:rollback", args=[1])).status_code == 302  # the pull-up plan from before
    u.profile.refresh_from_db()
    assert not u.profile.full_body and item(u) is None
    assert c.post(reverse("data:rollback", args=[2])).status_code == 400  # full body is no longer chosen


@pytest.mark.django_db
def test_an_import_cannot_add_full_body_to_a_pull_up_plan(planned_user):
    t = copy.deepcopy(planner.latest_version(planned_user).template)
    t["strength"][0]["items"] = [{"exercise": "glute-bridge", "sets": 2, "target": 8}]
    data = {"schema_version": exchange.IMPORT_SCHEMA, "base_plan_version": 1, "template": t,
            "effective_date": planned_user.profile.today().isoformat()}
    assert "part of full-body training" in exchange.validate(planned_user, data)[0][0]


@pytest.mark.django_db
def test_export_shows_weights_only_when_there_are_some(lifter, clock):
    planned_user = make_user("b@example.com")
    planner.start_plan(planned_user, clock.day)
    train(lifter, clock)
    out = exchange.build_export(lifter, {"profile", "sessions"})
    assert out["full_body"]["weights"]["pairs"] == [5, 8] and '"load": "8 kg dumbbell"' in json.dumps(out)
    assert "8 kg dumbbell" in exchange.build_csv(lifter, False)
    plain = json.dumps(exchange.build_export(planned_user, {"profile", "plan", "sessions"}))
    assert "load" not in plain and "full_body" not in plain and "load" not in exchange.build_csv(planned_user, False)


@pytest.mark.django_db
def test_ai_never_steps_up_a_weight_and_sees_no_weight_list(lifter, clock):
    from coach import context, proposals
    train(lifter, clock)
    s = offer(lifter)
    with pytest.raises(proposals.Invalid):
        proposals.validate(lifter, {"plan_version": planner.latest_version(lifter).number, "rationale": "x",
                                    "operations": [{"op": "accept_suggestion", "suggestion_key": s["key"]}]})
    assert "strength_gear" not in json.dumps(context.build(lifter)[0])


@pytest.mark.django_db
def test_weights_are_private_to_their_owner(lifter, clock, client_for):
    other = make_user("b@example.com")
    planner.start_plan(other, clock.day)
    a = SessionExercise.objects.filter(session__user=lifter, exercise__slug="goblet-squat").first()
    clock.day = a.session.date
    assert client_for(other).post(reverse("workouts:weight", args=[a.pk]), {"weight": "5 kg dumbbell"}).status_code == 404
    c = client_for(lifter)
    page = c.get(reverse("workouts:attempt", args=[a.pk])).content.decode()
    assert "Which weight are you using?" in page and "12 kg kettlebell" in page
    c.post(reverse("workouts:weight", args=[a.pk]), {"weight": "8 kg dumbbell"})
    page = c.get(reverse("workouts:attempt", args=[a.pk])).content.decode()
    assert "Reps done in set 1" in page and "Change weight" in page


@pytest.mark.django_db
def test_load_catalog_adds_the_exercises_to_an_existing_site(planned_user):
    n = Exercise.objects.count()
    call_command("load_catalog")
    assert Exercise.objects.count() == n == len(cat.EXERCISES)


@pytest.mark.django_db(transaction=True)
def test_applying_a_preview_while_the_module_is_turned_off_never_leaves_full_body_on(catalog):
    """Another connection turns the module off in the middle of the apply: it waits, then puts the pull-up plan back."""
    u = make_user()
    planner.start_plan(u, u.profile.today())
    services.set_enabled(u, ["strength"])
    base, errors = planner.latest_version(u).number, []

    def turn_off():
        try:
            services.set_enabled(type(u).objects.get(pk=u.pk), [])
        except Exception as e:  # noqa: BLE001 - reported by the assertion below
            errors.append(e)
        finally:
            connection.close()

    t = threading.Thread(target=turn_off)
    with transaction.atomic():
        planner.apply_settings(u, {"training_focus": "full_body", "strength_gear": GEAR}, base, "x", gear={})
        t.start()
        t.join(1)
        assert t.is_alive()  # waiting for this write
    t.join(20)
    assert not t.is_alive() and errors == []
    fresh = type(u).objects.get(pk=u.pk)
    assert services.enabled(fresh) == [] and not fresh.profile.full_body
    assert not set(slugs(planner.latest_version(fresh).template)) & cat.FULL_BODY


# ---- the server switch (P12_FULL_BODY) --------------------------------------------------------------------------------------

def full_body_left(u):
    """Full-body exercises someone could still train: unstarted sessions, plus open sets of a started one."""
    a = SessionExercise.objects.filter(session__user=u, exercise__slug__in=cat.FULL_BODY)
    return a.filter(session__status="planned", session__started_at__isnull=True).count() + a.filter(
        session__finished_at__isnull=True, session__started_at__isnull=False, sets__status="pending").count()


def test_the_switch_is_off_unless_the_server_sets_it():
    import os
    import subprocess
    import sys
    env = {k: v for k, v in os.environ.items() if k != "P12_FULL_BODY"}
    for value, expected in ((None, "False"), ("0", "False"), ("1", "True")):
        out = subprocess.run([sys.executable, "-c", "from config import settings; print(settings.P12_FULL_BODY)"], check=True, text=True,
                             capture_output=True, env={**env, "P12_TESTING": "1", **({"P12_FULL_BODY": value} if value else {})})
        assert out.stdout.strip() == expected
    example = pathlib.Path(cat.__file__).parents[1] / "deploy" / "project12.env.example"
    assert "\nP12_FULL_BODY=0\n" in example.read_text()


def test_the_engine_ignores_full_body_inputs_while_unreleased(settings):
    settings.P12_FULL_BODY = False
    settings.P12_ACTIVE_STAGES = ALL
    for b, days in itertools.product((None, 0, 1, 4, 8), (["mon", "thu"], ["mon", "wed", "fri"])):
        i = inp(gear={**GEAR, "bench": True}, baseline=b, days=days)
        assert not set(slugs(engine.build(i))) & cat.FULL_BODY
        assert not any(engine.usable(s, i) for s in cat.FULL_BODY)


@pytest.mark.django_db
def test_unreleased_choices_are_saved_and_the_plan_stays(planned_user, client_for, settings):
    settings.P12_FULL_BODY = False
    u, c, url = planned_user, client_for(planned_user), reverse("settings_full_body")
    before = planner.latest_version(u)
    assert c.post(reverse("settings_features"), {"modules": ["strength"]}).url == reverse("profile")
    assert "Not available yet" in c.get(url).content.decode()
    form = {"focus": "full_body", "unit": "kg", "pairs": "5 8"}
    c.post(url, form)
    page = c.post(reverse("settings_review_decide"), {"decision": "apply"}, follow=True).content.decode()
    assert "Your plan stays as it is" in page and "Chosen, not available yet" in page
    u.profile.refresh_from_db()
    assert u.profile.training_focus == "full_body" and u.profile.strength_gear["pairs"] == [5, 8] and not u.profile.full_body
    assert planner.latest_version(u).pk == before.pk and full_body_left(u) == 0
    planner.apply_settings(u, {"session_minutes": 20}, before.number, "x")  # another setting changes: still pull-ups
    assert not set(slugs(planner.latest_version(u).template)) & cat.FULL_BODY
    settings.P12_FULL_BODY = True
    n = planner.latest_version(u).number
    c.get(reverse("today"))
    assert planner.latest_version(u).number == n and full_body_left(u) == 0  # the release alone changes no plan
    assert "Review your plan" in c.post(url, form, follow=True).content.decode()  # the same choice again, now previewed
    c.post(reverse("settings_review_decide"), {"decision": "apply"})
    assert "goblet-squat" in slugs(planner.latest_version(u).template)


@pytest.mark.parametrize("via", ["today", "plan", "api", "connector", "horizon", "reminder"])
@pytest.mark.django_db
def test_an_earlier_plan_goes_back_to_pull_ups_whichever_way_it_is_read(lifter, clock, client_for, settings, via):
    u = lifter
    done = train(u, clock)
    kept = list(SetResult.objects.filter(attempt__session=done).order_by("pk").values())
    missed = ScheduledSession.objects.filter(user=u, status="planned", date__gte=clock.day, kind="strength").order_by("date").first()
    clock.day = missed.date + dt.timedelta(days=1)
    assert full_body_left(u)
    settings.P12_FULL_BODY = False
    u = type(u).objects.get(pk=u.pk)
    if via == "connector":
        from connector import tools
        settings.PROJECT12_COACH_ENABLED = settings.P12_MCP_ENABLED = True
        tools.call(tools.Caller(u, frozenset({"training:read"})), "get_today_plan", {})
    elif via == "horizon":
        planner.ensure_horizon(u)
    elif via == "reminder":
        type(u.profile).objects.filter(user=u).update(reminder_enabled=True, reminder_time=dt.time(7))
        call_command("send_reminders")
    else:
        assert client_for(u).get({"today": reverse("today"), "plan": reverse("plan"), "api": reverse("api:today")}[via]).status_code == 200
    assert full_body_left(u) == 0
    missed.refresh_from_db()
    assert (missed.status, missed.status_reason) == ("skipped", "plan changed")
    v = planner.latest_version(u)
    assert not planner.is_full_body(v) and ScheduledSession.objects.filter(user=u, status="planned", date__gte=clock.day).exists()
    assert list(SetResult.objects.filter(attempt__session=done).order_by("pk").values()) == kept
    done.refresh_from_db()
    assert done.status == "completed"
    fresh = type(u).objects.get(pk=u.pk)
    assert fresh.profile.training_focus == "full_body" and fresh.profile.strength_gear == GEAR
    planner.withdraw_full_body(fresh)
    assert planner.latest_version(u).number == v.number  # once only


@pytest.mark.django_db
def test_direct_requests_cannot_start_or_continue_a_withdrawn_exercise(lifter, clock, client_for, settings):
    u, c = lifter, client_for(lifter)
    a = SessionExercise.objects.get(session__user=u, session__date=clock.day, exercise__slug="goblet-squat")
    settings.P12_FULL_BODY = False
    fresh = type(u).objects.get(pk=u.pk)
    with pytest.raises(workouts.Refused):
        workouts.start(fresh, a.session_id)
    settings.P12_FULL_BODY = True
    choose(u)
    a = SessionExercise.objects.get(session__user=u, session__date=clock.day, exercise__slug="goblet-squat")
    settings.P12_FULL_BODY = False
    assert c.post(reverse("workouts:start", args=[a.session_id])).status_code == 404
    assert c.post(reverse("workouts:weight", args=[a.pk]), {"weight": "8 kg dumbbell"}).status_code == 404
    assert full_body_left(u) == 0 and not ScheduledSession.objects.filter(user=u, started_at__isnull=False).exists()


@pytest.mark.django_db
def test_a_workout_in_progress_keeps_logged_sets_and_closes_the_rest(lifter, clock, client_for, settings):
    u, c = lifter, client_for(lifter)
    a = SessionExercise.objects.get(session__user=u, session__date=clock.day, exercise__slug="goblet-squat")
    workouts.start(u, a.session_id)
    workouts.choose_weight(u, a.pk, "8 kg dumbbell")
    one, two = a.sets.all()
    workouts.log_set(u, one.pk, actual=8)
    settings.P12_FULL_BODY = False
    with pytest.raises(workouts.Conflict):
        workouts.log_set(u, two.pk, actual=8)
    with pytest.raises(workouts.Refused):
        workouts.choose_weight(u, a.pk, "5 kg dumbbell")
    assert list(a.sets.values_list("status", "actual", "load")) == [("completed", 8, "8 kg dumbbell"), ("skipped", None, "")]
    workouts.undo_last(u, a.pk)
    assert full_body_left(u) == 0 and a.sets.filter(status="completed").count() == 1
    for url in (reverse("workouts:attempt", args=[a.pk]), reverse("workouts:recap", args=[a.session_id])):
        assert c.get(url, follow=True).status_code == 200
    other = SessionExercise.objects.filter(session=a.session).exclude(exercise__slug__in=cat.FULL_BODY).first()
    workouts.log_set(u, other.sets.first().pk, actual=5)  # the pull-up part goes on
    workouts.finish(u, a.session_id, "easy")
    a.session.refresh_from_db()
    assert a.session.status == "partial" and offer(u) is None


@pytest.mark.django_db
def test_progress_import_rollback_and_swaps_are_refused(lifter, clock, client_for, settings):
    u, c = lifter, client_for(lifter)
    train(u, clock)
    s, data, full = offer(u), revision(u), planner.latest_version(u)
    audit = exchange.create_audit(u, data, "x.json")[0]
    settings.P12_FULL_BODY = False
    assert offer(u) is None  # even before the plan itself was taken back
    n = PlanVersion.objects.filter(user=u).count()
    with pytest.raises(adjust.Stale):
        adjust.decide(u, s["key"], accept=True)
    planner.withdraw_full_body(u)
    assert PlanVersion.objects.filter(user=u).count() == n + 1  # only the return to pull-ups
    assert not exchange.apply_audit(u, audit.token)[0]
    data["base_plan_version"] = planner.latest_version(u).number
    errors = exchange.validate(u, data)[0]
    assert errors and any("isn't available yet" in e for e in errors)
    assert c.post(reverse("data:rollback", args=[full.number])).status_code == 400
    squat = SessionExercise.objects.filter(session__user=u, session__status="planned", exercise__slug="squat").first()
    due(squat.session)
    workouts.start(u, squat.session_id)
    for link in squat.exercise.approved_alternatives():
        if link.alternative.slug in cat.FULL_BODY:
            assert "isn't available" in safety.swap_error(squat, link.alternative)
            with pytest.raises(workouts.Refused):
                workouts.swap(u, squat.pk, link.alternative)
            assert c.post(reverse("workouts:swap", args=[squat.pk]), {"alternative": link.alternative.pk}).status_code == 400
    assert not set(slugs(planner.latest_version(u).template)) & cat.FULL_BODY and full_body_left(u) == 0


# ---- a bench press needs a bench ---------------------------------------------------------------------------------------------

@pytest.mark.django_db
def test_a_pair_without_a_bench_never_becomes_a_bench_press(lifter, clock, client_for):
    """Every way an exercise reaches a member: build, schedule, resolve, import, rollback, swap (service, page) and AI draft."""
    from coach import proposals
    u, c, bench = lifter, client_for(lifter), Exercise.objects.get(slug="dumbbell-bench-press")
    assert not bench.usable_with(u.profile.has) and not engine.usable(bench.slug, engine.inputs(u.profile))
    assert bench.slug not in slugs(planner.latest_version(u).template)
    library = {e.slug: e for e in Exercise.objects.prefetch_related("alternative_links__alternative")}
    assert planner.resolve_exercise(bench.slug, u.profile, library) not in (None, bench)  # its floor version instead
    choose(u, {**GEAR, "bench": True})
    with_bench = planner.latest_version(u)
    assert bench.slug in slugs(with_bench.template) and planner.resolve_exercise(bench.slug, u.profile, library) == bench
    choose(u)  # the bench is gone again
    scheduled = SessionExercise.objects.filter(session__user=u, exercise=bench)
    assert not scheduled.exists()
    planner.regenerate(u, planner.new_version(u, with_bench.template, "adjust", clock.day), clock.day)  # a plan that still names it
    assert not scheduled.exists()
    choose(u)
    data = {**revision(u), "template": with_bench.template}
    applied = exchange.create_audit(u, data, "x.json")
    if applied[0]:
        exchange.apply_audit(u, applied[0].token)
    c.post(reverse("data:rollback", args=[with_bench.number]))
    assert not scheduled.exists()
    choose(u)
    press = SessionExercise.objects.filter(session__user=u, exercise__slug="dumbbell-floor-press", session__status="planned").first()
    # no exercise lists the bench press as an alternative today; link one, so only the equipment rule stands in the way
    ExerciseAlternative.objects.create(exercise=press.exercise, alternative=bench)
    with pytest.raises(proposals.Invalid):
        proposals.validate(u, {"plan_version": planner.latest_version(u).number, "rationale": "x", "operations": [
            {"op": "swap", "session_id": press.session_id, "exercise": "dumbbell-floor-press", "alternative": bench.slug}]})
    due(press.session)
    workouts.start(u, press.session_id)
    with pytest.raises(workouts.Refused, match="equipment"):
        workouts.swap(u, press.pk, bench)
    assert bench.name not in c.get(reverse("workouts:swap", args=[press.pk])).content.decode()
    assert c.post(reverse("workouts:swap", args=[press.pk]), {"alternative": bench.pk}).status_code == 400
    assert not scheduled.exists()
