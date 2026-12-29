"""Build your own program on a phone and a desktop: questions, prompt, a file with mistakes, the preview and the start (#66).
Synthetic data only. P12_SHOTS=<dir> saves screenshots."""
import json
import os

import pytest

from conftest import make_user
from training import planner, program_file, programs
from training.models import Program

pytestmark = pytest.mark.django_db(transaction=True)
SIZES = {"phone": {}, "narrow": {"viewport": {"width": 320, "height": 640}},
         "desktop": {"viewport": {"width": 1280, "height": 900}, "is_mobile": False, "has_touch": False}}
SHOTS = os.environ.get("P12_SHOTS")


def look(page, name):
    assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1"), name
    if SHOTS:
        size = page.viewport_size
        page.set_viewport_size({**size, "height": max(size["height"], page.evaluate("document.documentElement.scrollHeight"))})
        page.screenshot(path=os.path.join(SHOTS, f"{name}.png"))
        page.set_viewport_size(size)


@pytest.mark.parametrize("size", SIZES)
def test_from_a_question_to_a_program_on_the_calendar(new_page, settings, size, tmp_path):
    from training import catalog as c
    from training.models import Exercise, ExerciseAlternative
    settings.P12_OWN_PROGRAM = settings.P12_FULL_BODY = True
    settings.P12_ACTIVE_STAGES = "1,2,3,4,5"
    c.load_catalog(Exercise, ExerciseAlternative)
    u = make_user(equipment=["band", "low_bar"], session_minutes=15, strength_days="tue,thu")
    planner.start_plan(u, u.profile.today())
    page = new_page(u, **{**SIZES[size], **({"device_scale_factor": 2} if SHOTS else {})})
    page.goto("/app/plan/")
    page.click("text=Build your own program")
    page.wait_for_selector("h1:has-text('Build your own program')")
    look(page, f"{size}-1-start")
    page.click("a:has-text('Start')")
    page.fill("[name=goal]", "Get stronger all over")
    for text in ("Tue", "Thu", "Mon", "Wed", "Fri", "20"):  # off, off, on, on, on, on
        page.locator("label.p12-chip", has_text=text).first.click()
    look(page, f"{size}-2-questions")
    page.click("text=Make my prompt")
    page.click("text=Copy the prompt")
    page.wait_for_selector("text=/Copied|Selected/")
    page.wait_for_selector("text=Copy the prompt")
    look(page, f"{size}-3-prompt")
    prompt = page.locator("#p12-prompt").text_content()
    assert "Get stronger all over" in prompt

    u.refresh_from_db()
    answers = Program.objects.get(user=u).answers
    from training import engine
    data = program_file.example(engine.inputs(programs.as_trained(u.profile, answers)), answers["days"], 20)
    data["stages"] = [{**data["stages"][0], "name": n, "weeks": w} for n, w in (("Foundations", 12), ("Build", 20))] + [
        {**data["stages"][-1], "name": "Keep going", "weeks": 20}]
    data["name"] = "Strong All Over"
    wrong = json.loads(json.dumps(data))
    wrong["stages"][0]["workouts"][0]["exercises"][0]["id"] = "bench-press"
    page.fill("[name=text]", "Here you go:\n```json\n" + json.dumps(wrong) + "\n```")
    page.click("text=Check it and show me")
    page.wait_for_selector("text=can't be loaded yet")
    assert "bench-press" in page.locator("#p12-fix").text_content()
    page.click("text=Copy the message")
    look(page, f"{size}-4-mistake")
    path = tmp_path / "program.json"
    path.write_text(json.dumps(data))
    page.fill("[name=text]", "")
    page.set_input_files("[name=file]", str(path))
    page.click("text=Check it and show me")
    page.wait_for_selector("h1:has-text('Strong All Over')")
    look(page, f"{size}-5-preview")
    page.click("text=Approve and start")
    page.wait_for_selector("text=/Strong All Over starts today/")
    look(page, f"{size}-6-plan")
    page.click("text=Your program")
    page.wait_for_selector("h1:has-text('Strong All Over')")
    look(page, f"{size}-7-running")
    page.click("text=Go back to the Project12 plan")
    page.wait_for_selector("h1:has-text('Go back')")
    look(page, f"{size}-8-leave")
    page.click("button:has-text('Go back to the Project12 plan')")
    page.wait_for_selector("text=/back on the Project12 plan/")
    assert not page.errors


