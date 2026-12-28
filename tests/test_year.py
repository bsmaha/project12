"""Your year: the plan played forward as an estimate. Read-only, and by the engine's own rules. Synthetic data only."""
import datetime as dt

import pytest
from django.urls import reverse
from django.utils import timezone

from conftest import make_user
from training import engine, planner, year
from training import stages as S
from training.models import PlanVersion, PullupTest, ScheduledSession, SessionExercise, SetResult
from wellness import services as wellness

pytestmark = pytest.mark.django_db
KIT = ["band", "high_bar", "low_bar", "step"]
GEAR = {"unit": "kg", "pairs": [5, 8, 10], "bench": True}


@pytest.fixture(autouse=True)
def stages_on(settings):
    settings.P12_ACTIVE_STAGES = "1,2,3,4,5"


def member(email="y@example.com", full_body=False, **kw):
    u = make_user(email, **{"equipment": KIT, "session_minutes": 15, "strength_days": "mon,wed,fri", "goal_pullups": 12, **kw})
    if full_body:
        wellness.set_enabled(u, ["strength"])
        u.profile.training_focus, u.profile.strength_gear = "full_body", GEAR
        u.profile.save()
    planner.start_plan(u, u.profile.today())
    return u


def stored(u):
    return [list(m.objects.filter(**{f: u}).order_by("pk").values()) for m, f in (
        (PlanVersion, "user"), (ScheduledSession, "user"), (SessionExercise, "session__user"), (SetResult, "attempt__session__user"),
        (PullupTest, "user"))]


@pytest.mark.parametrize("days", ["mon,wed,fri", "tue,sat"])
@pytest.mark.parametrize("minutes", [10, 15, 20])
@pytest.mark.parametrize("full_body", [False, True])
def test_the_first_weeks_are_the_sessions_really_planned(catalog, settings, full_body, minutes, days):
    """Up to the first step up, the estimate and the calendar are the same workouts on the same days."""
    settings.P12_FULL_BODY = True
    u = member(full_body=full_body, session_minutes=minutes, strength_days=days)
    f = year._Forecast(u, u.profile.today())
    planned = list(ScheduledSession.objects.filter(user=u, kind="strength").order_by("date"))
    assert len(planned) >= 8
    for s in planned:
        title, items = f.session(s.date)
        assert title == s.title
        assert [(i["exercise"], i["sets"], i["target"]) for i in items] == list(
            s.attempts.order_by("order").values_list("exercise__slug", "sets_planned", "target"))
        f.seq += 1


def test_a_whole_year_from_zero_in_stage_order_and_nothing_written(catalog):
    u = member()
    before = stored(u)
    y = year.outlook(u)
    assert stored(u) == before
    assert len(y["months"]) == 13 or u.profile.today().day > 25  # a month that ends before a training day is left out
    assert [s["n"] for s in y["stages"]] == [1, 2, 3, 4, 5, None] and not y["held"]
    assert [s["left"] for s in y["stages"]] == sorted(s["left"] for s in y["stages"])
    assert [c["count"] for m in y["months"] for c in m["checks"]] == [1, 3, 6, 12] and y["goal_when"]
    new = [x for m in y["months"] for x in m["new"]]
    assert len(new) == len(set(new)) and {"Foot-assisted pull-up", "Strict pull-up", "Push-up"} <= set(new)
    assert all(m["week"] and m["main"] for m in y["months"])
    assert all(c["when"].split(" ")[-1].split("-")[-1] in m["label"] for m in y["months"] for c in m["checks"])  # "Late May"


def test_no_stage_sooner_than_the_rules_allow(catalog):
    f = year._Forecast(member(), timezone.now().date())
    day, at = f.start, []
    while not f.goal_day:
        if planner.slot_kind(f.profile, day) == "strength":
            at.append(f.stage)
            f.train(day, f.session(day)[1])
        day += dt.timedelta(days=1)
    assert at == sorted(at)
    assert all(at.count(n) >= S.stage(n)["exit"]["sessions"] for n in (1, 2, 3, 4))


def test_an_ambitious_goal_is_not_rushed(catalog):
    a, b = (year.outlook(member(f"g{g}@example.com", goal_pullups=g)) for g in (12, 40))
    assert [s.get("when") for s in a["stages"][:5]] == [s.get("when") for s in b["stages"][:5]]
    assert a["goal_when"] and not b["goal_when"]


