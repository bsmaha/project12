"""The optional features together in a real browser (#27): every page with everything on, a file with meals and supplements imported, and
an AI draft approved. The provider is a fake transport and all data is synthetic. P12_SHOTS=<dir> saves screenshots."""
import base64
import datetime as dt
import json
import os
import re
from decimal import Decimal

import pytest

from coach import provider
from measurements import services as measurements
from nutrition import services as nutrition
from nutrition.models import ShoppingItem
from photos import services as photos
from supplements import services as supplements
from supplements.models import Supplement
from training import planner
from training.models import ScheduledSession
from wellness import exchange, services
from wellness.models import DayEntry
from wellness.modules import CODES

from test_browser import no_overflow, trainee
from test_coach_browser import Fake
from test_photos_browser import figure

pytestmark = pytest.mark.django_db(transaction=True)
DESKTOP = {"viewport": {"width": 1280, "height": 900}, "is_mobile": False, "has_touch": False}
SIZES = {"narrow": {"viewport": {"width": 320, "height": 640}}, "phone": {}, "desktop": DESKTOP}
SHOTS = os.environ.get("P12_SHOTS")
DAY = dt.timedelta(days=1)


@pytest.fixture(autouse=True)
def setup(settings, tmp_path):
    settings.P12_PHOTOS_DIR = str(tmp_path / "photos")
    settings.PROJECT12_COACH_ENABLED = True
    settings.COACH_SECRET = base64.b64encode(b"k" * 32).decode()


def shot(page, name):
    if SHOTS:
        size = page.viewport_size
        page.set_viewport_size({**size, "height": max(size["height"], page.evaluate("document.documentElement.scrollHeight"))})  # keeps bars at the bottom
        page.screenshot(path=os.path.join(SHOTS, f"{name}.png"))
        page.set_viewport_size(size)


def view(size):
    return {**SIZES[size], **({"device_scale_factor": 2} if SHOTS else {})}


def filled():
    """A member who uses all five features."""
    from django.core.files.uploadedfile import SimpleUploadedFile
    u, _ = trainee()
    today = u.profile.today()
    services.set_enabled(u, CODES)
    soup = nutrition.save_recipe(u, None, {"title": "Lentil soup", "servings": 4, "minutes": 35, "ingredients": "300 g red lentils\n2 carrots", "instructions": "Simmer."})
    meal = {"title": "Lentil soup", "date": today, "time": dt.time(18, 30), "note": "", "label": "Dinner", "recipe": soup}
    nutrition.add_meal(u, meal, every=7)
    s = supplements.create(u, "7b0c8c0e-0000-4000-8000-000000000001", {
        "name": "Sample D", "form": "capsule", "strength": Decimal("25"), "strength_unit": "mcg", "quantity": Decimal("1"), "instructions": "With food",
        "notes": "", "repeat": "daily", "weekdays": [], "every": None, "start_date": today, "end_date": None, "slots": ["08:00"], "stock": Decimal("60")})
    supplements.set_refill(u, s.pk, True)
    for ago, value in ((28, "92"), (0, "90.5")):
        measurements.save_new(u, [{"metric": "waist", "custom": None, "value": Decimal(value), "value2": None, "unit": "cm", "reported_range": "", "fasting": ""}],
                              {"date": today - ago * DAY, "time": None, "source": "", "note": ""})
    services.add(u, "measurements", title="Measure waist", date=today + DAY)
    check_in = DayEntry.objects.create(user=u, module="photos", title="Photo check-in", date=today)
    photos.add_photo(u, check_in.pk, "Front", SimpleUploadedFile("x.jpg", figure("Front", (600, 800)), content_type="image/jpeg"))
    return u


@pytest.mark.parametrize("size", SIZES)
def test_everything_on_works_on_every_screen_size(new_page, size, settings):
    settings.P12_FULL_BODY = True
    u = filled()
    page = new_page(u, **view(size))
    for name, url in (("today", "/app/"), ("plan", "/app/plan/"), ("day", f"/app/day/{u.profile.today()}/"), ("meals", "/app/meals/"),
                      ("supplements", "/app/supplements/"), ("measurements", "/app/progress/measurements/"), ("photos", "/app/photos/"),
                      ("full-body", "/app/profile/full-body/"), ("features", "/app/profile/features/"), ("reminders", "/app/profile/reminders/"),
                      ("data", "/app/data/"), ("ai", "/app/profile/ai/consent/")):
        assert page.goto(url).status == 200, url
        assert no_overflow(page), url
        shot(page, f"{size}-{name}")
    assert not page.errors
    page.goto("/app/")
    for title in ("Lentil soup", "Sample D", "Photo check-in"):
        assert title in page.inner_text(".p12-agenda")
    page.click("button:has-text('Start workout')")  # the workout starts as it always did
    page.wait_for_url(re.compile(r"/exercise/"))
    assert not page.errors


