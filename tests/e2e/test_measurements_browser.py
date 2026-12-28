"""Measurements in a real browser (#28): turn on, baseline and follow-up, compare, correct, remind. Synthetic data only."""
import datetime as dt
import re

import pytest
from django.utils import timezone

from conftest import make_user
from health.models import HealthSample
from measurements.models import CustomMeasure, Reading
from training import planner
from wellness import services as wellness
from wellness.models import DayEntry

pytestmark = pytest.mark.django_db(transaction=True)
SIZES = {"narrow": {"viewport": {"width": 320, "height": 640}}, "phone": {},
         "desktop": {"viewport": {"width": 1280, "height": 900}, "is_mobile": False, "has_touch": False}}


def member():
    from training import catalog as c
    from training.models import Exercise, ExerciseAlternative
    u = make_user()
    c.load_catalog(Exercise, ExerciseAlternative)
    today = u.profile.today()
    planner.start_plan(u, today - dt.timedelta(days=today.weekday()))
    return u


def fits(page):
    return page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1")


def test_baseline_follow_up_correct_and_switch_units(new_page):
    u = member()
    page = new_page(u)
    page.goto("/app/progress/")
    assert page.locator("text=Measurements and screenings").count() == 0
    page.goto("/app/profile/features/")
    page.click("text=Body measurements and health screenings")
    page.click("button:has-text('Save')")
    page.goto("/app/progress/")
    page.click("text=Measurements and screenings")

    for ago, waist in ((30, "96.5"), (0, "49")):
        page.click("text=Add measurements")
        page.fill("[name=waist]", waist)
        page.fill("[name=date]", (u.profile.today() - dt.timedelta(days=ago)).isoformat())
        page.click("button:has-text('Save')")
        page.wait_for_selector("h1:has-text('Waist')")
        page.click("text=← Measurements")
    page.click("a:has-text('Waist')")
    assert "−47.5" in page.inner_text(".p12-compare")
    page.locator("a:has-text('Correct')").first.click()  # a slip of the finger: 94, not 49
    page.fill("[name=waist]", "94")
    page.click("button:has-text('Save')")
    page.wait_for_selector(".p12-compare >> text=−2.5")
    assert page.locator("section[aria-label=Trend] svg circle[fill='var(--p12-blue)']").count() == 2
    page.click("button[value='in']")
    page.wait_for_selector("text=recorded as 94 cm")
    assert sorted(Reading.objects.values_list("unit", flat=True)) == ["cm", "cm"]
    assert not page.errors


def test_reminder_from_today_to_saved_values(new_page):
    u = member()
    wellness.set_enabled(u, ["measurements"])
    page = new_page(u)
    page.goto("/app/progress/measurements/")
    page.click("text=Add a repeat reminder")
    page.fill("[name=title]", "Blood pressure check")
    page.select_option("[name=group]", "blood-pressure")
    page.click("button:has-text('Save')")
    page.wait_for_selector("text=Every 2 weeks")
    page.goto("/app/")
    page.click("a[aria-label='Add values: Blood pressure check']")
    page.fill("[name=blood_pressure]", "128")
    page.fill("[name=blood_pressure_2]", "82")
    page.click("button:has-text('Save')")
    page.wait_for_url(re.compile(r"/app/$"))
    page.wait_for_selector(".p12-agenda .p12-tag--completed")
    assert DayEntry.objects.filter(status="done").count() == 1
    assert (Reading.objects.get().value, Reading.objects.get().value2) == (128, 82)
    assert not page.errors


@pytest.mark.parametrize("size", SIZES.values(), ids=SIZES)
def test_every_page_fits_with_full_data(new_page, size):
    u = member()
    wellness.set_enabled(u, ["measurements"])
    today = u.profile.today()
    neck = CustomMeasure.objects.create(user=u, name="Neck circumference just below the collar line", unit="centimetres")
    for i in range(4):
        d = today - dt.timedelta(days=21 * i)
        for metric, value, value2, unit in (("weight", 83 + i, None, "kg"), ("waist", 94 + i, None, "cm"), ("blood_pressure", 124 + i, 80 + i, "mmHg"),
                                            ("cholesterol_total", 5, None, "mmol/L")):
            Reading.objects.create(user=u, metric=metric, value=value, value2=value2, unit=unit, date=d, source="Synthetic clinic with a long name",
                                   reported_range="under 5.0 as printed" if metric == "cholesterol_total" else "", note="synthetic")
        Reading.objects.create(user=u, custom=neck, value=39, unit=neck.unit, date=d)
        start = timezone.now() - dt.timedelta(days=21 * i + 10)
        HealthSample.objects.create(user=u, kind="weight", external_id=f"r{i}", source="com.example.smart.scale", start=start, value=83400 + 700 * i,
                                    local_date=start.date())
    r = Reading.objects.filter(metric="cholesterol_total").first()
    page = new_page(u, **size)
    base = "/app/progress/measurements/"
    for path in ("", "add/body/", "add/blood-pressure/", "add/cholesterol/", "custom/new/", f"custom/{neck.pk}/", f"custom/{neck.pk}/add/",
                 "weight/", "blood_pressure/", "cholesterol_total/", f"value/{r.pk}/", "repeat/new/"):
        assert page.goto(base + path).status == 200, path
        assert fits(page), path
    page.goto(base + "weight/")
    assert "Health Connect, com.example.smart.scale" in page.inner_text("main")
    for b in page.locator(".p12-segment a, .p12-segment button").all():
        assert b.bounding_box()["height"] >= 48
    assert not page.errors
