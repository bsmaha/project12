"""Full-body training on a phone (#29): turn on, list weights, preview, train with a weight, see the next step. Synthetic data only."""
import re

import pytest

from conftest import due, make_user
from training import planner
from training.models import ScheduledSession, SetResult
from wellness import services

pytestmark = pytest.mark.django_db(transaction=True)
NARROW = {"viewport": {"width": 320, "height": 640}}


@pytest.fixture(autouse=True)
def released(settings):
    settings.P12_FULL_BODY = True  # off by default: the last test


def fits(page):
    return page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1")


def member(**kw):
    from training import catalog as c
    from training.models import Exercise, ExerciseAlternative
    u = make_user(session_minutes=20, **kw)
    c.load_catalog(Exercise, ExerciseAlternative)
    planner.start_plan(u, u.profile.today())
    return u


@pytest.mark.parametrize("size", [{}, NARROW], ids=["phone", "narrow"])
def test_choose_train_and_get_a_bounded_next_step(new_page, size):
    u = member()
    page = new_page(u, **size)
    page.goto("/app/profile/features/")
    page.click("text=Full-body strength training")
    page.click("button:has-text('Save')")
    page.wait_for_url(re.compile(r"/full-body/"))  # straight to the choice, with nothing changed yet
    assert page.locator("[name=focus]:checked").get_attribute("value") == "full_body" and not u.profile.full_body
    assert "Your plan hasn't changed yet" in page.inner_text("body") and fits(page)
    page.fill("[name=pairs]", "7,5")
    page.click("button:has-text('Review my plan')")
    page.wait_for_selector(".p12-error")
    assert fits(page)
    page.fill("[name=pairs]", "5 7.5 10")
    page.click("button:has-text('Review my plan')")
    page.wait_for_url(re.compile(r"/review/$"))
    assert "Goblet squat 2 × 8 · choose a weight" in page.inner_text("main") and fits(page)
    page.click("button:has-text('Apply from today')")
    page.wait_for_url(re.compile(r"/app/plan/$"))

    s = due(ScheduledSession.objects.filter(user=u, attempts__exercise__slug="goblet-squat").order_by("date").first())
    a = s.attempts.get(exercise__slug="goblet-squat")
    page.goto("/app/")
    assert "choose a weight" in page.inner_text("main")
    page.click("button:has-text('Start workout')")
    page.wait_for_url(re.compile(r"/exercise/"))
    page.goto(f"/app/workout/exercise/{a.pk}/")
    assert "Which weight are you using?" in page.inner_text("main") and fits(page)
    page.click("text=7.5 kg dumbbell")
    page.click("button:has-text('Use this weight')")
    page.wait_for_selector("#p12-actual")
    assert "7.5 kg dumbbell" in page.inner_text("main") and fits(page)
    page.click("[data-p12-primary]")
    page.wait_for_selector("text=Start set 2")
    page.click("[data-p12-primary]")
    page.wait_for_selector("#p12-actual")
    page.click("text=Change weight")
    page.wait_for_selector("text=Which weight are you using?")
    assert page.locator("input[name=weight]:checked").get_attribute("value") == "7.5 kg dumbbell"
    page.click("button:has-text('Use this weight')")
    page.wait_for_selector("#p12-actual")
    page.click("[data-p12-primary]")
    page.wait_for_selector("text=Exercise logged")
    assert list(SetResult.objects.filter(attempt=a).values_list("load", "actual")) == [("7.5 kg dumbbell", 8)] * 2

    page.goto(f"/app/workout/session/{s.pk}/recap/")
    assert "7.5 kg dumbbell" in page.inner_text("main") and fits(page)
    page.check("input[name=difficulty][value=easy]")
    page.click("button:has-text('Finish as partial')")
    page.goto("/app/plan/")
    card = page.locator("form:has-text('Goblet squat')").first
    assert "2 × 8 with 7.5 kg dumbbell" in card.inner_text() and fits(page)
    card.locator("button:has-text('Accept')").click()
    page.wait_for_selector("text=Plan updated from today")
    assert not page.errors


def test_turning_it_off_puts_the_pull_up_plan_back(new_page):
    u = member()
    services.set_enabled(u, ["strength"])
    u.profile.training_focus, u.profile.strength_gear = "full_body", {"unit": "kg", "singles": [8]}
    u.profile.save()
    planner.revise_from_settings(u)
    page = new_page(u)
    page.goto("/app/profile/features/")
    page.click("text=Full-body strength training")
    page.click("button:has-text('Save')")
    page.wait_for_url(re.compile(r"/app/profile/$"))
    assert "back to pull-ups from today" in page.inner_text("body") and "Full-body training" not in page.inner_text("main .p12-settings, main")
    due(ScheduledSession.objects.filter(user=u, kind="strength").order_by("date").first())
    page.goto("/app/")
    assert "Goblet squat" not in page.inner_text("main") and "ow-bar row" in page.inner_text("main")
    assert not page.errors


def test_before_the_release_the_choice_is_saved_and_an_earlier_plan_goes_back(new_page, settings):
    u = member()
    services.set_enabled(u, ["strength"])
    u.profile.training_focus, u.profile.strength_gear = "full_body", {"unit": "kg", "singles": [8]}
    u.profile.save()
    planner.revise_from_settings(u)
    settings.P12_FULL_BODY = False
    page = new_page(u, **NARROW)
    page.goto("/app/plan/")
    assert "Goblet squat" not in page.inner_text("main") and fits(page)
    page.goto("/app/profile/")
    assert "Chosen, not available yet" in page.inner_text("main") and fits(page)
    page.click("strong:has-text('Full-body training')")
    page.wait_for_selector("text=Not available yet.")
    assert fits(page)
    page.screenshot(path="/tmp/s/off.png", full_page=True)
    assert not page.errors
