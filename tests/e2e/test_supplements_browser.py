"""Supplements in a real browser (#32): add, log, correct, change the schedule, refill. Synthetic data only."""
import datetime as dt
import re

import pytest

from conftest import due, make_user
from training import planner
from training.models import ScheduledSession
from wellness import services as wellness
from wellness.models import DayEntry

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
    wellness.set_enabled(u, ["supplements"])
    return u


@pytest.mark.parametrize("size", [NARROW, {}, DESKTOP], ids=["narrow", "phone", "desktop"])
def test_add_log_correct_and_change(new_page, size):
    u = member()
    page = new_page(u, **size)

    def fits():
        assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1"), page.url

    page.goto("/app/")
    page.click(".p12-tiles >> text=Supplements")
    page.click("text=Add supplement")
    page.wait_for_selector("text=Before you rely on this")
    assert page.input_value("[name=quantity]") == ""
    assert not page.is_visible("[name=every]") and not page.is_visible("[name=weekdays] >> nth=0")
    page.select_option("[name=repeat]", "interval")
    assert page.is_visible("[name=every]")
    page.fill("[name=every]", "1")
    page.select_option("[name=repeat]", "daily")  # the leftover 1 must not block saving
    page.fill("[name=name]", "Sample vitamin with a long name")
    page.select_option("[name=form]", "softgel")
    page.fill("[name=quantity]", "2")
    page.fill("[name=strength]", "1000")
    page.select_option("[name=strength_unit]", "IU")
    page.fill("[name=time_1]", "08:00")
    page.check("text=With breakfast")
    page.check("text=After workout")
    page.fill("[name=stock]", "60")
    fits()
    page.click("button:has-text('Save')")
    page.wait_for_url(re.compile(r"/app/supplements/$"))
    assert "About 60 softgels left" in page.inner_text("main")
    fits()

    page.goto("/app/")
    fits()
    assert page.locator(".p12-agenda li").count() == 3
    assert DayEntry.objects.filter(status="done").count() == 0
    page.click("button[aria-label^='Taken'] >> nth=0")
    page.wait_for_selector(".p12-agenda .p12-tag--completed")
    page.click(".p12-agenda__what >> nth=0")  # correct the amount
    page.wait_for_url(re.compile(r"/app/supplements/log/"))
    page.fill("[name=taken]", "1")
    fits()
    page.click("button:has-text('Save')")
    page.wait_for_selector("text=took 1 softgel")
    page.click(".p12-tiles >> text=Supplements")
    assert "About 59 softgels left" in page.inner_text("main")

    page.click("text=Change")
    page.fill("[name=time_1]", "21:00")
    page.click("button:has-text('Save')")
    page.wait_for_selector("text=starts tomorrow")
    page.click("text=Add to refills")
    page.click("text=Got it")
    page.click("a:has-text('History')")
    assert "Taken" in page.inner_text("main")
    fits()
    page.goto(f"/app/day/{u.profile.today() + dt.timedelta(days=1)}/")
    assert "21:00" in page.inner_text("main")
    fits()
    assert not page.errors
