"""Meal photos in a real browser (#59), with a pretend Google Drive: from Today to the camera, preview, another one, save, delete,
and checking what an AI app drafted. The pictures are drawn here, never real."""
import datetime as dt
import io
import re

import pytest
from PIL import Image, ImageDraw

from coach import proposals
from coach.hooks import NOTICE_VERSION
from coach.models import CoachSettings
from nutrition import services as meals
from nutrition.models import Meal
from photos import services
from photos.models import MealPhoto
from tests.e2e.test_photos_browser import SIZES, drive_page, fits, google, loaded, member as photo_member  # noqa: F401
from wellness import services as days
from wellness.models import DayEntry

pytestmark = pytest.mark.django_db(transaction=True)


def plate(size=(1600, 1200)):
    """Three shapes on a circle: clearly synthetic."""
    img = Image.new("RGB", size, "#e8e2d6")
    d, (w, h) = ImageDraw.Draw(img), size
    d.ellipse([w * .2, h * .08, w * .8, h * .92], fill="#ffffff", outline="#b9c0c7", width=8)
    d.pieslice([w * .28, h * .2, w * .72, h * .8], 180, 300, fill="#d9b36a")
    d.pieslice([w * .28, h * .2, w * .72, h * .8], 300, 60, fill="#1F7A3A")
    d.pieslice([w * .28, h * .2, w * .72, h * .8], 60, 180, fill="#a65d3a")
    out = io.BytesIO()
    img.save(out, "JPEG")
    return out.getvalue()


def member(google, connect=True):  # noqa: F811
    u = photo_member()
    days.set_enabled(u, ["nutrition", "meal_photos"])
    if connect:
        services.connect(u, google.consent(), google.account, google.address)
    return u


def plan(u, title="Chicken and rice", ago=0):
    return meals.add_meal(u, {"title": title, "time": dt.time(0, 5), "note": "", "label": "Lunch", "recipe": None, "date": u.profile.today() - dt.timedelta(days=ago)})


def choose(page, data, which="first"):
    getattr(page.locator("form[data-p12-photo] input[type=file]"), which).set_input_files({"name": "a.jpg", "mimeType": "image/jpeg", "buffer": data})


def draft(u, e):
    CoachSettings.objects.update_or_create(user=u, defaults={
        "consent_training_at": e.created_at, "consent_provider": "openai", "consent_version": NOTICE_VERSION,
        "features": ["meal_photos:read", "meal_photos:draft"]})
    return proposals.create_feature(u, "mcp", "synthetic-0001", "meal_photos", {"rationale": "I can see rice, chicken and something green. You said it was one plate.", "operations": [
        {"op": "log_meal", "meal_id": e.pk, "photo_ids": [str(p.pk) for p in e.meal_photos.all()], "items": [{"food": "Rice", "portion": "150 g"}, {"food": "Chicken thigh", "portion": "2 pieces", "portion_confirmed": True},
                                                      {"food": "Green beans", "portion": "80 g"}], "not_known": "how much oil was used", "energy_kcal": 600, "protein_g": 40}]})


def test_from_today_to_the_camera_preview_save_and_delete(drive_page, google):  # noqa: F811
    u = member(google)
    e = plan(u)
    page = drive_page(u)
    page.goto("/app/")
    page.click("a[aria-label='Add photo: Chicken and rice']")
    page.wait_for_url(re.compile(rf"/app/meals/{e.pk}/#p12-photos$"))
    save = page.locator("button:has-text('Save photo')")
    assert not save.is_visible()
    choose(page, plate((900, 900)))
    page.wait_for_selector("text=Save this photo, or take another one")
    first = page.locator("img[data-p12-preview]").get_attribute("src")
    assert loaded(page, "img[data-p12-preview]") and first.startswith("blob:") and not google.photos  # nothing is sent yet
    choose(page, plate(), "last")
    page.wait_for_function("old => document.querySelector('img[data-p12-preview]').src !== old", arg=first)
    save.click()
    page.wait_for_selector("text=Photo added.")
    p = MealPhoto.objects.get()
    assert (p.width, p.height) == (1600, 1200) and list(google.photos) == [p.drive_id] and loaded(page, ".p12-photos img") == 1
    assert google.files[p.drive_id]["name"] == f"{e.date} Meal.jpg" and DayEntry.objects.get(pk=e.pk).status == "planned"
    ours = [r for r in page.asked if r.method == "POST" and "googleapis" not in r.url]
    assert ours and all(len(r.post_data_buffer or b"") < 1000 for r in ours)
    page.click("button:has-text('Eaten')")
    page.wait_for_selector(".p12-tag--completed")
    page.click("summary:has-text('Delete photo 1')")
    page.click("button:visible:has-text('Delete for good')")
    page.wait_for_selector("text=Photo deleted.")
    assert not google.photos and not MealPhoto.objects.exists() and not page.errors


