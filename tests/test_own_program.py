"""A member's own program from a file (#66, docs/OWN-PROGRAM.md). Synthetic data only."""
import copy
import datetime as dt
import json

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from conftest import make_user
from training import adjust, engine, planner, programs, workouts, year
from training import program_file as F
from training.models import PlanVersion, Program, ScheduledSession, SetResult

from .test_engine import Clock, Member

GEAR = {"unit": "kg", "pairs": [5, 8], "singles": [], "kettlebells": [], "bench": False}
ANSWERS = {"goal": "Synthetic goal", "sex": "", "age": "", "experience": "new", "days": ["mon", "wed", "fri"], "minutes": 20,
           "equipment": ["band", "low_bar"], "gear": GEAR, "notes": ""}
DAY = dt.timedelta(days=1)


def ex(id, sets=2, n=8, progress="add_reps", up_to=12, rest=60):
    unit = "seconds" if id in ("plank", "side-plank") else "reps"
    return {"id": id, "sets": sets, unit: n, "progress": progress, **({} if progress == "hold" else {"up_to": up_to}), "rest_seconds": rest}


def stage(name, *workouts, weeks=4, done=("wall-push-up", 2, 12)):
    out = {"name": name, "purpose": f"{name} purpose", "weeks": weeks,
           "workouts": [{"day": d, "title": f"{name} {d}", "exercises": list(x)} for d, *x in workouts]}
    if done:
        out["move_on_when"] = {"exercise": done[0], "sets": done[1], "reps": done[2]}
    return out


def file(**kw):
    """Three stages. Monday and Wednesday share the wall push-up and band row numbers under different rules."""
    a = ("mon", ex("wall-push-up"), ex("band-row", progress="add_sets"), ex("goblet-squat"))
    b = ("wed", ex("wall-push-up"), ex("band-row"), ex("plank", n=15, progress="add_time", up_to=30))
    c = ("fri", ex("squat"), ex("band-row", n=10, progress="hold"))
    return {"format": F.FORMAT, "name": "Test Year", "summary": "Synthetic", "minutes": 20, "stages": [
        stage("Base", a, b, c, weeks=8), stage("Build", a, b, c, weeks=26), stage("Keep", a, b, c, weeks=18, done=None)], **kw}


@pytest.fixture(autouse=True)
def on(settings):
    settings.P12_OWN_PROGRAM = settings.P12_FULL_BODY = True
    settings.P12_ACTIVE_STAGES = "1,2,3,4,5"


@pytest.fixture
def clock(monkeypatch):
    c = Clock(dt.date(2027, 1, 4))  # a Monday
    monkeypatch.setattr(timezone, "now", c.now)
    return c


@pytest.fixture
def member(catalog, clock):
    u = make_user(equipment=["band", "low_bar"], session_minutes=15, strength_days="tue,thu")
    planner.start_plan(u, clock.day)
    return u


def load(u, data=None, answers=ANSWERS):
    if answers:
        programs.save_answers(u, answers)
    errors = programs.save_file(u, json.dumps(data or file()))
    assert errors == []
    return programs.draft(u)


def begin(u, data=None, day=None, answers=ANSWERS):
    d = load(u, data, answers)
    return programs.approve(u, programs.token(d), day or u.profile.today())


def problems(u, data, answers=ANSWERS):
    return " ".join(programs.check(u, data, answers)[0])


def state(u):
    """Everything a refused file must leave alone."""
    u.profile.refresh_from_db()
    return (list(PlanVersion.objects.filter(user=u).values_list("pk", "template")),
            list(ScheduledSession.objects.filter(user=u).order_by("pk").values_list("pk", "date", "status", "title")),
            [u.profile.strength_days, u.profile.session_minutes, u.profile.training_focus, u.profile.equipment, u.profile.strength_gear],
            list(Program.objects.filter(user=u).values_list("pk", "status", "data")))


# ---- the file --------------------------------------------------------------------------------------------------------

def test_an_answer_is_read_with_the_text_around_it():
    raw = json.dumps(file())
    for text in (raw, "\ufeff" + raw, f"Here it is:\n```json\n{raw}\n```\nGood luck!"):
        assert F.parse(text)["name"] == "Test Year"
    for bad in ("", "no json here", raw[:200], "[1, 2]", raw.replace('"weeks": 8', '"weeks": NaN'), b"\xff\xfe\x00", raw + " " * F.MAX_BYTES, '{"a":' * 5000 + "}" * 5000):
        with pytest.raises(F.Unreadable):
            F.parse(bad)


@pytest.mark.django_db
@pytest.mark.parametrize("change, said", [
    (lambda d: d.update(format="project12.program.v9"), "format"),
    (lambda d: d.update(extra=1), "extra"),
    (lambda d: d.update(minutes=500), "minutes"),
    (lambda d: d.update(stages=[]), "stages"),
    (lambda d: d["stages"][0].update(weeks=53), "weeks"),
    (lambda d: d["stages"][0].pop("move_on_when"), "move_on_when"),
    (lambda d: d["stages"][0]["workouts"][0].update(day="wed"), "same day"),
    (lambda d: d["stages"][0]["workouts"][0]["exercises"][0].update(id="bench-press"), "bench-press"),
    (lambda d: d["stages"][0]["workouts"][0]["exercises"][0].update(sets=11), "sets"),
    (lambda d: d["stages"][0]["workouts"][0]["exercises"][0].update(reps=True), "reps"),
    (lambda d: d["stages"][0]["workouts"][0]["exercises"][0].update(up_to=500), "up_to"),
    (lambda d: d["stages"][0]["workouts"][0]["exercises"][0].update(rest_seconds=1), "rest_seconds"),
    (lambda d: d["stages"][0]["workouts"][0]["exercises"][0].update(weight="50 kg"), "weight"),
    (lambda d: d["stages"][0]["workouts"][0]["exercises"].append(ex("pull-up", n=3, up_to=5)), "pull-up"),  # no bar
    (lambda d: d["stages"][0]["workouts"][0]["exercises"].extend([ex("squat", 10, 99, up_to=99, rest=600), ex("glute-bridge", 10, 99, up_to=99, rest=600)]), "can't be longer than 240"),
    (lambda d: d["stages"][0]["workouts"][0]["exercises"].append(ex("wall-push-up")), "twice"),
    (lambda d: d.update(name="<script>alert(1)</script>"), "HTML"),
])
def test_a_wrong_file_says_where_and_changes_nothing(member, change, said):
    programs.save_answers(member, ANSWERS)
    data, before = file(), state(member)
    change(data)
    errors = programs.save_file(member, json.dumps(data))
    assert errors and said in " ".join(errors), errors
    assert all(e.split(":")[0] for e in errors) and said in F.fix_message(errors)
    assert state(member) == before


