"""A member's own exercises from a program file, and their videos (#66 step 2, docs/OWN-PROGRAM.md). Synthetic data only."""
# ruff: noqa: F811 (pytest fixtures)
import json

import pytest
from django.urls import reverse

from conftest import make_user
from training import adjust, catalog as cat, engine, exchange, library, loads, planner, programs, safety, videos
from training import program_file as F
from training.models import Exercise, ExerciseVideo, PlanVersion, Program, SessionExercise

from .test_engine import Member
from .test_own_program import ANSWERS, DAY, begin, clock, ex, file, load, member, on, problems, stage, state  # noqa: F401 (fixtures)

VIDEO = "https://www.youtube.com/watch?v=abcdefghijk"


def own(id="my-reverse-crunch", **kw):
    return {"id": id, "name": "Reverse crunch", "type": "Core", "unit": "reps", "equipment": [], "overhead": False,
            "steps": ["Lie on your back.", "Curl your knees toward your chest.", "Lower slowly."], **kw}


SWING = own("my-swing", name="Two-hand swing", type="Full body", weights=["dumbbell"], stop_if="Your back hurts.", rest_seconds=90)


def with_own(*defs, **kw):
    items = [{**ex("squat"), "id": d["id"]} for d in defs]
    for i, d in zip(items, defs, strict=True):
        if d.get("weights"):
            i["progress"] = "add_weight"
    a = ("mon", ex("wall-push-up"), *items)
    b = ("thu", *items)
    return file(stages=[stage("One", a, b, weeks=4, done=(defs[0]["id"], 2, 12)), stage("Two", a, b, weeks=40, done=None)], exercises=list(defs), **kw)


@pytest.mark.django_db
@pytest.mark.parametrize("change, said", [
    (dict(id="reverse-crunch"), "Start with my-"), (dict(id="my-" + "x" * 60), "Start with my-"), (dict(id="own-1-x"), "Start with my-"),
    (dict(name=""), "name"), (dict(type="Yoga"), "type"), (dict(unit="metres"), "unit"), (dict(overhead=None), "overhead"),
    (dict(steps=["One"]), "steps"), (dict(steps="Lie down"), "steps"), (dict(equipment=["barbell"]), "equipment"), (dict(equipment=[{}]), "equipment"),
    (dict(equipment=["high_bar"]), "didn't list"), (dict(weights=["kettlebell"]), "didn't list"), (dict(weights=["barbell"]), "weights"),
    (dict(rest_seconds=5), "rest_seconds"), (dict(each_side="yes"), "each_side"), (dict(reviewed=True), "reviewed"), (dict(steps=["<b>x</b>", "y"]), "HTML"),
])
def test_an_incomplete_exercise_stops_the_file(member, change, said):
    before = state(member)
    errors = programs.save_file(member, json.dumps(with_own({**own(), **change})))
    assert errors and said in " ".join(errors), errors
    assert state(member) == before and not Exercise.every.filter(program__isnull=False).exists()


@pytest.mark.django_db
def test_ids_are_known_unique_and_only_from_this_file(member):
    data = with_own(own())
    assert problems(member, data) == ""
    assert "defined twice" in problems(member, {**data, "exercises": [own(), own()]})
    assert "doesn't define it" in problems(member, {**data, "exercises": []})
    assert "reverse-crunch" in problems(member, {**data, "exercises": [own("my-other")]})
    begin(member)
    begin(member, data)
    stolen = json.loads(json.dumps(data).replace("my-reverse-crunch", Exercise.every.get(program__isnull=False).slug))
    assert "Start with my-" in problems(member, stolen)
    assert "isn't an exercise ID" in problems(member, {**stolen, "exercises": []})  # not even the member's own stored one


@pytest.mark.django_db
def test_safety_answers_hold_for_own_exercises_whatever_the_file_says(member, clock):
    hang = own("my-knee-raise", name="Knee raise", steps=["Hang from a bar.", "Lift your knees."])
    press = own("my-press", name="Dumbbell press", overhead=True)
    for d in (hang, press):
        assert problems(member, with_own(d)) == ""
        member.profile.gentle_start = True
        assert "safety answers" in problems(member, with_own(d))
        member.profile.gentle_start = False
    begin(member, with_own(hang, own()))
    assert Exercise.every.get(name="Knee raise").overhead  # its steps say so, although the file said false
    member.profile.gentle_start = True
    member.profile.save()
    planner.revise_from_settings(member)
    assert not SessionExercise.objects.filter(session__user=member, session__status="planned", session__date__gt=clock.day, exercise__overhead=True).exists()