def test_something_unplanned_and_an_upload_that_breaks_off(drive_page, google):  # noqa: F811
    page = drive_page(member(google))
    page.goto("/app/meals/")
    page.click("text=Photo of a meal")
    page.click("button:has-text('Snack')")
    page.wait_for_url(re.compile(r"#p12-photos$"))
    assert DayEntry.objects.get().status == "planned"

    def lose(route):  # our server records the photo, and its answer never arrives
        route.fetch()
        route.abort()
    page.route(re.compile(r"/app/meals/\d+/photo/"), lose)
    choose(page, plate())
    page.click("button:has-text('Save photo')")
    page.wait_for_selector("text=don't know yet whether the photo was added")
    page.unroute(re.compile(r"/app/meals/\d+/photo/"))
    page.click("button:has-text('Try again')")
    page.wait_for_selector("text=Photo added.")
    assert MealPhoto.objects.count() == len(google.photos) == 1
    choose(page, b"nope")
    page.click("button:has-text('Save photo')")
    page.wait_for_selector("text=a photo we can read")
    assert not page.locator("button:has-text('Save photo')").is_visible() and len(google.photos) == 1 and not page.errors


def test_the_member_corrects_what_the_ai_drafted(drive_page, google, settings):  # noqa: F811
    settings.PROJECT12_COACH_ENABLED = settings.P12_MCP_ENABLED = True
    u = member(google)
    e = plan(u)
    page = drive_page(u)
    page.goto(f"/app/meals/{e.pk}/")
    choose(page, plate())
    page.click("button:has-text('Save photo')")
    page.wait_for_selector("text=Photo added.")
    page.goto(f"/app/coach/proposal/{draft(u, e).pk}/")
    assert "Rice, about 150 g (estimate)" in page.input_value("[name=eaten]") and page.is_checked("[name=estimated]")
    page.fill("[name=eaten]", "Rice, 200 g\nChicken thigh, 2 pieces")
    page.fill("[name=energy_kcal]", "650")
    page.click("button:has-text('Save what I ate')")
    page.wait_for_selector("text=Approved")
    m = Meal.objects.get(entry=e)
    assert (m.eaten.splitlines(), m.energy_kcal, m.estimated) == (["Rice, 200 g", "Chicken thigh, 2 pieces"], 650, True)
    page.click("a:has-text('The meal')")
    page.wait_for_selector("text=about 650 kcal")
    assert page.is_visible(".p12-tag:has-text('Estimate')") and not page.errors


@pytest.mark.parametrize("size", SIZES.values(), ids=SIZES.keys())
def test_pages_fit_and_targets_are_large_enough(drive_page, google, size, settings):  # noqa: F811
    settings.PROJECT12_COACH_ENABLED = settings.P12_MCP_ENABLED = True
    u = member(google)
    e = plan(u, "A long name for a meal that a member might well give it one day")
    plan(u, "Yesterday", ago=1)
    _t, conn, folder = services.drive_access(u, folder="meal_photos")
    for _ in range(2):
        services.add_meal_photo(u, e.pk, google.put("x", plate(), folder), conn.key, 1600, 1200)
    pk = draft(u, e).pk
    page = drive_page(u, **size)
    for url in ("/app/", "/app/meals/", "/app/meals/photo/", f"/app/meals/{e.pk}/", "/app/meals/preferences/", "/app/profile/features/",
                "/app/profile/ai/consent/", "/app/data/", f"/app/coach/proposal/{pk}/", f"/app/day/{e.date}/"):
        page.goto(url)
        assert fits(page), url
        for b in page.locator("main .p12-btn:visible").all():
            box = b.bounding_box()
            assert box["height"] >= 48 and box["width"] >= 48, url
    assert not page.errors
