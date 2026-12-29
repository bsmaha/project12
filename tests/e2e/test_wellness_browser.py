"""Optional features in a real browser (#30): off by default, on, a day's entries, off again. Synthetic data only."""
import datetime as dt
import re

import pytest

from conftest import due, make_user
from training import planner
from training.models import ScheduledSession
from wellness import services
from wellness.models import DayEntry
from wellness.modules import CODES

pytestmark = pytest.mark.django_db(transaction=True)
DESKTOP = {"viewport": {"width": 1280, "height": 900}, "is_mobile": False, "has_touch": False}
NARROW = {"viewport": {"width": 320, "height": 640}}


def member():
    from training import catalog as c
    from training.models import Exercise, ExerciseAlternative
    u = make_user()
    c.load_catalog(Exercise, ExerciseAlternative)
    today = u.profile.today()
    planner.start_plan(u, today - dt.timedelta(days=today.weekday()))
    due(ScheduledSession.objects.filter(user=u, kind="strength").order_by("date").first())
    return u


def fits(page):
    return page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1")


def test_turn_on_plan_record_and_turn_off(new_page):
    u = member()
    page = new_page(u)
    page.goto("/app/")
    assert "Also today" not in page.inner_text("main")
    page.goto("/app/profile/")
    page.click("text=Nutrition, supplements, measurements and more")
    assert page.locator("input[name=modules]:checked").count() == 0
    page.click("text=Nutrition and meal planning")
    page.click("text=Supplement tracking")
    page.click("button:has-text('Save')")
    page.wait_for_url(re.compile(r"/app/profile/$"))

    page.goto("/app/")
    page.click("text=Add entry")
    page.fill("[name=title]", "Lentil soup")
    page.fill("[name=time]", "12:30")
    page.click("button:has-text('Save')")
    page.wait_for_url(re.compile(r"/app/$"))
    page.click("button[aria-label='Done: Lentil soup']")
    page.wait_for_selector(".p12-agenda .p12-tag--completed")
    page.click("button[aria-label='Undo: Lentil soup']")
    page.click("button[aria-label='Skip: Lentil soup']")
    page.wait_for_selector(".p12-agenda .p12-tag--skipped")
    assert DayEntry.objects.get().status == "skipped"

    page.click("button:has-text('Start workout')")  # the workout still starts from the same place
    page.wait_for_url(re.compile(r"/exercise/"))

    page.goto("/app/profile/features/")
    page.click("text=Nutrition and meal planning")
    page.click("text=Supplement tracking")
    page.click("button:has-text('Save')")
    page.goto("/app/")
    assert "Lentil soup" not in page.inner_text("main")
    assert DayEntry.objects.count() == 1
    assert not page.errors


@pytest.mark.parametrize("size", [NARROW, {}, DESKTOP], ids=["narrow", "phone", "desktop"])
def test_every_module_on_stays_readable(new_page, size):
    u = member()
    services.set_enabled(u, CODES)
    today = u.profile.today()
    for module, title, time in (("supplements", "Vitamin D with a long descriptive name", "08:00"), ("nutrition", "Lentil soup", "12:30"),
                                ("measurements", "Waist", None), ("photos", "Front, side and back", None)):
        for d in (0, 1):
            DayEntry.objects.create(user=u, module=module, title=title, time=time, date=today + dt.timedelta(days=d))
    page = new_page(u, **size)
    for url in ("/app/", "/app/plan/", f"/app/day/{today + dt.timedelta(days=1)}/", "/app/day/add/", "/app/profile/features/",
                "/app/profile/reminders/", "/app/data/"):
        page.goto(url)
        assert fits(page), url
    page.goto("/app/")
    assert page.locator(".p12-agenda li").count() == 4
    for box in [b.bounding_box() for b in page.locator(".p12-agenda button").all()]:
        assert box["height"] >= 48
    page.goto("/app/plan/")
    page.locator(".p12-plan__day.is-today a").click()
    page.wait_for_url(re.compile(rf"/app/day/{today}/"))
    assert page.locator(".p12-agenda li").count() == 4
    assert not page.errors