def hard():
    """Six days a week, more than an hour, volumes far above the Project12 plan's."""
    big = [ex("squat", 5, 20, up_to=50, rest=120), ex("wall-push-up", 5, 30, "add_sets", 40, 90), ex("band-row", 5, 20, up_to=30, rest=90),
           ex("glute-bridge", 4, 20, up_to=30, rest=90), ex("plank", 4, 90, "add_time", 180, 60)]
    six = [(d, *big) for d in ("mon", "tue", "wed", "thu", "fri", "sat")]
    return file(minutes=75, stages=[stage("Four", *six[:4], weeks=2, done=("squat", 5, 22)), stage("Six", *six, weeks=50, done=None)])


@pytest.mark.django_db
def test_how_much_is_the_members_own_choice(member, clock):
    """Time, days and volume are notes, never a refusal (Bohdan, 2026-12-29)."""
    errors, notes, data = programs.check(member, hard(), ANSWERS)
    assert errors == [] and data
    text = " ".join(notes)
    assert "Stage 1 takes longer than your 20 minutes: Monday " in text and "in stage 2" in text
    assert "180 seconds of warm-up" in F.shorter_message(notes) and F.shorter_message([]) == []
    begin(member, hard())
    m, trained = Member(member, clock), []
    for _ in range(21):
        s = m.train()
        if s:
            trained.append(s)
            assert s.attempts.count() == 5 and s.minutes >= 60
        for _ in range(12):
            found = adjust.suggestions(member)
            if not found:
                break
            adjust.decide(member, found[0]["key"], accept=True)
        clock.day += DAY
    member.profile.refresh_from_db()
    assert planner.latest_version(member).stage == 2 and member.profile.strength_days == "mon,tue,wed,thu,fri,sat"
    assert {s.date.weekday() for s in trained} == {0, 1, 2, 3, 4, 5}
    squat = next(i for i in planner.latest_version(member).template["strength"][0]["items"] if i["exercise"] == "squat")
    assert squat["target"] > 20
    assert year.outlook(member)["months"]


@pytest.mark.django_db
def test_big_volumes_can_be_done_indoors_and_swapped(member, clock):
    from training import indoor, safety
    begin(member, hard())
    member.profile.indoor_equipment = ["band"]
    member.profile.save()
    s = ScheduledSession.objects.get(user=member, date=clock.day)
    new = indoor.build(s, member.profile, "indoor")
    assert not new["missing"] and [i["target"] for i in new["items"]] == [20, 30, 20, 20, 90]
    a = s.attempts.select_related("exercise").get(exercise__slug="wall-push-up")
    assert all(safety.swap_error(a, x.alternative) is None for x in a.exercise.approved_alternatives())


@pytest.mark.django_db
def test_every_day_and_pull_ups_never_logged_are_only_notes(member, clock):
    member.profile.pullups_known = False
    data = file(stages=[stage("Daily", *[(d, ex("pull-up", 3, 8, up_to=12), ex("squat")) for d in F.DAYS], weeks=52, done=None)])
    answers = {**ANSWERS, "equipment": ["high_bar"], "days": list(F.DAYS)}
    errors, notes, _ = programs.check(member, data, answers)
    assert errors == [] and any("no rest day" in n for n in notes) and any("haven't told us" in n for n in notes)
    begin(member, data, answers=answers)
    assert year.outlook(member)["months"] and Member(member, clock, capacity=20).train().attempts.count() == 2


@pytest.mark.django_db
def test_safety_answers_and_equipment_cannot_be_talked_around(member):
    data = file()
    data["stages"][1]["workouts"][0]["exercises"].append(ex("scapular-pull", n=5, up_to=8))
    ok = {**ANSWERS, "equipment": ["band", "high_bar"]}
    assert problems(member, data, ok) == ""
    member.profile.gentle_start = True
    assert "scapular-pull" in problems(member, data, ok)
    member.profile.gentle_start = False
    assert "scapular-pull" in problems(member, data)  # no bar
    assert "goblet-squat" in problems(member, file(), {**ANSWERS, "gear": {}})  # no weight listed


@pytest.mark.django_db
def test_the_prompt_holds_the_rules_and_only_what_was_answered(member):
    member.profile.gentle_start = True
    text = programs.prompt_for(member, {**ANSWERS, "notes": "Synthetic note", "minutes": 15})
    assert "Synthetic goal" in text and "Synthetic note" in text and F.FORMAT in text and "wall-push-up" in text
    assert member.email not in text and "Test" not in text.split("Example program")[0]
    assert "scapular-pull" not in text and "low-bar-row" in text
    start = text.index("{", text.index(F.FORMAT) - 20)
    example, _ = json.JSONDecoder().raw_decode(text[start:])
    assert programs.check(member, example, {**ANSWERS, "minutes": 15})[0] == []  # the example passes its own check