@pytest.mark.parametrize("size", SIZES)
def test_import_a_file_preview_and_approve(new_page, size, tmp_path):
    u, _ = trainee()
    today = u.profile.today()
    services.set_enabled(u, ["nutrition", "supplements"])
    workouts = list(ScheduledSession.objects.values())
    file = tmp_path / "ideas.json"
    file.write_text(json.dumps(exchange.example(today + DAY)))
    page = new_page(u, **view(size))
    page.goto("/app/data/")
    page.set_input_files("input[type=file]", str(file))
    page.click("button:has-text('Upload and preview')")
    page.wait_for_selector("h1:has-text('Review import')")
    text = page.inner_text("main")
    assert "Lentil soup" in text and "Sample supplement" in text and "This feature is off" in text and "nothing has changed yet" in text
    assert no_overflow(page) and not DayEntry.objects.exists()
    shot(page, f"{size}-import")
    page.locator("section", has_text="Goal").get_by_label("Import this part").uncheck()
    page.click("button.p12-btn--primary:has-text('Import')")
    page.wait_for_url(re.compile(r"/app/data/"))
    assert DayEntry.objects.filter(module="nutrition", title="Baked potatoes and salad", date=today + 2 * DAY, status="planned").exists()
    assert Supplement.objects.get().name == "Sample supplement"
    assert list(ScheduledSession.objects.values()) == workouts
    page.set_input_files("input[type=file]", str(file))  # the same file again adds nothing
    page.click("button:has-text('Upload and preview')")
    page.wait_for_selector("h1:has-text('Review import')")
    assert page.inner_text("main").count("Nothing new.") >= 2
    assert not page.errors


def test_share_meals_ask_and_approve_a_draft(new_page, monkeypatch):
    u = filled()
    in_two_days = u.profile.today() + 2 * DAY
    fake = Fake({"title": "Two easy dinners", "evidence": [], "went_well": [], "cant_tell": [], "suggestions": ["Cook once, eat twice."],
                 "safety_concern": False, "proposal": None,
                 "feature_draft": {"module": "nutrition", "rationale": "Quick meals for your training days.", "operations": [
                     {"op": "add_meal", "date": in_two_days.isoformat(), "time": "18:30", "label": "Dinner", "title": "Baked potatoes and salad",
                      "recipe_id": None, "idea": "With beans."},
                     {"op": "add_meal", "date": in_two_days.isoformat(), "time": None, "label": None, "title": "Fasting day", "recipe_id": None, "idea": None}]}})
    monkeypatch.setattr(provider, "transport", fake)
    page = new_page(u, **view("phone"))
    page.goto("/app/profile/ai/key/")
    page.get_by_label("API key").fill("sk-test-" + "x" * 24 + "WXYZ")
    page.get_by_role("button", name="Save and test").click()
    names = [s.get_attribute("aria-label") for s in page.get_by_role("switch").all()]
    assert len([n for n in names if n.startswith("Allow:")]) == 6
    assert not any(s.is_checked() for s in page.locator("input[name=features]").all())
    page.get_by_role("switch", name="Share training summary").locator("xpath=..").click()
    for code in ("nutrition:read", "nutrition:draft"):
        page.locator(f"input[value='{code}']").locator("xpath=..").click()
    shot(page, "ai-consent")
    page.get_by_role("button", name="Agree and continue").click()
    page.locator("#p12-question").fill("What could I cook?")
    page.get_by_role("button", name="Ask", exact=True).click()
    page.wait_for_selector("text=Two easy dinners")
    shot(page, "ai-answer")
    assert not DayEntry.objects.filter(title="Baked potatoes and salad").exists()
    page.locator("a[href*='/proposal']").first.click()
    page.wait_for_selector("text=What would change")
    assert "only suggest meals" in page.inner_text("section:has-text('Left out')") and no_overflow(page)
    shot(page, "ai-draft")
    page.get_by_role("button", name="Approve change").click()
    page.wait_for_selector("text=Approved")
    assert DayEntry.objects.get(title="Baked potatoes and salad").date == in_two_days
    assert not DayEntry.objects.filter(title="Fasting day").exists() and planner.latest_version(u).number == 1
    assert not page.errors


def test_refills_can_be_put_on_the_shopping_list(new_page):
    u = filled()
    page = new_page(u, **view("phone"))
    page.goto("/app/meals/shopping/")
    assert "Sample D" in page.inner_text("main") and not ShoppingItem.objects.filter(name="Sample D").exists()
    shot(page, "shopping")
    page.locator("form", has=page.locator("input[name=item][value='Sample D']")).locator("button").click()
    page.wait_for_load_state()
    assert ShoppingItem.objects.filter(name="Sample D").exists() and not page.errors
