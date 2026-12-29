"""Progress photos in a real browser (#31), with a pretend Google Drive (tests/fake_drive.py): connect, add, compare two
months, delete. The pictures are drawn here, never real."""
import datetime as dt
import io
import re
from urllib.parse import parse_qs, urlsplit

import pytest
from PIL import Image, ImageDraw

from conftest import make_user
from photos import drive, services
from photos.models import ProgressPhoto
from tests.fake_drive import FakeDrive
from training import planner
from wellness import services as days
from wellness.models import DayEntry

pytestmark = pytest.mark.django_db(transaction=True)
SIZES = {"narrow": {"viewport": {"width": 320, "height": 640}}, "phone": {},
         "desktop": {"viewport": {"width": 1280, "height": 900}, "is_mobile": False, "has_touch": False}}


@pytest.fixture(autouse=True)
def google(settings, monkeypatch):
    fake = FakeDrive()
    fake.settings(settings)
    monkeypatch.setattr(drive.requests, "request", fake.request)
    return fake


@pytest.fixture
def drive_page(new_page, google):
    """new_page whose browser also gets its Google answers from the stand-in."""
    def make(user, **opts):
        page = new_page(user, **opts)
        page.route("https://www.googleapis.com/**", google.route)
        page.asked = []
        page.on("request", lambda r: page.asked.append(r))
        return page
    return make


def connect(user, google):
    services.connect(user, google.consent(), google.account, google.address)
    conn = services.connection(user)
    return drive.folder(conn, drive.token(conn))


def put(user, google, entry, view, size=(600, 800)):
    conn = services.connection(user)
    drive_id = google.put(f"{entry.date} {view}.jpg", figure(view, size), conn.folder_id)
    return services.add_photo(user, entry.pk, view, drive_id, conn.key, *size)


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


def member(google=None):
    from training import catalog as c
    from training.models import Exercise, ExerciseAlternative
    c.load_catalog(Exercise, ExerciseAlternative)
    u = make_user()
    today = u.profile.today()
    planner.start_plan(u, today - dt.timedelta(days=today.weekday()))
    days.set_enabled(u, ["photos"])
    if google:
        connect(u, google)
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


def test_connect_add_two_months_compare_and_delete(drive_page, google):
    u = member()
    today = u.profile.today()
    page = drive_page(u)

    def consent(route):  # instead of Google's page: the member allows it there and comes back
        answer = route.fetch(max_redirects=0)
        to = urlsplit(answer.headers["location"])
        assert to.netloc == "accounts.google.com"
        route.fulfill(status=302, headers={"Location": f"/app/photos/drive/callback/?state={parse_qs(to.query)['state'][0]}&code=synthetic"})
    page.route("**/drive/connect/", consent)
    exif = Image.Exif()
    exif[0x0112] = 6  # stored lying on its side, as phones do
    exif[0x010F] = "SyntheticCam"
    exif.get_ifd(0x8825).update({1: "N", 2: (10.0, 20.0, 30.0)})
    page.goto("/app/progress/")
    page.click("text=Open photos")
    page.click("button:has-text('Connect Google Drive')")
    page.wait_for_selector("text=Google Drive connected.")
    for day, waist in ((today - dt.timedelta(days=60), 60), (today, 0)):
        page.goto("/app/photos/")
        page.fill("[name=date]", day.isoformat())
        page.click("button:has-text('Add photos')")
        page.wait_for_url(re.compile(r"/check-in/\d+/$"))
        for view in ("Front", "Side", "Back"):
            add(page, view, figure(view, waist=waist))
        assert loaded(page, ".p12-photos img") == 3
    form = page.locator("form[data-p12-photo]")  # only "Another view" is left
    source = figure("Front", (800, 600), exif=exif, comment=b"SyntheticComment")
    assert b"SyntheticCam" in source and b"SyntheticComment" in source
    form.locator("input[type=file]").first.set_input_files({"name": "a.jpg", "mimeType": "image/jpeg", "buffer": source})
    page.wait_for_selector("text=Name the view")
    form.locator("[name=view]").fill("Arms up")
    form.locator("button").click()
    page.wait_for_selector("text=Arms up photo added.")
    p = ProgressPhoto.objects.get(view="Arms up")
    assert (p.width, p.height) == (600, 800)

    # What is in Drive: small, upright, named by day and view, and nothing but pixels. What our server got: no picture.
    [folder] = google.folders
    assert len(google.photos) == 7 and {f["parent"] for f in google.photos.values()} == {folder}
    assert google.photos[p.drive_id]["name"] == f"{today} Arms up.jpg"
    for f in google.photos.values():
        assert len(f["data"]) < 1_000_000 and not any(w in f["data"] for w in (b"Exif", b"Synthetic", b"http://ns.adobe.com"))  # the browser adds its own plain sRGB profile
        with Image.open(io.BytesIO(f["data"])) as img:
            assert img.format == "JPEG" and img.height > img.width and max(img.size) <= 1600
    ours = [r for r in page.asked if r.method == "POST" and "googleapis" not in r.url and "google.com" not in r.url]
    assert ours and all(len(r.post_data_buffer or b"") < 1000 for r in ours)
    assert all("googleapis" not in r.url or "referer" not in r.headers for r in page.asked)

    page.goto("/app/photos/")
    page.locator(".p12-photos img").last.scroll_into_view_if_needed()
    assert loaded(page, ".p12-photos img") == 7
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
    assert p.drive_id not in google.files and ProgressPhoto.objects.count() == 6
    assert not page.errors