@pytest.mark.django_db
@pytest.mark.parametrize("minutes", F.MINUTES)
def test_the_example_always_passes(member, minutes):
    for kit, gentle, days in ((["band"], True, ["mon", "thu"]), ([], False, ["tue", "sat"]), (["high_bar", "rings", "step"], False, ["mon", "wed", "fri"])):
        member.profile.gentle_start = gentle
        a = {**ANSWERS, "equipment": kit, "days": days, "minutes": minutes, "gear": {}}
        example = F.example(engine.inputs(programs.as_trained(member.profile, a)), days, minutes)
        assert programs.check(member, example, a)[0] == []


# ---- starting --------------------------------------------------------------------------------------------------------

@pytest.mark.django_db
def test_loading_and_previewing_change_nothing_but_the_draft(member, client_for):
    before = state(member)
    load(member)
    page = client_for(member).get(reverse("own_program_preview"))
    html = page.content.decode()
    assert page.status_code == 200 and all(t in html for t in ("Test Year", "Base", "Build", "Keep", "reviewed by nobody", "about 52 weeks"))
    after = state(member)
    assert after[:3] == before[:3] and [x[1] for x in after[3]] == ["draft"]


@pytest.mark.django_db
def test_approving_starts_it_once_and_keeps_the_past(member, clock):
    clock.day += DAY
    done = Member(member, clock).train()
    clock.day += DAY  # Wednesday
    d = load(member)
    seen = programs.token(d)
    p = programs.approve(member, seen, clock.day)
    versions = PlanVersion.objects.filter(user=member).count()
    assert programs.approve(member, seen, clock.day).pk == p.pk and PlanVersion.objects.filter(user=member).count() == versions
    done.refresh_from_db()
    assert done.status == "completed" and done.plan_version.number == 1
    v = planner.latest_version(member)
    assert (v.source, v.stage, engine.own_program(v.template)["name"]) == ("program", 1, "Test Year")
    planner.ensure_horizon(member)
    found = {s.date: s.title for s in ScheduledSession.objects.filter(user=member, date__gte=clock.day, kind="strength", status="planned")}
    assert found[clock.day] == "Base wed" and found[clock.day + 2 * DAY] == "Base fri" and found[clock.day + 5 * DAY] == "Base mon"
    assert member.profile.strength_days == "mon,wed,fri" and member.profile.session_minutes == 20


@pytest.mark.django_db
def test_a_later_start_leaves_the_days_before_it(member, clock):
    before = {s.date: s.pk for s in ScheduledSession.objects.filter(user=member, date__lt=clock.day + 7 * DAY)}
    begin(member, day=clock.day + 7 * DAY)
    planner.ensure_horizon(member)
    assert {s.date: s.pk for s in ScheduledSession.objects.filter(user=member, date__lt=clock.day + 7 * DAY)} == before
    first = ScheduledSession.objects.filter(user=member, date__gte=clock.day + 7 * DAY, kind="strength").order_by("date").first()
    assert first.title == "Base mon" and first.date == clock.day + 7 * DAY
    assert engine.stage_status(member, clock.day)["decision"] == "scheduled" and adjust.suggestions(member) == []
    clock.day += DAY
    assert Member(member, clock).train().plan_version.number == 1


@pytest.mark.django_db
def test_refusals(member, clock):
    d = load(member)
    seen, before = programs.token(d), state(member)
    for day in (clock.day - DAY, clock.day + 29 * DAY):
        with pytest.raises(programs.Refused, match="start date"):
            programs.approve(member, seen, day)
    with pytest.raises(programs.Refused, match="changed since"):
        programs.approve(member, "old", clock.day)
    member.profile.refresh_from_db()
    assert state(member) == before


@pytest.mark.django_db
def test_a_program_can_be_approved_while_paused_and_nothing_starts(member, clock, client_for):
    planner.pause(member, "unwell")
    d = load(member)
    c = client_for(member)
    assert c.get(reverse("own_program_preview")).context["paused"]
    c.post(reverse("own_program_start"), {"seen": programs.token(d), "start_date": clock.day.isoformat()})
    member.profile.refresh_from_db()
    assert programs.current(member).pk == d.pk and member.profile.paused_at
    ahead = list(planner.future_unstarted(member, clock.day).filter(kind="strength").order_by("date").values_list("pk", "title"))
    assert ahead and ahead[0][1].startswith("Base")
    s = ScheduledSession.objects.get(pk=ahead[0][0])
    clock.day = s.date
    with pytest.raises(workouts.Refused, match="paused"):
        workouts.start(member, s.pk)
    planner.resume(member)
    workouts.start(member, s.pk)
    s.refresh_from_db()
    assert s.started_at