@pytest.mark.parametrize("size", ["phone", "narrow"])
def test_an_exercise_from_the_file_in_a_workout(new_page, settings, size):
    from training import catalog as c
    from training.models import Exercise, ExerciseAlternative
    settings.P12_OWN_PROGRAM = settings.P12_FULL_BODY = True
    settings.P12_ACTIVE_STAGES = "1,2,3,4,5"
    c.load_catalog(Exercise, ExerciseAlternative)
    u = make_user(equipment=[], session_minutes=15)
    today = u.profile.today()
    planner.start_plan(u, today)
    crunch = {"id": "my-reverse-crunch", "name": "Reverse crunch", "type": "Core", "unit": "reps", "equipment": [], "overhead": False,
              "steps": ["Lie on your back.", "Curl your knees toward your chest.", "Lower slowly."], "stop_if": "Your back hurts.",
              "other_equipment": "Exercise mat", "video": "https://youtu.be/abcdefghijk"}
    data = {"format": program_file.FORMAT, "name": "Core Year", "summary": "", "minutes": 15, "exercises": [crunch], "stages": [
        {"name": "All year", "purpose": "Synthetic", "weeks": 52, "workouts": [{"day": program_file.DAYS[today.weekday()], "title": "Core", "exercises": [
            {"id": "my-reverse-crunch", "sets": 2, "reps": 10, "progress": "add_reps", "up_to": 20}]}]}]}
    page = new_page(u, **{**SIZES[size], **({"device_scale_factor": 2} if SHOTS else {})})
    page.goto("/app/program/")
    page.fill("[name=text]", json.dumps(data))
    page.click("text=Check it and show me")
    page.wait_for_selector("text=Exercises from this file")
    look(page, f"{size}-own-1-preview")
    page.click("text=Approve and start")
    page.wait_for_selector("text=/Core Year starts today/")
    page.goto("/app/")
    page.locator("form button.p12-btn--primary, a.p12-btn--primary").first.click()
    page.wait_for_selector("h1:has-text('Reverse crunch')")
    page.click("summary:has-text('How to do it')")
    assert "nobody checked it" in page.locator("details[open]").inner_text()
    look(page, f"{size}-own-2-workout")
    page.click("text=Change or remove the video")
    page.wait_for_selector("h1:has-text('Reverse crunch')")
    look(page, f"{size}-own-3-exercise")
    page.click("text=Remove the video")
    page.wait_for_selector("text=The video is removed.")
    assert not page.errors


@pytest.mark.parametrize("size", SIZES)
def test_a_program_is_shared_and_someone_else_starts_it(new_page, settings, size):
    from training import catalog as c
    from training.models import Exercise, ExerciseAlternative
    settings.P12_OWN_PROGRAM = settings.P12_FULL_BODY = settings.P12_SHARED_PROGRAMS = True
    settings.P12_ACTIVE_STAGES = "1,2,3,4,5"
    c.load_catalog(Exercise, ExerciseAlternative)
    author, reader = make_user(equipment=["low_bar"]), make_user(email="reader@example.test", equipment=["low_bar"])
    for u in (author, reader):
        planner.start_plan(u, u.profile.today())
    from training import engine
    data = {**program_file.example(engine.inputs(programs.as_trained(author.profile)), ["mon", "wed", "fri"], 20), "name": "Strong All Over"}
    data["stages"][1]["weeks"] = 40
    assert programs.save_file(author, json.dumps(data)) == []
    programs.approve(author, programs.token(programs.draft(author)), author.profile.today())
    kw = {**SIZES[size], **({"device_scale_factor": 2} if SHOTS else {})}
    page = new_page(author, **kw)
    page.goto("/app/program/")
    page.click("text=Share it")
    page.fill("[name=alias]", "Hill Walker")
    page.fill("[name=description]", "Three short workouts a week for the whole body.")
    page.locator("label.p12-option", has_text="everything below can be public").click()
    look(page, f"{size}-shared-1-share")
    page.click("text=Share it with everyone")
    page.wait_for_selector("text=/It's shared/")
    assert not page.errors
    page = new_page(reader, **kw)
    page.goto("/program/")
    look(page, f"{size}-shared-2-programs")
    page.click("text=See the program")
    page.wait_for_selector("h1:has-text('Strong All Over')")
    look(page, f"{size}-shared-3-program")
    page.click("text=Use this program")
    page.wait_for_selector("text=You get your own copy")
    look(page, f"{size}-shared-4-use")
    page.click("text=Check it for me")
    page.click("text=Approve and start")
    page.wait_for_selector("text=/Strong All Over starts today/")
    assert not page.errors