def choose(page, data):
    page.locator("form[data-p12-photo] input[type=file]").first.set_input_files({"name": "a.jpg", "mimeType": "image/jpeg", "buffer": data})


def open_today(page):
    page.goto("/app/photos/")
    page.click("button:has-text('Add photos')")
    page.wait_for_url(re.compile(r"/check-in/\d+/$"))


@pytest.mark.parametrize("data,answer", [(b"nope", "a photo we can read"), (figure("Front", (60, 90)), "too small")], ids=["text", "tiny"])
def test_a_file_that_cannot_be_used_is_explained_and_never_sent(drive_page, google, data, answer):
    page = drive_page(member(google))
    open_today(page)
    choose(page, data)
    page.wait_for_selector(f"text={answer}")
    assert not google.photos and not ProgressPhoto.objects.exists() and not page.errors
    choose(page, figure("Front", (600, 800)))  # and the same form still works
    page.wait_for_selector("text=Front photo added.")


def form_for(page, view):
    return page.locator("form[data-p12-photo]", has=page.locator(f"input[name=view][value='{view}']"))


def deletes(google):
    return [c for c in google.calls if c[0] == "DELETE"]


def test_a_refused_photo_is_left_for_the_member_to_clean_up(drive_page, google):
    u = member(google)
    page = drive_page(u)
    open_today(page)
    entry = DayEntry.objects.get()
    put(u, google, entry, "Front")  # added on another device meanwhile
    choose(page, figure("Front", (600, 800)))
    page.wait_for_selector("text=already has a Front photo")
    assert f'"{entry.date} Front.jpg", may still be in the photo folder' in page.inner_text("main")
    assert len(google.photos) == 2 and ProgressPhoto.objects.count() == 1 and not deletes(google)
    page.reload()
    assert not page.locator("text=Try again").count() and not page.errors  # settled: nothing left to try


def test_a_refusal_in_one_tab_never_deletes_what_another_tab_records(drive_page, google, monkeypatch):
    """Two tabs with the same unfinished photo (a duplicated tab copies it). One is refused; before it hears so, the
    other one records the photo."""
    u = member(google)
    first = drive_page(u)
    open_today(first)
    first.route("**/add/", lambda r: r.abort())
    choose(first, figure("Front", (600, 800)))
    first.wait_for_selector("text=don't know yet whether the photo was added")
    kept = first.evaluate("JSON.stringify(sessionStorage)")
    second = first.context.new_page()
    second.route("https://www.googleapis.com/**", google.route)
    second.goto(first.url)
    second.evaluate("s => Object.entries(JSON.parse(s)).forEach(([k, v]) => sessionStorage.setItem(k, v))", kept)
    second.reload()

    def slow(route):
        monkeypatch.setattr(services, "MAX_VIEWS", 0)
        answer = route.fetch()
        monkeypatch.undo()
        monkeypatch.setattr(drive.requests, "request", google.request)
        [drive_id] = google.photos
        services.add_photo(u, DayEntry.objects.get().pk, "Front", drive_id, services.connection(u).key, 600, 800)  # the first tab
        assert answer.status == 400
        route.fulfill(response=answer)
    second.route("**/add/", slow)
    form_for(second, "Front").locator("button:has-text('Try again')").click()
    second.wait_for_selector("text=A check-in can have 0 photos")
    second.unroute("**/add/")
    p = ProgressPhoto.objects.get()
    assert list(google.photos) == [p.drive_id] and not deletes(google)
    for page in (first, second):
        page.unroute("**/add/")
        page.reload()
        assert loaded(page, ".p12-photos img") == 1 and not page.locator("text=Try again").count()