TILES = [("meal_photos", "Photo of a meal", "/app/meals/photo/"), ("nutrition", "Meals & recipes", "/app/meals/"),
         ("supplements", "Supplements", "/app/supplements/"), ("measurements", "Measurements", "/app/progress/measurements/"),
         ("photos", "Progress photos", "/app/photos/")]


@pytest.mark.parametrize("size", [NARROW, {}, DESKTOP], ids=["narrow", "phone", "desktop"])
def test_the_buttons_on_today_for_every_mix_of_features(new_page, settings, size):
    settings.P12_PHOTOS = True
    u = member()
    page = new_page(u, **size)
    for mask in range(2 ** len(TILES)):
        on = {t[0] for i, t in enumerate(TILES) if mask >> i & 1}
        services.set_enabled(u, on)
        want = [t for t in TILES if t[0] in on and (t[0] != "meal_photos" or "nutrition" in on)]
        page.goto("/app/")
        tiles = page.locator(".p12-tiles a")
        assert [(a.inner_text(), a.get_attribute("href")) for a in tiles.all()] == [t[1:] for t in want], on
        assert fits(page) and page.locator(".p12-tiles svg[aria-hidden=true]").count() == len(want)
        if not want:
            continue
        boxes = [a.bounding_box() for a in tiles.all()]
        assert min(b["height"] for b in boxes) >= 44 and max(b["height"] for b in boxes) - min(b["height"] for b in boxes) < 1, on
        assert page.evaluate("[...document.querySelectorAll('.p12-tiles a')].every(a => a.scrollWidth <= a.clientWidth && a.scrollHeight <= a.clientHeight)")
        full = page.locator(".p12-tiles").bounding_box()["width"]
        assert (boxes[-1]["width"] > full - 1) == (len(want) % 2 == 1), on  # an odd one out fills its row
    assert not page.errors


@pytest.mark.parametrize("own", [False, True], ids=["no-own-program", "own-program"])
@pytest.mark.parametrize("size", [NARROW, {}, DESKTOP], ids=["narrow", "phone", "desktop"])
def test_the_buttons_at_the_bottom_of_plan(new_page, settings, size, own):
    settings.P12_PHOTOS, settings.P12_OWN_PROGRAM = True, own
    u = member()
    page = new_page(u, **size)
    first = [("Your whole year", "/app/plan/year/")] + ([("Build your own program", "/app/program/")] if own else [])
    for n in range(len(TILES) + 1):
        on = {t[0] for t in TILES[::-1][:n]}
        services.set_enabled(u, on)
        want = first + [t[1:] for t in TILES if t[0] in on]
        page.goto("/app/plan/")
        tiles = page.locator(".p12-tiles a")
        assert [(a.inner_text(), a.get_attribute("href")) for a in tiles.all()] == want
        assert fits(page) and page.locator(".p12-tiles svg[aria-hidden=true] > *").count() >= len(want)
        assert page.evaluate("[...document.querySelectorAll('.p12-tiles a')].every(a => a.scrollWidth <= a.clientWidth && a.scrollHeight <= a.clientHeight)")
        nav = page.locator(".p12-tiles").bounding_box()
        days, last = page.locator(".p12-plan").last.bounding_box(), tiles.last.bounding_box()
        assert nav["y"] >= days["y"] + days["height"] and last["height"] >= 44
        assert last["x"] + last["width"] > nav["x"] + nav["width"] - 1  # the last row is filled
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        bar = page.locator(".p12-tabbar").bounding_box()
        last = tiles.last.bounding_box()
        assert last["y"] + last["height"] <= bar["y"] or bar["y"] + bar["height"] <= last["y"]  # not under the tab bar
    assert not page.errors
