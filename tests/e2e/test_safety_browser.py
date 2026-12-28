"""Changing the safety answers from the year page, on a phone. Synthetic data only."""
import pytest

from conftest import make_user
from training import planner

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize("size", [{}, {"viewport": {"width": 320, "height": 640}}], ids=["phone", "narrow"])
def test_a_recovered_injury_gives_the_year_its_dates_back(new_page, settings, size):
    from training import catalog as c
    from training.models import Exercise, ExerciseAlternative
    settings.P12_ACTIVE_STAGES = "1,2,3,4,5"
    c.load_catalog(Exercise, ExerciseAlternative)
    u = make_user(equipment=["band", "high_bar", "low_bar", "step"], gentle_start=True,
                  safety_answers={"injury": "yes", "overhead": "no", "advised": "no"})
    planner.start_plan(u, u.profile.today())
    page = new_page(u, **size)

    def fits():
        return page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1")
    page.goto("/app/plan/year/")
    page.click("text=Review your safety answers")
    page.wait_for_selector("h1:has-text('Safety answers')")
    assert fits()
    page.check("input[name=safety_injury][value=recovered]")
    page.locator("form button.p12-btn--primary").click()
    page.wait_for_selector("h1:has-text('Review your plan')")
    assert "possible again" in page.inner_text("main") and fits()
    page.click("text=Apply from today")
    page.wait_for_url("**/app/plan/")
    page.goto("/app/plan/year/")
    assert "you'd reach 12 pull-ups around" in page.inner_text("main") and fits()
    assert not page.errors
