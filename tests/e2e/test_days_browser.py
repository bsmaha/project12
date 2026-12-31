"""Another day from Today, in a real browser: arrows, the calendar, and a meal with a photo added to a past day (#104)."""
import datetime as dt
import re

import pytest

from tests.e2e.test_meal_photos_browser import choose, member, plate
from tests.e2e.test_photos_browser import drive_page, fits, google  # noqa: F401
from wellness import services as days
from wellness.models import DayEntry

pytestmark = pytest.mark.django_db(transaction=True)


def test_yesterday_a_chosen_day_and_a_meal_with_its_photo(drive_page, google):  # noqa: F811
    u = member(google)
    today = u.profile.today()
    yesterday, older = today - dt.timedelta(days=1), today - dt.timedelta(days=40)
    page = drive_page(u)
    page.goto("/app/")
    assert fits(page)
    page.click(".p12-days a >> nth=0")
    page.wait_for_url(f"**/app/day/{yesterday}/")
    page.locator(".p12-days input").fill(older.isoformat())  # what the phone's own calendar does
    page.wait_for_url(f"**/app/day/{older}/")
    assert fits(page)
    page.click(f"a[href='/app/day/add/?date={older}']")
    photo, happened = page.locator("button[name=photo]"), page.locator(".p12-option")
    assert photo.is_visible() and happened.is_visible() and fits(page)
    page.fill("input[name=date]", today.isoformat())
    happened.wait_for(state="hidden")
    page.fill("input[name=date]", older.isoformat())
    photo.click()
    page.wait_for_url(re.compile(r"/app/meals/\d+/#p12-photos$"))
    choose(page, plate((900, 900)))
    page.click("button:has-text('Save photo')")
    page.wait_for_selector("text=Photo added.")
    e = DayEntry.objects.get()
    assert (e.date, e.status, e.meal_photos.count()) == (older, "done", 1) and len(google.photos) == 1
    page.click(f"a[href='/app/day/{older}/']")
    assert page.locator(".p12-agenda li").count() == 1 and page.errors == []


def test_the_photo_button_follows_what_is_chosen(drive_page, google):  # noqa: F811
    u = member(google)
    days.set_enabled(u, ["nutrition", "meal_photos", "supplements"])
    page = drive_page(u)
    page.goto("/app/day/add/")
    photo = page.locator("button[name=photo]")
    assert photo.is_visible()
    page.select_option("select[name=module]", "supplements")
    photo.wait_for(state="hidden")
    page.select_option("select[name=module]", "nutrition")
    photo.wait_for()
    page.fill("input[name=title]", "Soup")
    page.press("input[name=title]", "Enter")  # saves, and doesn't go to the camera
    page.wait_for_url("**/app/")
    assert DayEntry.objects.count() == 1 and page.errors == []


def test_the_alcohol_journals_calendar_goes_to_the_chosen_day(new_page, settings, google):  # noqa: F811
    settings.P12_ALCOHOL = True
    u = member(google, connect=False)
    days.set_enabled(u, ["alcohol"])
    page, day = new_page(u), u.profile.today() - dt.timedelta(days=9)
    page.goto("/app/alcohol/")
    page.locator(".p12-days input").fill(day.isoformat())
    page.wait_for_url(f"**/app/alcohol/day/{day}/")
    assert fits(page) and page.errors == []
