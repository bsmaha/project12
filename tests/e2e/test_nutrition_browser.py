"""Meals, recipes and the shopping list in a real browser (#26). Synthetic data only."""
import datetime as dt
import re

import pytest

from nutrition import services as meals
from nutrition.models import FoodPreferences, Recipe, ShoppingItem
from tests.e2e.test_wellness_browser import DESKTOP, NARROW, fits, member
from wellness import services
from wellness.models import DayEntry

pytestmark = pytest.mark.django_db(transaction=True)
DAY = dt.timedelta(days=1)


def test_plan_repeat_eat_change_and_shop(new_page):
    u = member()
    today = u.profile.today()
    services.set_enabled(u, ["nutrition"])
    page = new_page(u)
    page.goto("/app/")
    page.click("text=Meals, recipes and shopping list")
    page.click("nav[aria-label=Meals] >> text=Recipes")
    page.click("text=Add recipe")
    page.fill("[name=title]", "Lentil soup")
    page.fill("[name=servings]", "2")
    page.fill("[name=ingredients]", "200 g red lentils\n2 onions, chopped\nsalt")
    page.fill("[name=instructions]", "Simmer for 20 minutes.")
    page.click("button:has-text('Save')")
    page.click("text=Plan this")
    page.click(".p12-chip:has-text('Dinner')")
    page.fill("[name=time]", "18:30")
    page.select_option("[name=every]", "7")
    page.click("button:has-text('Save')")
    page.wait_for_url(re.compile(r"/app/meals/$"))
    page.click("text=Week after")
    assert page.locator(".p12-agenda li").count() == 1

    page.goto("/app/")  # the same meal on Today
    assert "Dinner" in page.inner_text(".p12-agenda") and "18:30" in page.inner_text(".p12-agenda")
    page.click("summary:has-text('How to make it')")
    assert page.is_visible("text=Simmer for 20 minutes.")
    page.click(".p12-agenda__what")
    page.click("text=I had something else")
    page.fill("[name=instead]", "Cheese toast")
    page.click("form:has([name=instead]) button")
    page.wait_for_selector(".p12-tag--completed")
    assert "Cheese toast" in page.inner_text("main")
    page.click("button:has-text('Undo')")
    page.click("button:has-text('Eaten')")
    page.wait_for_selector(".p12-tag--completed")

    later = DayEntry.objects.get(user=u, date=today + 7 * DAY)
    page.goto(f"/app/meals/{later.pk}/")
    page.click("text=Change this meal")
    page.fill("[name=title]", "Curry night")
    page.click("text=This and later days")
    page.click("button:has-text('Save')")
    page.wait_for_url(re.compile(rf"/app/meals/{later.pk}/$"))
    assert list(DayEntry.objects.filter(user=u, date__lte=today + 14 * DAY).values_list("title", flat=True)) == [
        "Lentil soup", "Curry night", "Curry night"]
    page.goto(f"/app/day/{today}/")
    assert "Lentil soup" in page.inner_text(".p12-agenda")

    page.goto("/app/meals/shopping/")
    page.fill("[name=end]", (today + 7 * DAY).isoformat())  # today's soup is eaten, so the list is for next week's dinner
    page.click("button:has-text('Make list')")
    page.click(".p12-shop__tick:has-text('red lentils')")
    page.wait_for_selector("li.is-bought:has-text('red lentils')")
    page.fill("[name=item]", "2 packs napkins")
    page.click("button:text-is('Add')")
    onions = page.locator("li:has(.p12-shop__tick:has-text('onions'))")
    onions.locator("summary").click()
    onions.locator("button:has-text('Already have it')").click()
    page.wait_for_selector("li.is-have:has-text('onions')")
    page.click("button:has-text('Update list')")
    page.wait_for_load_state()
    assert dict(ShoppingItem.objects.values_list("key", "state")) == {"red lentil": "bought", "onion": "have", "salt": "need", "napkin": "need"}
    assert page.is_visible("button:has-text('Print')")
    page.emulate_media(media="print")
    assert not page.is_visible(".p12-tabbar") and not page.is_visible("button:has-text('Update list')")
    assert page.is_visible("text=red lentils")
    assert not page.errors


@pytest.mark.parametrize("size", [NARROW, {}, DESKTOP], ids=["narrow", "phone", "desktop"])
def test_every_page_fits_and_can_be_tapped(new_page, size):
    u = member()
    today = u.profile.today()
    services.set_enabled(u, ["nutrition"])
    FoodPreferences.objects.create(user=u, avoid="peanut")
    r = Recipe.objects.create(user=u, title="Roasted vegetables with a rather long descriptive name", servings=4, minutes=45,
                              ingredients="400 g chickpeas\n2 tbsp peanut butter\n1 averyveryverylongingredientnamewithoutanyspaces", instructions="Roast.\n\nServe.")
    e = meals.add_meal(u, {"title": r.title, "date": today, "time": dt.time(18), "note": "", "label": "Dinner", "recipe": r}, every=1)
    meals.make_list(u, today, today + 6 * DAY)
    page = new_page(u, **size)
    for url in ("", f"{e.pk}/", f"{e.pk}/edit/", "add/", "recipes/", f"recipes/{r.pk}/", f"recipes/{r.pk}/edit/", "shopping/", "preferences/"):
        page.goto(f"/app/meals/{url}")
        page.evaluate("document.querySelectorAll('details').forEach(d => { d.open = true; })")
        assert fits(page), url
        for b in page.locator("main button:visible, main summary:visible").all():
            assert b.bounding_box()["height"] >= 44, (url, b.inner_text())
    page.goto("/app/")
    assert fits(page) and "Mentions peanut" in page.inner_text(".p12-agenda")
    page.goto("/app/plan/")
    assert fits(page) and page.is_visible("text=Meals, recipes and shopping list")
    meals.record_meal(u, e.pk, "done")
    page.goto(f"/app/meals/{e.pk}/edit/")
    page.click("summary")
    assert fits(page) and page.is_visible("[name=protein_g]")
    assert not page.errors