@pytest.mark.django_db
def test_a_failure_halfway_leaves_everything_as_it_was(member, clock, monkeypatch):
    d = load(member)
    seen, before = programs.token(d), state(member)
    monkeypatch.setattr(planner, "regenerate", lambda *a, **k: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        programs.approve(member, seen, clock.day)
    assert state(member) == before


# ---- a year in it ----------------------------------------------------------------------------------------------------

@pytest.mark.django_db
def test_a_steady_member_goes_through_every_stage(member, clock):
    begin(member)
    m, reached = Member(member, clock, capacity=0), []
    for _ in range(500):
        s = m.train()
        if s:
            planned = s.attempts.count()
            assert planned and engine.fullest(engine_day(member, s)) <= 20 * 60 * engine.OWN_TIME
        for _ in range(12):
            found = adjust.suggestions(member)
            if not found:
                break
            history = list(SetResult.objects.filter(attempt__session__user=member, status="completed").order_by("pk").values_list("pk", "target", "actual"))
            adjust.decide(member, found[0]["key"], accept=True)
            assert list(SetResult.objects.filter(attempt__session__user=member, status="completed").order_by("pk").values_list("pk", "target", "actual")) == history
        at = planner.latest_version(member).stage
        if not reached or reached[-1][0] != at:
            reached.append((at, clock.day))
        for d in planner.latest_version(member).template["strength"]:
            for i in d["items"]:
                top = {"wall-push-up": 12, "goblet-squat": 12, "squat": 12, "plank": 30, "band-row": 12}[i["exercise"]]
                assert int(i["target"]) <= top
        if engine.stage_status(member, clock.day)["decision"] == "program_end":
            break
        clock.day += DAY
    assert [n for n, _ in reached] == [1, 2, 3], reached
    assert reached[1][1] - reached[0][1] >= dt.timedelta(weeks=5)
    assert reached[2][1] - reached[1][1] >= dt.timedelta(weeks=19)
    assert engine.stage_status(member, clock.day)["decision"] == "program_end"


def engine_day(user, session):
    """The template items of the day the session came from."""
    return next(d["items"] for d in session.plan_version.template["strength"] if d["day"] == planner.WEEKDAY_CODES[session.date.weekday()])


@pytest.mark.django_db
def test_each_day_follows_its_own_rule(member, clock):
    """Monday's band row adds a set after 12, Wednesday's stops there, Friday's never moves."""
    begin(member)
    m = Member(member, clock)
    for _ in range(80):
        m.train()
        for _ in range(12):
            found = [s for s in adjust.suggestions(member) if s["kind"] != "stage_up"]
            if not found:
                break
            adjust.decide(member, found[0]["key"], accept=True)
        clock.day += DAY
    rows = {d["day"]: (int(i["sets"]), int(i["target"])) for d in planner.latest_version(member).template["strength"] for i in d["items"]
            if i["exercise"] == "band-row"}
    assert rows["mon"][0] > 2 and rows["wed"] == (2, 12) and rows["fri"] == (2, 10)


@pytest.mark.django_db
def test_nothing_moves_without_a_yes_and_pain_holds_it(member, clock):
    begin(member)
    m = Member(member, clock)
    for _ in range(12):
        s = m.train() or None
        clock.day += DAY
    assert planner.latest_version(member).number == 2 and adjust.suggestions(member)
    last = ScheduledSession.objects.filter(user=member, started_at__isnull=False).order_by("-date").first()
    last.discomfort = "stopped"
    last.save()
    assert [x for x in adjust.suggestions(member) if x["kind"] in ("progress", "stage_up", "load")] == []
    assert s is None or s.pk


@pytest.mark.django_db
def test_changed_equipment_keeps_the_program_and_its_progress(member, clock):
    begin(member)
    m = Member(member, clock)
    for _ in range(9):
        m.train()
        m.accept_all()
        clock.day += DAY
    old = {(d["day"], i["exercise"]): int(i["target"]) for d in planner.latest_version(member).template["strength"] for i in d["items"]}
    member.profile.equipment = ["low_bar"]
    member.profile.strength_gear = {}
    member.profile.save()
    v = planner.revise_from_settings(member)
    now = {(d["day"], i["exercise"]): int(i["target"]) for d in v.template["strength"] for i in d["items"]}
    assert engine.own_program(v.template) and not {"band-row", "goblet-squat"} & {x for _, x in now}
    assert now[("mon", "wall-push-up")] == old[("mon", "wall-push-up")] > 8


@pytest.mark.django_db
def test_leaving_goes_back_to_the_plan_and_days_before(member, clock):
    begin(member)
    clock.day += 2 * DAY
    done = Member(member, clock).train()
    programs.leave(member)
    member.profile.refresh_from_db()
    assert (member.profile.strength_days, member.profile.session_minutes, member.profile.training_focus) == ("tue,thu", 15, "pullups")
    v = planner.latest_version(member)
    assert engine.own_program(v.template) is None and v.template["meta"]["stage"] == 1
    done.refresh_from_db()
    assert done.status == "completed" and programs.current(member) is None and programs.leave(member) is None
    planner.ensure_horizon(member)
    ahead = ScheduledSession.objects.filter(user=member, date__gt=clock.day, kind="strength", status="planned")
    assert ahead.exists() and {s.date.weekday() for s in ahead} == {1, 3}


@pytest.mark.django_db
def test_a_new_program_takes_the_place_of_the_old_one(member, clock):
    begin(member)
    second = begin(member, file(name="Second Year"))
    assert [p.status for p in Program.objects.filter(user=member)] == ["active", "ended"] and second.previous["strength_days"] == "tue,thu"
    programs.leave(member)
    member.profile.refresh_from_db()
    assert member.profile.strength_days == "tue,thu"


@pytest.mark.django_db
def test_the_year_page_shows_the_program(member, clock, client_for):
    begin(member)
    y = year.outlook(member)
    assert [s["name"] for s in y["stages"]] == ["Base", "Build", "Keep"] and y["program"] == "Test Year" and len(y["months"]) >= 12
    c = client_for(member)
    for name in ("year", "plan", "today", "progress", "profile", "own_program", "own_program_leave", "settings_full_body"):
        r = c.get(reverse(name))
        assert r.status_code == 200, name
    assert "Test Year" in c.get(reverse("plan")).content.decode() or "Your program" in c.get(reverse("plan")).content.decode()


# ---- pages, switch, privacy ------------------------------------------------------------------------------------------

def form(**kw):
    return {"goal": "Synthetic goal", "experience": "new", "days": ["mon", "wed", "fri"], "minutes": "20", "equipment": ["band", "low_bar"],
            "unit": "kg", "pairs": "5 8", "singles": "", "kettlebells": "", "age": "", "sex": "", "notes": "", **kw}


@pytest.mark.django_db
def test_from_questions_to_a_started_program(member, clock, client_for):
    c = client_for(member)
    assert reverse("own_program") in c.get(reverse("plan")).content.decode()
    bad = c.post(reverse("own_program_questions"), form(goal="", days=[], pairs="heavy"))
    assert bad.status_code == 200 and bad.content.decode().count('role="alert"') >= 2 and not Program.objects.exists()
    assert c.post(reverse("own_program_questions"), form()).url == reverse("own_program")
    home = c.get(reverse("own_program")).content.decode()
    assert "Copy the prompt" in home and F.FORMAT in home
    wrong = c.post(reverse("own_program_load"), {"text": json.dumps(file(minutes=600))})
    assert wrong.status_code == 400 and "Copy the message" in wrong.content.decode()
    up = SimpleUploadedFile("program.json", json.dumps(file()).encode(), content_type="application/json")
    assert c.post(reverse("own_program_load"), {"file": up, "text": ""}).url == reverse("own_program_preview")
    page = c.get(reverse("own_program_preview"))
    assert c.post(reverse("own_program_start"), {"seen": page.context["seen"], "start_date": "nonsense"}).url == reverse("own_program_preview")
    assert c.post(reverse("own_program_start"), {"seen": page.context["seen"], "start_date": clock.day.isoformat()}).url == reverse("plan")
    assert programs.current(member).data["name"] == "Test Year"
    back = c.get(reverse("own_program_file"))
    assert json.loads(back.content)["name"] == "Test Year" and "test-year.json" in back["Content-Disposition"]
    assert programs.check(member, F.parse(back.content), ANSWERS)[0] == []  # what comes out goes in again


@pytest.mark.django_db
def test_a_file_loads_without_the_questions(member, client_for):
    data = file()
    for s in data["stages"]:
        for w in s["workouts"]:
            w["exercises"] = [e for e in w["exercises"] if e["id"] != "goblet-squat"]
    r = client_for(member).post(reverse("own_program_load"), {"text": json.dumps(data)})
    assert r.url == reverse("own_program_preview"), r
    begin(member, data, answers=None)
    member.profile.refresh_from_db()
    assert member.profile.equipment == ["band", "low_bar"] and member.profile.strength_days == "mon,wed,fri"


@pytest.mark.django_db
def test_the_switch_hides_it_and_a_started_program_goes_on(member, clock, client_for, settings):
    begin(member)
    other = make_user("b@example.com")
    planner.start_plan(other, clock.day)
    settings.P12_OWN_PROGRAM = False
    c, o = client_for(member), client_for(other)
    for name in ("own_program", "own_program_questions", "own_program_preview", "own_program_format"):
        assert o.get(reverse(name)).status_code == 404
    assert o.post(reverse("own_program_load"), {"text": "{}"}).status_code == 404 and reverse("own_program") not in o.get(reverse("plan")).content.decode()
    assert c.get(reverse("own_program")).status_code == 200 and c.get(reverse("own_program_file")).status_code == 200
    assert Member(member, clock).train().title == "Base mon"
    assert c.post(reverse("own_program_leave")).url == reverse("plan") and programs.current(member) is None


@pytest.mark.django_db
def test_programs_are_private_and_never_reach_other_plans(member, clock, client_for):
    other = make_user("b@example.com")
    planner.start_plan(other, clock.day)
    before = copy.deepcopy(planner.latest_version(other).template)
    begin(member)
    assert planner.latest_version(other).template == before
    c = client_for(other)
    assert c.get(reverse("own_program_file")).status_code == 404 and c.get(reverse("own_program_leave")).status_code == 302
    assert "Test Year" not in c.get(reverse("own_program")).content.decode()
    from training.exchange import build_export
    assert build_export(member, {"plan", "notes"})["own_programs"][0]["file"]["name"] == "Test Year"
    assert "own_programs" not in build_export(other, {"plan", "notes"})
    from accounts.views import delete_user
    delete_user(member)
    assert not Program.objects.exists()


@pytest.mark.django_db
def test_names_from_a_file_are_shown_as_text(member, client_for):
    data = file(name="Strong & steady", summary="5 > 3")
    load(member, data)
    html = client_for(member).get(reverse("own_program_preview")).content.decode()
    assert "Strong &amp; steady" in html and "5 &gt; 3" in html


# ---- MA's review of PR 70 ---------------------------------------------------------------------------------------------

def one_a_week(*days):
    """A stage whose key lift, the squat at 2 × 12, is trained on the given days, and a last stage."""
    return file(stages=[stage("One", *days, weeks=4, done=("squat", 2, 12)), stage("Two", *days, weeks=48, done=None)])


def attempts(u, clock, *rows, load=""):
    """Finished squat workouts, two days apart, ending today: (sets, target, how it went)."""
    from training.models import Exercise, SessionExercise
    v = planner.latest_version(u)
    ScheduledSession.objects.filter(user=u, plan_version=v).delete()
    for n, (sets, target, how, *more) in enumerate(rows):
        day = clock.day - 2 * DAY * (len(rows) - 1 - n)
        weekday, w = more[0] if more else 0, more[1] if len(more) > 1 else load
        s = ScheduledSession.objects.create(
            user=u, plan_version=v, date=day, original_date=dt.date(2027, 1, 4) + weekday * DAY, kind="strength", title="x", week=1, day_number=1, seq=n,
            status="completed", started_at=clock.now(), finished_at=clock.now(), difficulty="hard" if how == "hard" else "easy",
            discomfort="stopped" if how == "pain" else "none", short=how == "short")
        a = SessionExercise.objects.create(session=s, order=1, exercise=Exercise.objects.get(slug="goblet-squat" if w else "squat"), sets_planned=sets, target=target)
        for i in range(sets):
            open_ = how == "incomplete" and i == sets - 1
            SetResult.objects.create(attempt=a, number=i + 1, target=target, actual=None if open_ else target - (how == "under"), load=w,
                                     status="pending" if open_ else "completed", logged_at=None if open_ else clock.now())


C, U = "comfortable", "under"


@pytest.mark.django_db
@pytest.mark.parametrize("rows, met", [
    ([(2, 12, C), (2, 12, C)], True),
    ([(2, 12, C)], False),
    ([(2, 12, C), (2, 12, C), (2, 12, "hard")], False),
    ([(2, 12, C), (2, 12, C), (2, 12, U)], False),
    ([(2, 12, C), (2, 12, C), (2, 12, "incomplete")], False),
    ([(2, 12, C), (2, 12, C), (2, 12, "pain")], False),
    ([(2, 12, C), (2, 12, "hard"), (2, 12, C)], False),
    ([(2, 12, C), (2, 12, C), (2, 14, "hard")], False),  # after a step up as well
    ([(2, 12, C), (2, 12, C), (2, 12, U), (2, 12, C)], False),
    ([(2, 12, C), (2, 12, C), (2, 12, U), (2, 12, C), (2, 12, C)], True),
    ([(2, 12, C), (2, 10, C), (2, 12, C)], False),  # the same workout went back in between
    ([(2, 12, C), (2, 12, C), (2, 10, C)], False),
    ([(2, 12, C), (2, 14, C)], True),  # a step up that went well
    ([(2, 12, C, 0), (2, 8, C, 2), (2, 12, C, 0)], True),  # Wednesday is the file's lighter day
    ([(2, 12, C, 0), (2, 8, "hard", 2), (2, 12, C, 0)], False),
    ([(2, 12, C), (2, 12, "short"), (2, 12, C)], True),
    ([(2, 12, C), (2, 12, C), *[(2, 8, C, 2)] * 15], False),  # more than four weeks ago
])
def test_moving_on_takes_two_fresh_good_workouts_in_a_row(member, clock, rows, met):
    begin(member, one_a_week(("mon", ex("squat")), ("wed", ex("squat", up_to=9))))
    clock.day += 60 * DAY
    attempts(member, clock, *rows)
    v = planner.latest_version(member)
    assert programs._move_on(member, [v], {"exercise": "squat", "sets": 2, "reps": 12}, clock.day)[0] == ("met" if met else "not_yet")


@pytest.mark.django_db
@pytest.mark.parametrize("last, met", [(C, True), ("hard", False)])
def test_a_heavier_weight_after_the_mark_keeps_it_reached(member, clock, last, met):
    begin(member, file(stages=[stage("One", ("mon", ex("goblet-squat", progress="add_weight")), done=("goblet-squat", 2, 12)), stage("Two", ("mon", ex("squat")), weeks=40, done=None)]))
    clock.day += 60 * DAY
    eight, five = "8 kg dumbbell", "5 kg dumbbell"
    attempts(member, clock, (2, 12, C, 0, five), (2, 12, C, 0, five), (2, 8, last, 0, eight))
    v, done = planner.latest_version(member), {"exercise": "goblet-squat", "sets": 2, "reps": 12}
    assert (programs._move_on(member, [v], done, clock.day)[0] == "met") is met
    attempts(member, clock, (2, 8, C, 0, eight), (2, 8, C, 0, eight))  # heavy from the start, but never at the mark
    assert programs._move_on(member, [v], done, clock.day)[0] == "not_yet"


@pytest.mark.django_db
def test_a_stage_closed_after_the_import_is_not_prescribed(member, clock, settings):
    from training.catalog import EXERCISES
    late = next(e["slug"] for e in EXERCISES if e["stage"] > 1 and e.get("unit", "reps") == "reps" and not e.get("overhead")
                and engine.usable(e["slug"], engine.inputs(programs.as_trained(member.profile, ANSWERS))))
    data = file(stages=[stage("One", ("mon", ex("squat"), ex("band-row")), done=("squat", 2, 12)),
                        stage("Two", ("mon", ex("squat"), ex(late, n=3, up_to=5)), weeks=20, done=("squat", 2, 12)),
                        stage("Three", ("mon", ex(late, n=3, up_to=5)), weeks=20, done=None)])
    begin(member, data)
    settings.P12_ACTIVE_STAGES = "1"
    v = planner.latest_version(member)
    for k in (1, 2):
        t = programs.template(v.template["meta"]["program"]["id"], data, k, clock.day, member.profile, v.template)
        assert all(engine.EXERCISES[i["exercise"]]["stage"] == 1 for i in engine.items_of(t))
    m = Member(member, clock)
    for _ in range(40):
        m.train()
        for s in adjust.suggestions(member):
            if s["kind"] == "stage_up" and engine.EXERCISES[late]["name"] not in s["text"]:
                pytest.fail("the change to the next stage isn't shown")
        clock.day += DAY
    planned = ScheduledSession.objects.filter(user=member, date__gte=clock.day, kind="strength")
    assert planned and all(a.exercise.stage == 1 for s in planned for a in s.attempts.select_related("exercise"))


@pytest.mark.django_db
def test_a_next_stage_with_nothing_left_stays_closed(member, clock, settings, monkeypatch):
    begin(member, file(stages=[stage("One", ("mon", ex("squat")), done=("squat", 2, 12)), stage("Two", ("mon", ex("band-row")), weeks=40, done=None)]))
    member.profile.equipment = []
    member.profile.save()
    monkeypatch.setitem(engine.ALTERNATIVES, "band-row", [])
    checks = {c["code"]: c["status"] for c in engine.stage_status(member, clock.day)["checks"]}
    assert checks["equipment"] == "blocked"


def loaded(u):
    return {d["day"]: next(i.get("load", "") for i in d["items"] if i["exercise"] == "goblet-squat") for d in planner.latest_version(u).template["strength"]}


@pytest.mark.django_db
def test_a_first_weight_never_touches_another_day(member, clock):
    """Two days with the same numbers: one has a working weight, the other none yet."""
    begin(member, file(stages=[stage("One", ("mon", ex("goblet-squat")), ("wed", ex("goblet-squat")), weeks=52, done=None)]))
    v = planner.latest_version(member)
    v.template["strength"][0]["items"][0]["load"] = "8 kg dumbbell"
    v.save()
    clock.day += 14 * DAY
    from training.models import SessionExercise
    attempts(member, clock, (2, 8, C, 0, "8 kg dumbbell"))
    SessionExercise.objects.update(load="8 kg dumbbell")
    assert [s for s in adjust.suggestions(member) if s["kind"] == "load"] == []  # Monday's weight says nothing about Wednesday
    clock.day += DAY
    s = ScheduledSession.objects.create(user=member, plan_version=v, date=clock.day, kind="strength", title="x", week=1, day_number=1, seq=9,
                                        status="completed", started_at=clock.now(), finished_at=clock.now(), difficulty="easy", discomfort="none")
    a = SessionExercise.objects.create(session=s, order=1, exercise=SessionExercise.objects.first().exercise, sets_planned=2, target=8)
    for i in (1, 2):
        SetResult.objects.create(attempt=a, number=i, target=8, actual=8, load="5 kg dumbbell", status="completed", logged_at=clock.now())
    first = next(s for s in adjust.suggestions(member) if s["kind"] == "load")
    assert "2 × 8 with 5 kg dumbbell" in first["text"]
    adjust.decide(member, first["key"], accept=True)
    assert loaded(member) == {"mon": "8 kg dumbbell", "wed": "5 kg dumbbell"}


@pytest.mark.django_db
def test_two_working_weights_step_up_apart(member, clock):
    begin(member, file(stages=[stage("One", ("mon", ex("goblet-squat")), ("wed", ex("goblet-squat")), weeks=52, done=None)]))
    v = planner.latest_version(member)
    for d, w in zip(v.template["strength"], ("8 kg dumbbell", "5 kg dumbbell"), strict=True):
        d["items"][0]["load"] = w
    v.save()
    clock.day += 14 * DAY
    attempts(member, clock, (2, 8, C, 0, "8 kg dumbbell"), (2, 8, C, 2, "5 kg dumbbell"), (2, 8, C, 0, "8 kg dumbbell"))
    ups = [s for s in adjust.suggestions(member) if s["kind"] == "progress"]
    assert len(ups) == 1 and "8 kg" in ups[0]["text"] and "8kgdumbbell" in ups[0]["key"]
    adjust.decide(member, ups[0]["key"], accept=True)
    assert [int(d["items"][0]["target"]) for d in planner.latest_version(member).template["strength"]] == [10, 8]
    assert loaded(member) == {"mon": "8 kg dumbbell", "wed": "5 kg dumbbell"}


@pytest.mark.django_db
@pytest.mark.parametrize("change", ["equipment", "gear", "safety", "days", "plan", "known", "draft"])
def test_a_change_after_the_preview_needs_a_new_look(member, clock, client_for, change):
    d = load(member)
    c = client_for(member)
    seen = c.get(reverse("own_program_preview")).context["seen"]
    p = type(member.profile).objects.get(user=member)
    if change == "equipment":
        p.equipment = ["low_bar"]
    elif change == "gear":
        p.strength_gear = {"unit": "kg", "pairs": [5], "singles": [], "kettlebells": [], "bench": False}
    elif change == "safety":
        p.gentle_start = True
    elif change == "days":
        p.strength_days = "mon,thu"
    elif change == "known":
        p.pullups_known, p.current_pullups = True, 7
    elif change == "draft":
        d.data["name"] = "Another"
        d.save()
    elif change == "plan":
        planner.regenerate(member, planner.new_version(member, planner.latest_version(member).template, "settings", clock.day, "x", stage=1), clock.day)
    p.save()
    before = state(member)
    r = c.post(reverse("own_program_start"), {"seen": seen, "start_date": clock.day.isoformat()}, follow=True)
    assert state(member) == before and programs.current(member) is None and b"changed since this preview" in r.content
    if change == "equipment":
        assert "added to your equipment: " in r.content.decode()
    if change == "gear":
        assert "your weights become: dumbbell pairs 5 8 kg. Now: dumbbell pairs 5 kg." in r.content.decode()
    c.post(reverse("own_program_start"), {"seen": r.context["seen"], "start_date": clock.day.isoformat()})  # seen again, so it's their choice
    c.post(reverse("own_program_start"), {"seen": r.context["seen"], "start_date": clock.day.isoformat()})
    assert programs.current(member) and Program.objects.filter(user=member).count() == 1


@pytest.mark.django_db
def test_notes_show_volume_recovery_and_later_jumps(member, client_for):
    big = [ex("squat", 8, 8, up_to=8, rest=30), ex("goblet-squat", 8, 8, "hold", rest=30), ex("band-row", 8, 8, "hold", rest=30)]
    data = file(minutes=60, stages=[
        stage("Start", ("mon", ex("squat")), ("wed", ex("band-row")), ("fri", ex("squat")), done=("squat", 2, 12)),
        stage("Big", ("mon", *big), ("tue", *big), ("fri", *big), weeks=48, done=None)])
    errors, notes, _ = programs.check(member, data, {**ANSWERS, "minutes": 60})
    text = " ".join(notes)
    assert errors == [] and "takes longer" not in text  # it fits the time, and still says how much it is
    for said in ("Stage 2 goes above Project12's usual numbers: Bodyweight squat up to 8 × 8", "sets of ", "days in a row (Monday and Tuesday)", "They repeat ",
                 "Stage 2 is a big step up: Bodyweight squat starts at 8 × 8, after at most 2 × 12", "Stage 2 starts with 72 sets a week, after at most 6 in stage 1"):
        assert said in text, (said, notes)
    assert not [n for n in notes if n.startswith("Stage 1")]
    load(member, data, {**ANSWERS, "minutes": 60})
    page = client_for(member).get(reverse("own_program_preview")).content.decode()
    assert "Stage 2 is a big step up" in page and page.index("Stage 2 is a big step up") < page.index("Approve and start")


@pytest.mark.django_db
def test_pull_ups_in_a_later_stage_are_noted_now_and_when_it_opens(member, clock):
    answers = {**ANSWERS, "equipment": ["high_bar"]}
    data = file(stages=[stage("One", ("mon", ex("squat")), done=("squat", 2, 12)), stage("Two", ("mon", ex("pull-up", 3, 10, up_to=12)), weeks=48, done=None)])
    assert any("in stage 2 asks for sets of 10 strict pull-ups" in n for n in programs.check(member, data, answers)[1])
    begin(member, data, answers=answers)
    m = Member(member, clock, capacity=20)
    for _ in range(90):
        m.train()
        up = next((s for s in adjust.suggestions(member) if s["kind"] == "stage_up"), None)
        if up:
            break
        for x in adjust.suggestions(member):
            adjust.decide(member, x["key"], accept=True)
        clock.day += DAY
    assert "asks for sets of 10 strict pull-ups" in up["text"]


@pytest.mark.django_db
def test_no_workout_ever_grows_past_the_longest_one(member, clock):
    rows = [ex(x, 6, 20, up_to=99, rest=120) for x in ("squat", "wall-push-up", "glute-bridge", "band-row", "goblet-squat")]
    data = file(minutes=240, stages=[stage("Long", ("mon", *rows), weeks=52, done=None)])
    assert programs.check(member, data, ANSWERS)[0] == []
    rows += [ex(x, 6, 20, up_to=99, rest=240) for x in ("incline-push-up", "sit-to-stand", "split-squat", "reverse-lunge")]
    assert "Stage 1, mon: grows to about" in problems(member, data | {"stages": [stage("Long", ("mon", *rows), weeks=52, done=None)]})
    # a set more is never offered past it, and an alternative that takes longer gets fewer sets
    item = {"exercise": "squat", "sets": 8, "target": 99, "up_to": 99, "start": 99, "start_sets": 8, "progress": "add_sets", "rest_seconds": 600}
    t = {"strength": [{"day": "mon", "items": [dict(item), {**item, "exercise": "glute-bridge", "sets": 6}]}]}
    assert engine.fullest(t["strength"][0]["items"]) < 240 * 60
    third = {**item, "exercise": "wall-push-up", "sets": 3, "start_sets": 3, "rest_seconds": 600}
    t["strength"][0]["items"].append(third)
    while engine.fullest(t["strength"][0]["items"], third) <= 240 * 60:
        third["sets"] += 1
    kind, change, _ = engine.decide_own(t, ("wall-push-up", third["sets"], 99, ""), [C, C], {"stage": 5, "inputs": {}}, 240)
    assert change is None and kind in ("hold", "ceiling")
    assert engine.fullest(programs._within_time([{**item, "exercise": x} for x in ("squat", "glute-bridge", "wall-push-up", "goblet-squat")])) <= 240 * 60


@pytest.mark.django_db
@pytest.mark.parametrize("bad", ["\x00", "\\ud800", "\x07", "\u202e", "\uffff"])
def test_text_that_cannot_be_saved_is_refused_and_the_draft_stays(member, client_for, bad):
    half = bad.startswith("\\")
    bad = "\ud800" if half else bad  # half an emoji: only an escape in the file can hold it
    load(member)
    before, c = state(member), client_for(member)
    for change in (lambda d: d.update(name=f"A{bad}B"), lambda d: d["stages"][0].update(purpose=bad), lambda d: d.update({f"x{bad}": 1}),
                   lambda d: d["stages"][0]["workouts"][0].update(day=bad), lambda d: d["stages"][0]["workouts"][0]["exercises"][0].update(id=f"squat{bad}")):
        data = file()
        change(data)
        raw = json.dumps(data)
        for body in ({"text": raw}, {"file": SimpleUploadedFile("p.json", raw.encode())}):
            r = c.post(reverse("own_program_load"), body)
            assert r.status_code == 400 and state(member) == before
            assert bad not in r.context["fix"] and r.context["errors"]
    for field in () if half else ("goal", "notes"):
        r = c.post(reverse("own_program_questions"), {"goal": "Stronger", "days": ["mon"], "minutes": 20, field: f"More{bad}"})
        assert "can&#x27;t be saved" in r.content.decode() and state(member) == before
    assert programs.save_file(member, json.dumps(file(name="Fuerza 💪 – año"))) == []