@pytest.mark.parametrize("account", ["perm-1", "perm-2"])
def test_an_old_tab_never_deletes_anything_after_connecting_again(drive_page, google, account):
    """The photo was sent with an earlier connection; another tab has connected Drive again since."""
    u = member(google)
    page = drive_page(u)
    open_today(page)
    page.route("**/add/", lambda r: r.abort())
    choose(page, figure("Front", (600, 800)))
    page.wait_for_selector("text=don't know yet whether the photo was added")
    page.unroute("**/add/")
    google.account = account
    connect(u, google)
    files = set(google.files)
    form_for(page, "Front").locator("button:has-text('Try again')").click()
    page.wait_for_selector("text=connected again meanwhile")
    assert "may still be in the photo folder" in page.inner_text("main")
    assert set(google.files) == files and not deletes(google) and not ProgressPhoto.objects.exists()
    page.reload()
    choose(page, figure("Front", (600, 800)))  # and the page works with the new connection
    page.wait_for_selector("text=Front photo added.")


def test_a_lost_answer_after_recording_keeps_the_photo_and_makes_no_second_one(drive_page, google):
    page = drive_page(member(google))
    open_today(page)

    def lose(route):  # our server records the photo, and its answer never arrives
        route.fetch()
        route.abort()
    page.route("**/add/", lose)
    choose(page, figure("Front", (600, 800)))
    form = form_for(page, "Front")
    form.locator("text=don't know yet whether the photo was added").wait_for()
    assert form.locator("input[type=file]").first.is_disabled()
    p = ProgressPhoto.objects.get()
    page.unroute("**/add/")
    form.locator("button").click()
    page.wait_for_selector("text=Front photo added.")
    assert ProgressPhoto.objects.get() == p and list(google.photos) == [p.drive_id]
    page.route("**/add/", lose)
    choose(page, figure("Side", (600, 800)))
    page.wait_for_selector("text=don't know yet whether the photo was added")
    page.reload()  # instead of trying again
    assert loaded(page, ".p12-photos img") == 2
    assert not page.locator("text=Try again").count() and len(google.photos) == 2 and not page.errors


def test_an_upload_without_an_answer_is_sent_again_under_the_same_id(drive_page, google):
    page = drive_page(member(google))
    open_today(page)
    broken = []

    def lose(route):  # Google keeps the file, and its answer never arrives
        r = route.request
        if r.method == "POST" and not broken:
            broken.append(google.answer("POST", r.url, r.headers, raw=r.post_data_buffer, content_type=r.headers["content-type"])[0])
            return route.abort()
        return google.route(route)
    page.route("https://www.googleapis.com/upload/**", lose)
    choose(page, figure("Front", (600, 800)))
    page.wait_for_selector("text=don't know yet whether the photo arrived")
    assert broken == [200] and len(google.photos) == 1 and not ProgressPhoto.objects.exists()
    form_for(page, "Front").locator("button").click()
    page.wait_for_selector("text=Front photo added.")
    assert list(google.photos) == [ProgressPhoto.objects.get().drive_id] and not page.errors


@pytest.mark.parametrize("arrived", [True, False])
def test_an_unfinished_upload_can_be_settled_after_loading_the_page_again(drive_page, google, arrived):
    page = drive_page(member(google))
    open_today(page)

    def lose(route):
        r = route.request
        if arrived and r.method == "POST":
            google.answer("POST", r.url, r.headers, raw=r.post_data_buffer, content_type=r.headers["content-type"])
        return route.abort() if r.method == "POST" else google.route(route)
    page.route("https://www.googleapis.com/upload/**", lose)
    choose(page, figure("Front", (600, 800)))
    page.wait_for_selector("text=don't know yet whether the photo arrived")
    page.unroute("https://www.googleapis.com/upload/**")
    page.reload()
    form = form_for(page, "Front")
    form.locator("text=Press Try again to finish").wait_for()
    form.locator("button").click()
    page.wait_for_selector("text=Front photo added." if arrived else "text=isn't in your photo folder")
    assert ProgressPhoto.objects.count() == len(google.photos) == int(arrived) and not page.errors
    if not arrived:
        choose(page, figure("Front", (600, 800)))  # the form is ready for it again
        page.wait_for_selector("text=Front photo added.")


