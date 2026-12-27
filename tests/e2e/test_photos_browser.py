"""Progress photos in a real browser (#31): add, compare two months, delete. The pictures are drawn here, never real."""
import datetime as dt
import io
import re

import pytest
from PIL import Image, ImageDraw

from conftest import make_user
from photos import services, storage
from photos.models import ProgressPhoto
from training import planner
from wellness import services as days
from wellness.models import DayEntry

pytestmark = pytest.mark.django_db(transaction=True)
SIZES = {"narrow": {"viewport": {"width": 320, "height": 640}}, "phone": {},
         "desktop": {"viewport": {"width": 1280, "height": 900}, "is_mobile": False, "has_touch": False}}


@pytest.fixture(autouse=True)
def folder(settings, tmp_path):
    settings.P12_PHOTOS_DIR = str(tmp_path / "photos")


def figure(view, size=(3000, 4000), waist=0, **save):
    """A stick-and-block figure: clearly synthetic."""
    img = Image.new("RGB", size, "#dfe7ee")
    d = ImageDraw.Draw(img)
    w, h = size
    half = {"Side": .09}.get(view, .16) * w + waist
    d.ellipse([w * .42, h * .12, w * .58, h * .24], fill="#5b6b7a")
    d.rounded_rectangle([w / 2 - half, h * .26, w / 2 + half, h * .58], 60, fill="#0057B7" if view != "Back" else "#1F7A3A")
    d.rectangle([w * .42, h * .58, w * .48, h * .9], fill="#5b6b7a")
    d.rectangle([w * .52, h * .58, w * .58, h * .9], fill="#5b6b7a")
    out = io.BytesIO()
    img.save(out, "JPEG", **save)
    return out.getvalue()


def member():
    from training import catalog as c
    from training.models import Exercise, ExerciseAlternative
    c.load_catalog(Exercise, ExerciseAlternative)
    u = make_user()
    today = u.profile.today()
    planner.start_plan(u, today - dt.timedelta(days=today.weekday()))
    days.set_enabled(u, ["photos"])
    return u


def fits(page):
    return page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1")


def loaded(page, selector):
    page.wait_for_function("s => [...document.querySelectorAll(s)].every(i => i.complete && i.naturalWidth > 0)", arg=selector)
    return page.locator(selector).count()


def add(page, view, data):
    form = page.locator("form[data-p12-photo]", has=page.locator(f"input[name=view][value='{view}']"))
    form.locator("input[type=file]").last.set_input_files({"name": "IMG_0001.jpg", "mimeType": "image/jpeg", "buffer": data})
    page.wait_for_selector(f"text={view} photo added.")


def test_add_two_months_compare_and_delete(new_page):
    u = member()
    today = u.profile.today()
    page = new_page(u)
    sent = []
    page.on("request", lambda r: sent.append(int(r.headers.get("content-length", 0))) if r.url.endswith("/add/") else None)
    exif = Image.Exif()
    exif[0x0112] = 6  # stored lying on its side, as phones do
    page.goto("/app/progress/")
    page.click("text=Open photos")
    for day, waist in ((today - dt.timedelta(days=60), 60), (today, 0)):
        page.goto("/app/photos/")
        page.fill("[name=date]", day.isoformat())
        page.click("button:has-text('Add photos')")
        page.wait_for_url(re.compile(r"/check-in/\d+/$"))
        for view in ("Front", "Side", "Back"):
            add(page, view, figure(view, waist=waist))
        assert loaded(page, ".p12-photos img") == 3
    assert len(sent) == 6 and max(sent) < 1_000_000  # shrunk on the phone
    form = page.locator("form[data-p12-photo]")  # only "Another view" is left
    form.locator("input[type=file]").first.set_input_files({"name": "a.jpg", "mimeType": "image/jpeg", "buffer": figure("Front", (800, 600), exif=exif)})
    page.wait_for_selector("text=Name the view")
    form.locator("[name=view]").fill("Arms up")
    form.locator("button").click()
    page.wait_for_selector("text=Arms up photo added.")
    p = ProgressPhoto.objects.get(view="Arms up")
    assert (p.width, p.height) == (600, 800)

    page.goto("/app/photos/")
    page.click("text=Compare two dates")
    assert loaded(page, ".p12-photocmp__pair img") == 2
    page.click(".p12-photocmp__views >> text=Side")
    assert loaded(page, ".p12-photocmp__pair img[alt^='Side']") == 2
    left, right = (f.bounding_box() for f in page.locator(".p12-photocmp__pair figure").all())
    assert left["y"] == right["y"] and left["width"] == right["width"] > 180

    page.goto(f"/app/photos/check-in/{p.entry_id}/")
    page.click("summary:has-text('Delete Arms up photo')")
    page.click("button:visible:has-text('Delete for good')")
    page.wait_for_selector("text=Arms up photo deleted.")
    assert not storage.path(p.pk).exists() and ProgressPhoto.objects.count() == 6
    assert not page.errors


def test_a_file_that_is_not_a_photo_is_explained(new_page):
    page = new_page(member())
    page.goto("/app/photos/")
    page.click("button:has-text('Add photos')")
    page.locator("form[data-p12-photo] input[type=file]").first.set_input_files({"name": "a.jpg", "mimeType": "image/jpeg", "buffer": b"nope"})
    page.wait_for_selector("text=a photo we can read")
    assert not ProgressPhoto.objects.exists() and not page.errors


def test_adding_works_without_javascript(new_page):
    page = new_page(member(), java_script_enabled=False)
    page.goto("/app/photos/")
    page.click("button:has-text('Add photos')")
    form = page.locator("form[data-p12-photo]").first
    form.locator("input[type=file]").last.set_input_files({"name": "a.jpg", "mimeType": "image/jpeg", "buffer": figure("Front", (600, 800))})
    form.locator("button").click()
    page.wait_for_selector("text=Front photo added.")


@pytest.mark.parametrize("size", SIZES.values(), ids=SIZES.keys())
def test_pages_fit_and_targets_are_large_enough(new_page, size):
    from django.core.files.uploadedfile import SimpleUploadedFile
    u = member()
    today = u.profile.today()
    for ago in (60, 0):
        e = DayEntry.objects.create(user=u, module="photos", title="Photo check-in", date=today - dt.timedelta(days=ago), note="A synthetic note " * 6)
        for view in ("Front", "Side", "A long name for a view of my own choice"):
            services.add_photo(u, e.pk, view, SimpleUploadedFile("a.jpg", figure(view, (600, 800))))
    services.set_schedule(u, 4, today)
    page = new_page(u, **size)
    for url in ("/app/", "/app/plan/", "/app/progress/", "/app/data/", "/app/photos/", "/app/photos/repeat/", "/app/photos/compare/",
                f"/app/photos/check-in/{e.pk}/"):
        page.goto(url)
        assert fits(page), url
    for b in page.locator("main .p12-btn:visible").all():
        assert b.bounding_box()["height"] >= 48
    assert not page.errors