@pytest.mark.django_db
def test_nothing_exists_before_approval_and_all_of_it_after(member, clock, monkeypatch):
    d = load(member, with_own(own(video=VIDEO), SWING))
    assert not Exercise.every.filter(program__isnull=False).exists()
    seen, before = programs.token(d), state(member)
    monkeypatch.setattr(planner, "regenerate", lambda *a, **k: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        programs.approve(member, seen, clock.day)
    assert state(member) == before and not Exercise.every.filter(program__isnull=False).exists() and not ExerciseVideo.objects.exists()


@pytest.mark.django_db
def test_a_failed_start_leaves_no_old_definition_behind(member, clock, monkeypatch):
    d = load(member, with_own(own(name="Old name")))
    with monkeypatch.context() as m:
        m.setattr(planner, "regenerate", lambda *a, **k: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            programs.approve(member, programs.token(d), clock.day)
    p = begin(member, with_own(own(name="New name", unit="reps", overhead=True, rest_seconds=33)))
    assert p.pk == d.pk
    e = engine.EXERCISES[library.installed_slug(p.pk, "my-reverse-crunch")]
    assert (e["name"], e["overhead"], e["default_rest_seconds"]) == ("New name", True, 33)


@pytest.mark.django_db
def test_own_exercises_train_and_progress_like_others(member, clock):
    p = begin(member, with_own(own(), SWING))
    begin_again = programs.approve(member, p.previous["seen"], clock.day)
    assert begin_again.pk == p.pk and Exercise.every.filter(program=p).count() == 2
    crunch, swing = (library.installed_slug(p.pk, x) for x in ("my-reverse-crunch", "my-swing"))
    assert loads.options(swing, member.profile.strength_gear) == ["5 kg dumbbell", "8 kg dumbbell"] and library.takes(crunch) == ()
    m, seen = Member(member, clock), []
    for _ in range(60):
        s = m.train()
        if s:
            for a in s.attempts.filter(exercise__slug=swing):
                a.sets.update(load=a.load or "5 kg dumbbell")
        for _ in range(12):
            found = adjust.suggestions(member)
            if not found:
                break
            seen.append(found[0]["kind"])
            adjust.decide(member, found[0]["key"], accept=True)
        clock.day += DAY
    v = planner.latest_version(member)
    assert v.stage == 2 and "load" in seen and "progress" in seen
    assert engine.load_of(v.template, swing) and engine.load_of(v.template, crunch) == ""
    assert PlanVersion.objects.filter(user=member, stage=2).exists()


@pytest.mark.django_db
def test_own_exercises_stay_private(member, clock, client_for, settings):
    p = begin(member, with_own(own(video=VIDEO)))
    e = Exercise.every.get(program=p)
    other = make_user("b@example.com")
    planner.start_plan(other, clock.day)
    assert e not in Exercise.objects.all() and e not in cat.public(Exercise.objects)
    assert e.slug not in planner.exercises_for(other) and e.slug in planner.exercises_for(member)
    c, o = client_for(member), client_for(other)
    assert c.get(reverse("own_program_exercise", args=[e.pk])).status_code == 200
    assert o.get(reverse("own_program_exercise", args=[e.pk])).status_code == 404
    assert o.post(reverse("own_program_exercise", args=[e.pk]), {"remove": "1"}).status_code == 404
    for name in ("videos:skip", "videos:report"):
        assert o.post(reverse(name, args=[e.pk]), {"video": "abcdefghijk", "chosen": "abcdefghijk"}).status_code == 404
    from django.test import Client
    for url in ("/exercises/", "/sitemap.xml", "/program/"):
        assert "Reverse crunch" not in Client().get(url).content.decode()
    assert Client().get(f"/exercises/{e.slug}/").status_code == 404
    assert e.slug not in json.dumps(o.get(reverse("today")).content.decode())
    # another member can't name it in a plan revision either
    t = json.loads(json.dumps(planner.latest_version(other).template))
    t["strength"][0]["items"][0]["exercise"] = e.slug
    errors, _, _ = exchange.validate(other, {"schema_version": exchange.IMPORT_SCHEMA, "base_plan_version": 1, "template": t, "rationale": "x"})
    assert errors
    from accounts.views import delete_user
    delete_user(member)
    assert not Exercise.every.filter(pk=e.pk).exists() and not ExerciseVideo.objects.exists() and Exercise.objects.count() == len(cat.EXERCISES)


def test_only_a_plain_youtube_link_is_a_video():
    good = [VIDEO, "https://youtu.be/abcdefghijk?t=3", "https://m.youtube.com/watch?v=abcdefghijk&t=1", "https://www.youtube.com/shorts/abcdefghijk"]
    assert {videos.linked_id(u) for u in good} == {"abcdefghijk"}
    for bad in ("", None, 5, "abcdefghijk", "http://www.youtube.com/watch?v=abcdefghijk", "https://youtube.com.evil.test/watch?v=abcdefghijk",
                "https://evil.test/?u=https://www.youtube.com/watch?v=abcdefghijk", "https://user@www.youtube.com/watch?v=abcdefghijk",
                "https://www.youtube.com:8443/watch?v=abcdefghijk", "https://www.youtube.com/watch?v=short", "javascript:alert(1)", "https://[",
                "https://www.youtube.com/playlist?list=abcdefghijk", "https://www.youtube.com/watch?v=abcdefghijk%0A", "https://127.0.0.1/watch?v=abcdefghijk", "https://www.youtube.com/watch?v=abcdefghijk" + "x" * 400):
        assert videos.linked_id(bad) is None, bad


@pytest.mark.django_db
def test_a_wrong_video_never_stops_the_program_and_can_be_changed(member, clock, client_for, monkeypatch):
    monkeypatch.setattr("requests.sessions.Session.request", lambda *a, **k: pytest.fail("a video link was fetched"))
    c = client_for(member)
    programs.save_answers(member, ANSWERS)
    r = c.post(reverse("own_program_load"), {"text": json.dumps(with_own(own(video="https://evil.test/v.mp4")))}, follow=True)
    html = r.content.decode()
    assert "is left out" in html and "evil.test" not in html and "Curl your knees" in html and "nobody reviewed them" in html
    c.post(reverse("own_program_start"), {"seen": r.context["seen"], "start_date": clock.day.isoformat()})
    e = programs.own_exercises(member).get()
    url = reverse("own_program_exercise", args=[e.pk])
    assert "There is no video" in c.get(url).content.decode()
    assert c.post(url, {"video": "https://evil.test/v"}).status_code == 400 and not ExerciseVideo.objects.exists()
    assert c.post(url, {"video": VIDEO}).status_code == 302
    page = c.get(url).content.decode()
    assert "abcdefghijk" in page and "not checked" in page and "data-p12-video-report" not in page and "not reviewed" in page
    assert c.post(url, {"remove": "1"}).status_code == 302 and not ExerciseVideo.objects.exists()


@pytest.mark.django_db
def test_the_file_comes_back_out_whole(member, client_for):
    data = with_own(own(video=VIDEO), SWING)
    data["exercises"].append(own("my-unused", name="Unused"))
    begin(member, data)
    data = json.loads(client_for(member).get(reverse("own_program_file")).content)
    assert [d["id"] for d in data["exercises"]] == ["my-reverse-crunch", "my-swing"] and data["exercises"][0]["video"] == VIDEO
    errors, _, again = programs.check(member, data, ANSWERS)
    assert errors == [] and again == data


@pytest.mark.django_db
def test_notes_and_missing_equipment_later(member, clock):
    d = own(name="Bodyweight squat", other_equipment="Barbell and rack")
    notes = programs.check(member, with_own(d), ANSWERS)[1]
    assert any("also in the Project12 library" in n for n in notes)
    assert any("Barbell and rack" in n for n in programs.check(member, with_own({**d, "name": "Back squat"}), ANSWERS)[1])
    begin(member, with_own(own(equipment=["band"])))
    member.profile.equipment = []
    member.profile.save()
    v = planner.revise_from_settings(member)
    assert not any(i["exercise"].startswith("own-") for i in engine.items_of(v.template))
    assert not safety.is_mobility("own-0-nothing") and "own-0-nothing" not in engine.EXERCISES


@pytest.mark.django_db
def test_the_prompt_explains_own_exercises(member):
    text = programs.prompt_for(member, ANSWERS)
    assert "my-reverse-crunch" in text and '"overhead"' in text and "other_equipment" in text
    assert Program.objects.count() == 0 and F.schema()["properties"]["exercises"]["maxItems"] == F.MAX_OWN


def test_other_ways_to_say_above_the_head_count():
    for text in ("Press over your head.", "Arms above head", "Lift it over the head"):
        assert F.OVERHEAD_WORDS.search(text), text


@pytest.mark.django_db
def test_a_video_removed_during_the_check_does_not_stop_it(member, clock, settings):
    begin(member, with_own(own(video=VIDEO)))

    class Http:
        def get(self, *a, **k):
            ExerciseVideo.objects.all().delete()
            return type("R", (), {"status_code": 404})()
    assert videos.recheck(http=Http())["checked"] == 1 and not ExerciseVideo.objects.exists()
