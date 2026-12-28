"""Your year on a phone and a desktop. Synthetic data only."""
import pytest

from conftest import make_user
from training import planner
from wellness import services

pytestmark = pytest.mark.django_db(transaction=True)
SIZES = {"phone": {}, "narrow": {"viewport": {"width": 320, "height": 640}},
         "desktop": {"viewport": {"width": 1280, "height": 900}, "is_mobile": False, "has_touch": False}}


@pytest.mark.parametrize("size", SIZES)
def test_open_the_year_from_the_plan(new_page, settings, size):
    from training import catalog as c
    from training.models import Exercise, ExerciseAlternative
    settings.P12_FULL_BODY, settings.P12_ACTIVE_STAGES = True, "1,2,3,4,5"
    c.load_catalog(Exercise, ExerciseAlternative)
    u = make_user(equipment=["band", "high_bar", "low_bar", "step"], session_minutes=20)
    services.set_enabled(u, ["strength", "measurements", "photos"])
    u.profile.training_focus, u.profile.strength_gear = "full_body", {"unit": "kg", "pairs": [5, 8, 10], "bench": True}
    u.profile.save()
    planner.start_plan(u, u.profile.today())
    page = new_page(u, **SIZES[size])
    page.goto("/app/plan/")
    page.click("text=See your whole year")
    page.wait_for_selector("h1:has-text('Your year')")
    page.locator("summary").nth(1).click()
    assert "Low-bar row" in page.locator("details[open]").inner_text()
    assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1")
    assert not page.errors