def test_a_session_that_ended_is_never_taken_for_a_yes(drive_page, google):
    u = member(google)
    page = drive_page(u)
    open_today(page)
    here = page.url
    cookies = page.context.cookies()

    def signed_out(route):  # between the upload and the record
        page.context.clear_cookies(name="sessionid")
        route.continue_(headers={k: v for k, v in route.request.headers.items() if k != "cookie"} | {
            "cookie": "; ".join(f"{c['name']}={c['value']}" for c in cookies if c["name"] != "sessionid")})
    page.route("**/add/", signed_out)
    choose(page, figure("Front", (600, 800)))
    page.wait_for_selector("text=You may be signed out")
    assert len(google.photos) == 1 and not ProgressPhoto.objects.exists()
    page.unroute("**/add/")
    page.context.add_cookies(cookies)  # signed in again, in the same tab
    page.goto(here)
    form_for(page, "Front").locator("button:has-text('Try again')").click()
    page.wait_for_selector("text=Front photo added.")
    assert ProgressPhoto.objects.count() == len(google.photos) == 1


def test_missing_photos_and_ended_access_are_explained(drive_page, google):
    u = member(google)
    entry = DayEntry.objects.create(user=u, module="photos", title="Photo check-in", date=u.profile.today())
    gone, there = put(u, google, entry, "Front"), put(u, google, entry, "Side")
    del google.files[gone.drive_id]
    page = drive_page(u)
    google.live.clear()  # the stored token has run out: the page gets a new one by itself
    page.goto(f"/app/photos/check-in/{entry.pk}/")
    page.wait_for_selector("text=Google can't find this photo")
    assert loaded(page, f"img[data-p12-photo-id='{there.drive_id}']") == 1
    google.end()
    page.reload()
    page.wait_for_selector("text=connected any more")
    page.goto("/app/photos/")
    page.wait_for_selector("text=Connect Google Drive again")
    assert not page.errors


@pytest.mark.parametrize("size", SIZES.values(), ids=SIZES.keys())
def test_pages_fit_and_targets_are_large_enough(drive_page, google, size):
    u = member(google)
    today = u.profile.today()
    for ago in (60, 0):
        e = DayEntry.objects.create(user=u, module="photos", title="Photo check-in", date=today - dt.timedelta(days=ago), note="A synthetic note " * 6)
        for view in ("Front", "Side", "A long name for a view of my own choice"):
            put(u, google, e, view)
    services.set_schedule(u, 4, today)
    page = drive_page(u, **size)
    urls = ("/app/", "/app/plan/", "/app/progress/", "/app/data/", "/app/photos/", "/app/photos/repeat/", "/app/photos/compare/",
            f"/app/photos/check-in/{e.pk}/")
    for url in urls:
        page.goto(url)
        assert fits(page), url
    for b in page.locator("main .p12-btn:visible").all():
        assert b.bounding_box()["height"] >= 48
    services.disconnect(u)
    for url in urls[4:]:
        page.goto(url)
        assert fits(page), url
    assert not page.errors


@pytest.mark.parametrize("size", SIZES.values(), ids=SIZES.keys())
def test_messages_line_up_with_the_page_and_only_failures_look_like_one(drive_page, google, size):
    u = member(google)
    page = drive_page(u, **size)

    def message(kind, text):
        m = page.locator(f".p12-messages .{kind}", has_text=text)
        m.wait_for()
        page.wait_for_load_state()  # the message can be there before the page's styles are
        return m.bounding_box()
    page.goto("/app/photos/")
    page.fill("[name=date]", (u.profile.today() - dt.timedelta(days=1)).isoformat())
    page.click("button:has-text('Add photos')")
    page.click("summary:has-text('Delete this check-in')")
    page.click("button:visible:has-text('Delete for good')")
    box, panel = message("p12-note", "Check-in deleted"), page.locator("main .p12-panel").first.bounding_box()
    assert abs(box["x"] - panel["x"]) <= 1 and abs(box["width"] - panel["width"]) <= 1 and fits(page)
    google.fails = {("POST", "/revoke"): 500}
    page.click("summary:has-text('Disconnect')")
    page.click("button:has-text('Disconnect Google Drive')")
    message("p12-alert", "still connected here")
    assert fits(page) and not page.errors