@pytest.mark.parametrize("kw, why", [({"equipment": ["band", "low_bar"]}, "Needs"), ({"gentle_start": True}, "safety answers")])
def test_a_closed_stage_gets_no_date(catalog, kw, why):
    y = year.outlook(member(**kw))
    assert why in " ".join(y["held"]) and y["next_stage"] == 2 and not y["goal_when"]
    assert [s["n"] for s in y["stages"] if s.get("later")] == [2, 3, 4, 5]
    assert {s for m in y["months"] for s in m["stages"]} == {"Stage 1 · Foundations"}


def test_a_stage_the_server_does_not_offer_gets_no_date(catalog, settings):
    settings.P12_ACTIVE_STAGES = "1"
    assert year.outlook(member())["next_stage"] == 2


def test_good_results_bring_the_dates_closer(catalog):
    u = member()
    today = u.profile.today()
    f = year._Forecast(u, today)
    s = ScheduledSession.objects.filter(user=u, kind="strength", seq=0).get()
    now = timezone.now()
    ScheduledSession.objects.filter(pk=s.pk).update(status="completed", started_at=now, finished_at=now, difficulty="easy", date=today)
    for a in s.attempts.all():
        a.sets.update(status="completed", actual=a.target, logged_at=now)
    g = year._Forecast(u, today)
    row = next(k for k in g.credit if k[0] == "low-bar-row")
    assert (f.credit[row], g.credit[row], f.done, g.done) == (0, year.PACE, 0, 1)
    assert g.start == today + dt.timedelta(days=1)  # today is done: not trained twice


def test_reaching_the_goal_turns_into_keeping_it(catalog):
    y = year.outlook(member(current_pullups=8, goal_pullups=8))
    assert y["maintaining"] and {s for m in y["months"] for s in m["stages"]} == {"Keeping your goal"}
    assert len({m["main"][0]["text"] for m in y["months"]}) == 1


def test_no_weight_is_ever_promised(catalog, settings):
    settings.P12_FULL_BODY = True
    y = year.outlook(member(full_body=True))
    rows = [r for m in y["months"] for w in m["week"] for r in w["rows"]]
    assert any(r.startswith("Goblet squat") and r.endswith("6–12") for r in rows) and not any("kg" in r for r in rows)


def test_photos_and_measurements_follow_the_members_own_repeats(catalog, client_for):
    from measurements.models import Cadence
    from photos.models import PhotoSchedule
    u = member()
    assert not any(m["check_ins"] for m in year.outlook(u)["months"])  # both off
    wellness.set_enabled(u, ["measurements", "photos"])
    y = year.outlook(u)
    assert y["unset"] == ["measurements", "photos"]
    assert all(c["days"].startswith("Sun") for m in y["months"] for c in m["check_ins"])
    assert reverse("photos:schedule") in client_for(u).get(reverse("year")).content.decode()
    today = u.profile.today()
    PhotoSchedule.objects.create(user=u, weeks=4, start=today - dt.timedelta(weeks=3))
    Cadence.objects.create(user=u, title="Waist", group="body", every=1, unit="weeks", start=today)
    y = year.outlook(u)
    first = today + dt.timedelta(weeks=1)
    found, unset = year._check_ins(u, today, today + dt.timedelta(days=60))
    assert not y["unset"] and not unset and found["Progress photos"][0] == first and found["Measurements"][0] == today


def test_the_page(catalog, client_for):
    u = member()
    c = client_for(u)
    assert reverse("year") in c.get(reverse("plan")).content.decode()
    before = stored(u)
    page = c.get(reverse("year")).content.decode()
    assert "Your year" in page and "estimates, not deadlines" in page and "No exercise professional has reviewed" in page
    planner.pause(u, "pain")
    paused = stored(u)
    assert "Your plan is paused" in c.get(reverse("year")).content.decode()
    assert stored(u) == paused and before[0] == paused[0]
    assert client_for(make_user("new@example.com")).get(reverse("year")).status_code == 302  # no plan yet: onboarding first
    assert engine.stage_status(u)["decision"] == "paused"
