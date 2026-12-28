"""Indoor alternative on a phone (#44): set up the list, preview, use it, train, switch back. Synthetic data only."""
import re

import pytest

from conftest import due, make_user
from training import planner
from training.models import ScheduledSession

pytestmark = pytest.mark.django_db(transaction=True)
NARROW = {"viewport": {"width": 320, "height": 640}}


def fits(page):
    return page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1")


@pytest.fixture(autouse=True)
def stages(settings):
    settings.P12_ACTIVE_STAGES = "1,2,3,4,5"


@pytest.mark.parametrize("size", [{}, NARROW], ids=["phone", "narrow"])
def test_set_up_preview_use_and_train(new_page, size, tmp_path):
    from training import catalog as c
    from training.models import Exercise, ExerciseAlternative
    c.load_catalog(Exercise, ExerciseAlternative)
    u = make_user(equipment=["high_bar", "low_bar", "band", "step"], current_pullups=4, session_minutes=20)
    planner.start_plan(u, u.profile.today())
    s = due(ScheduledSession.objects.filter(user=u, attempts__exercise__slug="low-bar-row").order_by("date").first())
    page = new_page(u, **size)
    page.goto("/app/")
    page.click("a:has-text('Indoor alternative')")
    page.click("text=My indoor equipment")
    page.click("text=Set up indoor equipment")
    page.click("text=Rings or suspension straps")
    assert fits(page)
    page.click("button:has-text('Save')")
    page.wait_for_url(re.compile(r"/indoor/\?place=indoor$"))
    text = page.inner_text("main")
    assert "Ring row" in text and "instead of low-bar row" in text and "No equivalent" in text and fits(page)
    page.screenshot(path=str(tmp_path / "preview.png"), full_page=True)
    page.click("text=Bodyweight only")
    page.wait_for_url(re.compile(r"place=bodyweight$"))
    assert "No pulling exercise is possible here" in page.inner_text("main") and fits(page)
    page.click("text=My indoor equipment")
    page.wait_for_url(re.compile(r"place=indoor$"))
    page.click("button:has-text('Use for this session')")
    page.wait_for_url(re.compile(r"/app/$"))
    text = page.inner_text("main")
    assert "Ring row" in text and "No equivalent for: Strict pull-up" in text and fits(page)
    page.goto("/app/plan/")
    assert "Strength · Indoor" in page.inner_text("main") and fits(page)
    page.goto("/app/")
    page.click("text=Change indoor alternative")
    page.click("button:has-text('Back to the planned session')")
    page.wait_for_url(re.compile(r"/app/$"))
    assert "Strict pull-up" in page.inner_text("main")
    page.click("a:has-text('Indoor alternative')")
    page.click("button:has-text('Use for this session')")
    page.wait_for_url(re.compile(r"/app/$"))
    page.click("button:has-text('Start workout')")
    page.wait_for_url(re.compile(r"/exercise/"))
    page.goto(f"/app/workout/session/{s.pk}/recap/")
    assert "instead of Low-bar row" in page.inner_text("main") and "Indoor" in page.inner_text("main") and fits(page)
    assert not page.errors
