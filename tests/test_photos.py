"""Progress photos (#31), kept in a pretend Google Drive (fake_drive.py). No real photo or account is ever used."""
import datetime as dt
import json
import os
import threading
import uuid
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import pytest
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from conftest import make_user
from photos import drive, services
from photos.models import DriveConnection, PhotoSchedule, ProgressPhoto
from tests.fake_drive import FakeDrive
from wellness import services as days
from wellness.models import DayEntry, ModuleSetting

pytestmark = pytest.mark.django_db
SIZE = {"width": 300, "height": 400}


@pytest.fixture(autouse=True)
def google(settings, monkeypatch):
    fake = FakeDrive()
    fake.settings(settings)
    monkeypatch.setattr(drive.requests, "request", fake.request)
    return fake


def connect(user, google):
    services.connect(user, google.consent(), google.account, google.address)
    conn = services.connection(user)
    drive.folder(conn, drive.token(conn))
    return services.connection(user)


@pytest.fixture
def member(planned_user, google):
    days.set_enabled(planned_user, ["photos"])
    connect(planned_user, google)
    return planned_user


@pytest.fixture
def commit(django_capture_on_commit_callbacks):
    return lambda: django_capture_on_commit_callbacks(execute=True)


def check_in(user, ago=0, **kw):
    return DayEntry.objects.create(**{"user": user, "module": "photos", "title": "Photo check-in",
                                      "date": user.profile.today() - dt.timedelta(days=ago), **kw})


def photo(user, google, view="Front", ago=0, entry=None):
    """What the browser does: the file into Drive, then its record here."""
    e = entry or check_in(user, ago)
    return services.add_photo(user, e.pk, view, in_drive(user, google, f"{e.date} {view}.jpg"), services.connection(user).key, **SIZE)


def in_drive(user, google, name="x.jpg"):
    conn = services.connection(user)
    return google.put(name, b"\xff\xd8 synthetic", conn.folder_id, owner=conn.account_id)


def sent(view, user=None, google=None, drive_id=None):
    """What photos.js posts. With `google`: after it has put the file there."""
    conn = services.connection(user) if user else None
    return {"view": view, "drive_id": drive_id or (in_drive(user, google) if google else "file_000000000000"),
            "key": conn.key if conn else uuid.uuid4(), **SIZE}


def body(r):
    return r.content.decode()


def unescape(r):
    return body(r).replace("&#x27;", "'")


# ---- adding -----------------------------------------------------------------------------------------------------------

def test_front_side_back_and_own_view_make_one_done_check_in(member, client_for, google):
    c = client_for(member)
    today = member.profile.today().isoformat()
    r = c.post(reverse("photos:new"), {"date": today})
    assert c.post(reverse("photos:new"), {"date": today})["Location"] == r["Location"]  # one a day
    e = DayEntry.objects.get()
    assert e.status == "planned" and r["Location"] == reverse("photos:checkin", args=[e.pk])
    for view in ("front", "Side", " BACK ", "Arms  up"):
        c.post(reverse("photos:add", args=[e.pk]), sent(view, member, google))
    e.refresh_from_db()
    assert e.status == "done" and {p.view for p in e.photos.all()} == {"Front", "Side", "Back", "Arms up"}
    page = body(c.get(reverse("photos:checkin", args=[e.pk])))
    assert page.index("<figcaption>Front") < page.index("<figcaption>Side") < page.index("<figcaption>Back") < page.index("<figcaption>Arms up")


def test_a_check_in_without_photos_is_fine(member, client_for):
    c = client_for(member)
    e = check_in(member)
    c.post(reverse("wellness:record", args=[e.pk]), {"status": "done"})
    page = body(c.get(reverse("photos:journal")))
    assert "No photos." in page
    check_in(member, ago=7)  # planned, passed, nothing added: simply not in the journal
    assert body(c.get(reverse("photos:journal"))).count("No photos.") == 1


def test_a_second_photo_for_a_view_never_replaces_the_first(member, client_for, google):
    p = photo(member, google)
    r = client_for(member).post(reverse("photos:add", args=[p.entry_id]), sent("FRONT", member, google))
    assert r.status_code == 400 and r.json()["refused"] and r.json()["leftover"] and "already has a Front photo" in r.json()["error"]
    assert ProgressPhoto.objects.get() == p
    for view, drive_id in (("Front", "file_other"), ("Side", p.drive_id)):
        with pytest.raises(IntegrityError), transaction.atomic():
            ProgressPhoto.objects.create(entry=p.entry, view=view, drive_id=drive_id, width=1, height=1)


def test_no_photos_on_a_later_day_and_at_most_ten_views(member, google, monkeypatch):
    with pytest.raises(services.Refused, match="later day"):
        photo(member, google, ago=-1)
    e = photo(member, google).entry
    monkeypatch.setattr(services, "MAX_VIEWS", 1)
    with pytest.raises(services.Refused, match="can have 1"):
        photo(member, google, "Side", entry=e)


@pytest.mark.parametrize("change", [{"drive_id": "../../about"}, {"drive_id": "a" * 200}, {"drive_id": ""}, {"width": "0"}, {"height": "99999"}, {"width": "x"}, {"key": "x"}])
def test_only_something_that_can_be_a_drive_photo_is_recorded(member, client_for, change):
    e = check_in(member)
    assert client_for(member).post(reverse("photos:add", args=[e.pk]), sent("Front", member) | change).status_code == 400
    assert "short name" in client_for(member).post(reverse("photos:add", args=[e.pk]), sent("  ", member)).json()["error"]
    e.refresh_from_db()
    assert e.status == "planned" and not ProgressPhoto.objects.exists()


# ---- the server never has a photo ------------------------------------------------------------------------------------------

def test_the_server_takes_no_photo_and_nothing_here_writes_one(member, client_for, google):
    from django.core.files.uploadedfile import SimpleUploadedFile
    e = check_in(member)
    r = client_for(member).post(reverse("photos:add", args=[e.pk]), {"view": "Front", "photo": SimpleUploadedFile("x.jpg", b"synthetic")})
    assert r.status_code == 400 and not ProgressPhoto.objects.exists()
    page = body(client_for(member).get(reverse("photos:checkin", args=[e.pk])))
    assert "multipart" not in page and 'type="file" name=' not in page  # even without the script, the form has no file to send
    root = Path(services.__file__).parent
    for f in root.rglob("*.py"):
        text = f.read_text()
        assert "request.FILES" not in text and "FileField" not in text and "ImageField" not in text and "default_storage" not in text and "open(" not in text.replace("Image.open(io.BytesIO", ""), f


def test_an_oversized_upload_is_dropped_while_it_arrives(member, client_for, settings):
    from django.core.files.uploadedfile import SimpleUploadedFile
    settings.P12_MAX_UPLOAD_BYTES = 100_000
    r = client_for(member).post(reverse("data:import_upload"), {"file": SimpleUploadedFile("x.json", b"x" * 100_001)})
    assert "Choose a .json file" in body(r)


# ---- connecting Google Drive -------------------------------------------------------------------------------------------------

def start(c):
    """Press Connect; what Google was asked."""
    r = c.post(reverse("photos:drive_connect"))
    assert r.status_code == 302 and r["Location"].startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    return {k: v[0] for k, v in parse_qs(urlsplit(r["Location"]).query).items()}


def back(c, **q):
    return body(c.get(reverse("photos:drive_callback"), q, follow=True))


@pytest.fixture
def newcomer(planned_user):
    days.set_enabled(planned_user, ["photos"])
    return planned_user


def test_without_drive_there_are_no_photos(newcomer, client_for):
    c = client_for(newcomer)
    e = check_in(newcomer)
    for url in (reverse("photos:journal"), reverse("photos:checkin", args=[e.pk]), reverse("photos:compare")):
        page = body(c.get(url))
        assert "Connect Google Drive" in page and "data-p12-photo" not in page and "photos.js" not in page
    assert "Connect Google Drive first" in c.post(reverse("photos:add", args=[e.pk]), sent("Front")).json()["error"]
    assert c.post(reverse("photos:drive_token")).status_code == 409
    assert not ProgressPhoto.objects.exists()


def test_connecting_asks_only_for_the_apps_own_files_and_keeps_tokens_encrypted(newcomer, client_for, google, settings):
    settings.PUBLIC_BASE_URL = "https://project12.example"
    c = client_for(newcomer)
    asked = start(c)
    assert asked["scope"] == "https://www.googleapis.com/auth/drive.file" and asked["access_type"] == "offline"
    assert asked["redirect_uri"] == "https://project12.example/app/photos/drive/callback/" and asked["code_challenge_method"] == "S256"
    page = back(c, state=asked["state"], code="synthetic-code")
    assert "Google Drive connected." in page and "Connected to member@example.com" in page
    assert google.form["code"] == "synthetic-code" and len(google.form["code_verifier"]) >= 43 and google.form["code_verifier"] not in str(asked)
    conn = services.connection(newcomer)
    assert conn.connected and b"Synthetic" not in bytes(conn.refresh_token) + bytes(conn.access_token)
    got = c.post(reverse("photos:drive_token"), {"folder": "photos"})
    assert got["Cache-Control"] == "no-store, private" and set(got.json()) == {"ok", "token", "key", "folder"}
    assert google.folders[got.json()["folder"]]["name"] == drive.FOLDER
    assert "refresh-Synthetic" not in body(got)


def test_only_the_session_that_asked_can_finish_once(newcomer, client_for, google):
    c = client_for(newcomer)
    assert "started somewhere else" in back(c, state="x", code="y")  # nothing was asked
    asked = start(c)
    assert "started somewhere else" in back(c, state="wrong", code="y")
    assert "started somewhere else" in back(c, state=asked["state"], code="y")  # used up by the wrong one
    asked = start(c)
    with mock.patch("photos.views.time.time", return_value=timezone.now().timestamp() + 3600):
        assert "took too long" in back(c, state=asked["state"], code="y")
    asked = start(c)
    assert "connected." in back(c, state=asked["state"], error="access_denied")
    assert not google.calls and services.connection(newcomer) is None


@pytest.mark.parametrize("wrong", [{"scope": "openid"}, {"down": True}])
def test_an_answer_without_drive_access_connects_nothing(newcomer, client_for, google, wrong):
    c = client_for(newcomer)
    asked = start(c)
    for k, v in wrong.items():
        setattr(google, k, v)
    assert "connected. Try again" in back(c, state=asked["state"], code="y") and services.connection(newcomer) is None


def test_photos_stay_with_one_google_account(member, client_for, google):
    p = photo(member, google)
    c = client_for(member)
    folder = services.connection(member).folder_id
    c.post(reverse("photos:drive_disconnect"))
    conn = services.connection(member)
    assert not conn.connected and not conn.access_token and conn.folder_id == folder and p.drive_id in google.files
    page = body(c.get(reverse("photos:journal")))
    assert "Connect Google Drive again" in page and "member@example.com" in page and p.drive_id not in page
    google.account, google.address = "perm-2", "other@example.com"
    asked = start(c)
    assert "Your photos are in the Google Drive of member@example.com" in back(c, state=asked["state"], code="y").replace("&#x27;", "'")
    assert not services.connection(member).connected
    google.account = "perm-1"
    asked = start(c)
    assert p.drive_id in back(c, state=asked["state"], code="y") and services.connection(member).folder_id == folder


def test_access_that_ended_at_google_asks_to_connect_again(member, client_for, google):
    photo(member, google)
    c = client_for(member)
    first = c.post(reverse("photos:drive_token")).json()["token"]
    assert c.post(reverse("photos:drive_token")).json()["token"] == first  # kept until it is nearly used up
    assert c.post(reverse("photos:drive_token"), {"fresh": "1"}).json()["token"] != first
    DriveConnection.objects.update(expires_at=timezone.now() + dt.timedelta(minutes=5))
    assert c.post(reverse("photos:drive_token")).json()["token"] != first
    google.end()
    assert c.post(reverse("photos:drive_token"), {"fresh": "1"}).status_code == 409
    assert "Connect Google Drive again" in body(c.get(reverse("photos:journal"))) and ProgressPhoto.objects.exists()


def test_tokens_are_bound_to_their_owner_and_never_logged(member, client_for, google, caplog):
    other = make_user("b@example.com", onboarded_at=timezone.now())
    days.set_enabled(other, ["photos"])
    mine = services.connection(member)
    DriveConnection.objects.create(user=other, account_id="perm-9", address="b@example.com", refresh_token=mine.refresh_token, access_token=mine.access_token, expires_at=mine.expires_at)
    assert client_for(other).post(reverse("photos:drive_token")).status_code == 409  # copied over: it can't be opened
    p = photo(member, google)
    google.down = True
    c = client_for(member)
    assert c.post(reverse("photos:drive_token"), {"fresh": "1"}).status_code == 502
    assert "confirm the deletion, so the photo is still listed" in unescape(c.post(reverse("photos:delete_photo", args=[p.pk]), follow=True))
    assert "google drive" in caplog.text and not any(w in caplog.text for w in ("Synthetic", p.drive_id, "http", "member@"))


def test_a_folder_in_the_trash_or_gone_is_made_again(member, client_for, google):
    c = client_for(member)
    first = c.post(reverse("photos:drive_token"), {"folder": "photos"}).json()["folder"]
    assert c.post(reverse("photos:drive_token"), {"folder": "photos"}).json()["folder"] == first
    google.files[first]["trashed"] = True
    second = c.post(reverse("photos:drive_token"), {"folder": "photos"}).json()["folder"]
    del google.files[second]
    assert c.post(reverse("photos:drive_token"), {"folder": "photos"}).json()["folder"] not in (first, second)


def test_only_the_photo_pages_may_talk_to_google(member, client_for):
    c = client_for(member)
    policy = c.get(reverse("photos:journal"))["Content-Security-Policy"]
    assert "connect-src 'self' https://www.googleapis.com;" in policy and "https://checkout.stripe.com https://accounts.google.com;" in policy
    assert "google" not in c.get(reverse("progress"))["Content-Security-Policy"]


# ---- who can see one -----------------------------------------------------------------------------------------------------

def test_another_member_cannot_change_compare_or_download(member, client_for, google):
    p = photo(member, google)
    photo(member, google, ago=30)
    other = make_user("b@example.com", onboarded_at=timezone.now())
    days.set_enabled(other, ["photos"])
    c = client_for(other)
    for name, pk in (("add", p.entry_id), ("delete_checkin", p.entry_id), ("delete_photo", p.pk), ("checkin", p.entry_id)):
        assert c.post(reverse(f"photos:{name}", args=[pk]), sent("Side")).status_code == 404
    assert c.get(reverse("photos:checkin", args=[p.entry_id])).status_code == 404
    assert str(p.pk) not in body(c.get(reverse("photos:compare"), {"view": "Front", "a": p.entry_id, "b": p.entry_id}))
    assert ProgressPhoto.objects.count() == 2 and len(google.photos) == 2


def test_a_check_in_of_another_module_is_not_a_photo_check_in(member, client_for):
    days.set_enabled(member, ["photos", "nutrition"])
    meal = check_in(member, module="nutrition")
    assert client_for(member).get(reverse("photos:checkin", args=[meal.pk])).status_code == 404
    assert client_for(member).post(reverse("photos:add", args=[meal.pk]), sent("Front")).status_code == 404


def test_changes_need_post(member, client_for, google):
    p = photo(member, google)
    c = client_for(member)
    for name, args in (("new", []), ("add", [p.entry_id]), ("delete_checkin", [p.entry_id]), ("delete_photo", [p.pk])):
        assert c.get(reverse(f"photos:{name}", args=args)).status_code == 405
    assert ProgressPhoto.objects.exists()


# ---- off -------------------------------------------------------------------------------------------------------------------

def test_off_hides_everything_but_the_member_can_still_delete(member, client_for, google, commit):
    c = client_for(member)
    p = photo(member, google)
    folder = services.connection(member).folder_id
    assert reverse("photos:journal") in body(c.get(reverse("progress")))
    days.set_enabled(member, [])
    assert "photos" not in body(c.get(reverse("progress"))).lower()
    urls = [reverse(f"photos:{n}") for n in ("journal", "compare", "schedule")] + [reverse("photos:checkin", args=[p.entry_id])]
    assert {c.get(u).status_code for u in urls} == {403}
    assert c.post(reverse("photos:drive_token")).status_code == c.post(reverse("photos:add", args=[p.entry_id]), sent("Side")).status_code == 403
    with commit():
        r = c.post(reverse("features_delete"), {"modules": ["photos"], "confirm": "delete"}, follow=True)
    assert "Deleted 2 saved items." in body(r) and google.files[folder]["trashed"]  # the check-in and the connection
    assert not google.live and not DriveConnection.objects.exists()


def writes(user, entry, photo):
    """Every write there is, called the way a view that already passed its own check would."""
    today = user.profile.today()
    return [lambda: services.open_day(user, today - dt.timedelta(days=9)),
            lambda: services.change(user, entry.pk, {"date": today, "title": "Changed", "note": ""}),
            lambda: services.add_photo(user, entry.pk, "Side", "file_000000000000", uuid.uuid4(), **SIZE),
            lambda: services.delete_photo(user, photo.pk), lambda: services.delete_check_in(user, entry.pk),
            lambda: services.set_schedule(user, 4, today), lambda: services.top_up(user)]


def test_services_refuse_every_write_while_off_or_for_someone_else(member, google):
    p = photo(member, google)
    other = make_user("b@example.com", onboarded_at=timezone.now())
    days.set_enabled(other, ["photos"])
    for write in writes(other, p.entry, p)[1:5]:
        with pytest.raises((DayEntry.DoesNotExist, ProgressPhoto.DoesNotExist)):
            write()
    days.set_enabled(member, [])
    for write in writes(member, p.entry, p):
        with pytest.raises(days.ModuleOff):
            write()
    p.entry.refresh_from_db()
    assert p.entry.title == "Photo check-in" and DayEntry.objects.count() == 1 and len(google.photos) == 1


def test_a_write_that_loses_the_race_with_turning_off_answers_403(member, client_for):
    e = check_in(member)
    with mock.patch("photos.views.days.day_modules", return_value=["photos"]):
        days.set_enabled(member, [])
        assert client_for(member).post(reverse("photos:add", args=[e.pk]), sent("Front")).status_code == 403


def test_undo_keeps_photos_and_a_new_schedule_leaves_them_alone(member, client_for, google):
    services.set_schedule(member, 1, member.profile.today())
    e = services.check_ins(member).order_by("date").first()
    p = photo(member, google, entry=e)
    client_for(member).post(reverse("wellness:record", args=[e.pk]), {"status": "planned"})
    services.set_schedule(member, 2, member.profile.today())
    services.set_schedule(member, 0, member.profile.today())
    assert list(services.check_ins(member)) == [e] and list(e.photos.all()) == [p]
    photo(member, google, "Side", entry=e)
    e.refresh_from_db()
    assert e.status == "done"


# ---- deleting --------------------------------------------------------------------------------------------------------------

def test_deleting_removes_the_files_from_drive_too(member, client_for, google):
    c = client_for(member)
    e = check_in(member)
    front, side = photo(member, google, entry=e), photo(member, google, "Side", entry=e)
    c.post(reverse("photos:delete_photo", args=[front.pk]))
    assert list(google.photos) == [side.drive_id]
    del google.files[side.drive_id]  # the member deleted it in Drive already
    assert "Google couldn't find every file" in unescape(c.post(reverse("photos:delete_checkin", args=[e.pk]), follow=True))
    assert not DayEntry.objects.exists()


def test_when_google_is_down_nothing_is_deleted_and_when_disconnected_only_the_record(member, client_for, google):
    p = photo(member, google)
    c = client_for(member)
    google.down = True
    for name, pk in (("delete_photo", p.pk), ("delete_checkin", p.entry_id)):
        assert "still listed here" in body(c.post(reverse(f"photos:{name}", args=[pk]), follow=True))
    assert ProgressPhoto.objects.exists()
    google.down = False
    c.post(reverse("photos:drive_disconnect"))
    assert "still in your Drive" in body(c.post(reverse("photos:delete_photo", args=[p.pk]), follow=True))
    assert not ProgressPhoto.objects.exists() and p.drive_id in google.files


def test_the_shared_entry_pages_never_delete_photos_without_showing_them(member, client_for, google):
    p = photo(member, google)
    c = client_for(member)
    for name in ("edit", "delete"):
        r = c.post(reverse(f"wellness:{name}", args=[p.entry_id]))
        assert r["Location"] == reverse("photos:checkin", args=[p.entry_id])
    assert ProgressPhoto.objects.exists()


def test_deleting_the_account_puts_the_folder_in_the_trash_only_once_it_is_certain(member, google, commit):
    from accounts.views import delete_user
    p = photo(member, google)
    services.set_schedule(member, 4, member.profile.today())
    folder, pk = services.connection(member).folder_id, member.pk
    with pytest.raises(RuntimeError), transaction.atomic():
        delete_user(member)
        raise RuntimeError
    assert not google.files[folder]["trashed"]
    with commit():
        delete_user(type(member).objects.get(pk=pk))
    assert google.files[folder]["trashed"] and p.drive_id in google.files and not google.live
    assert not ProgressPhoto.objects.exists() and not PhotoSchedule.objects.exists() and not DriveConnection.objects.exists()


def test_an_account_is_deleted_even_when_google_is_down(member, client_for, google, commit):
    photo(member, google)
    google.down = True
    c = client_for(member)
    assert "trash of your Google Drive" in body(c.get(reverse("delete_account")))
    with commit():
        c.post(reverse("delete_account"), {"confirm": "on", "password": "a-long-test-password"})
    assert not type(member).objects.filter(pk=member.pk).exists()


# ---- what Google doesn't confirm ---------------------------------------------------------------------------------------------

def test_a_check_in_that_is_only_partly_deleted_says_so_and_can_be_tried_again(member, client_for, google):
    e = check_in(member)
    first, second = photo(member, google, entry=e), photo(member, google, "Side", entry=e)
    google.fails = {("DELETE", f"/drive/v3/files/{second.drive_id}"): 500}
    c = client_for(member)
    page = unescape(c.post(reverse("photos:delete_checkin", args=[e.pk]), follow=True))
    assert "Only 1 photo removed. Google Drive didn't confirm the deletion, so the other one is still listed here." in page
    assert list(e.photos.all()) == [second] and first.drive_id not in google.files and second.drive_id in google.files
    google.fails = {}
    assert "Check-in deleted, with its photos." in body(c.post(reverse("photos:delete_checkin", args=[e.pk]), follow=True))
    assert not DayEntry.objects.exists() and not google.photos


def test_files_google_no_longer_shows_the_app_are_never_called_deleted(member, client_for, google):
    """Google answers 404 for a file that is gone and also for one the app may no longer see: here, after connecting again."""
    e = check_in(member)
    front, side, back_ = (photo(member, google, v, entry=e) for v in ("Front", "Side", "Back"))
    google.forgets = True
    services.disconnect(member)
    reconnect(member, google)
    c = client_for(member)
    page = unescape(c.post(reverse("photos:delete_photo", args=[front.pk]), follow=True))
    assert "Front photo removed here. Google couldn't find its file, so it may still be in the photo folder" in page and "photo deleted" not in page
    google.fails = {("DELETE", f"/drive/v3/files/{back_.drive_id}"): 500}
    page = unescape(c.post(reverse("photos:delete_checkin", args=[e.pk]), follow=True))
    assert "Only 1 photo removed." in page and "Google couldn't find every file" in page
    google.fails = {}
    page = unescape(c.post(reverse("photos:delete_checkin", args=[e.pk]), follow=True))
    assert "Check-in removed here. Google couldn't find every file" in page and "deleted, with" not in page
    assert not ProgressPhoto.objects.exists() and {front.drive_id, side.drive_id, back_.drive_id} <= set(google.files)


@pytest.mark.django_db(transaction=True)
def test_a_folder_google_no_longer_shows_the_app_is_never_called_trashed(member, client_for, google):
    photo(member, google)
    folder = services.connection(member).folder_id
    google.forgets = True
    services.disconnect(member)
    reconnect(member, google)
    c = client_for(member)
    assert c.post(reverse("photos:drive_token"), {"folder": "photos"}).json()["folder"] != folder  # new photos get a new one
    page = unescape(c.post(reverse("features_delete"), {"modules": ["photos"], "confirm": "delete"}, follow=True))
    assert "may still be in your Google Drive" in page and "is in the trash of" not in page and not google.files[folder]["trashed"]


def test_a_photo_added_while_its_check_in_is_deleted_is_kept(member, client_for, google):
    e = photo(member, google).entry

    def before(method, path):
        if method == "DELETE":
            google.before = None
            photo(member, google, "Side", entry=e)
    google.before = before
    assert "was added while" in body(client_for(member).post(reverse("photos:delete_checkin", args=[e.pk]), follow=True))
    assert [p.view for p in e.photos.all()] == ["Side"]


def test_a_used_up_token_is_replaced_while_deleting_and_adding(member, client_for, google):
    c = client_for(member)
    p = photo(member, google)
    google.live.clear()
    assert "Front photo deleted." in body(c.post(reverse("photos:delete_photo", args=[p.pk]), follow=True))
    data = sent("Side", member, google)
    google.live.clear()
    assert c.post(reverse("photos:add", args=[p.entry_id]), data).json() == {"ok": True}
    google.live.clear()
    assert c.post(reverse("photos:drive_token"), {"folder": "photos"}).status_code == 200


@pytest.mark.parametrize("trouble", [{"fails": {("POST", "/revoke"): 503}}, {"fails": {("POST", "/revoke"): 400}}, {"down": True}])
def test_disconnecting_is_not_reported_until_google_confirms_it(member, client_for, google, trouble):
    c = client_for(member)
    for k, v in trouble.items():
        setattr(google, k, v)
    page = unescape(c.post(reverse("photos:drive_disconnect"), follow=True))
    assert "still connected here" in page and "https://myaccount.google.com/connections" in page and "Google Drive disconnected" not in page
    assert services.connection(member).connected and google.grants
    google.fails, google.down = {}, False
    assert "Google Drive disconnected." in body(c.post(reverse("photos:drive_disconnect"), follow=True))
    assert not services.connection(member).connected and not google.grants and not google.live


def test_disconnecting_works_when_the_access_had_already_ended(member, client_for, google):
    google.end()
    assert "Google Drive disconnected." in body(client_for(member).post(reverse("photos:drive_disconnect"), follow=True))
    assert not services.connection(member).connected


@pytest.mark.parametrize("trouble,said,unsaid", [
    ({}, ["is in the trash"], ["confirm"]),
    ({"fails": {("PATCH", "/drive"): 500}}, ["it may still be in your Google Drive"], ["myaccount"]),
    ({"fails": {("POST", "/revoke"): 500}}, ["is in the trash", "https://myaccount.google.com/connections"], []),
    ({"down": True}, ["it may still be in your Google Drive", "https://myaccount.google.com/connections"], ["is in the trash of"]),
    (None, ["are still in your Google Drive"], ["confirm", "myaccount"])], ids=["fine", "folder", "revoke", "down", "disconnected"])
@pytest.mark.parametrize("what", ["features_delete", "delete_account"])
@pytest.mark.django_db(transaction=True)  # so that the commit hooks run before the page answers, as in production
def test_deleting_everything_says_what_google_confirmed(member, client_for, google, what, trouble, said, unsaid):
    photo(member, google)
    if trouble is None:
        services.disconnect(member)
    for k, v in (trouble or {}).items():
        setattr(google, k, v)
    data = {"modules": ["photos"], "confirm": "delete"} if what == "features_delete" else {"confirm": "on", "password": "a-long-test-password"}
    c = client_for(member)
    page = unescape(c.post(reverse(what), data, follow=True))
    assert not DriveConnection.objects.exists() and not ProgressPhoto.objects.exists()
    assert all(w in page for w in said) and not any(w in page for w in unsaid), page


# ---- only this member's photos, in this member's folder ------------------------------------------------------------------------

def test_only_a_jpeg_in_the_members_own_photo_folder_is_recorded(member, client_for, google):
    other = make_user("b@example.com", onboarded_at=timezone.now())
    days.set_enabled(other, ["photos"])
    google.account = "perm-2"
    theirs = in_drive(connect(other, google).user, google)
    google.account = "perm-1"
    folder = services.connection(member).folder_id
    trashed = in_drive(member, google)
    google.files[trashed]["trashed"] = True
    wrong = {"invented": "file_999999999999", "folder": folder, "another member's": theirs, "in the trash": trashed,
             "elsewhere in the Drive": google.put("x.jpg", b"x"), "in another folder": google.put("x.jpg", b"x", google.put("y", b"", mime=drive.FOLDER_TYPE)),
             "not a photo": google.put("x.pdf", b"x", folder, "application/pdf"), "not a JPEG": google.put("x.png", b"x", folder, "image/png")}
    e = check_in(member)
    c = client_for(member)
    for what, drive_id in wrong.items():
        r = c.post(reverse("photos:add", args=[e.pk]), sent("Front", member, drive_id=drive_id))
        assert r.status_code == 400 and "isn't in your photo folder" in r.json()["error"] and not r.json()["leftover"], what
    e.refresh_from_db()
    assert not ProgressPhoto.objects.exists() and e.status == "planned"
    assert all(method == "GET" for method, url in google.calls if "/drive/v3/files/" in url)  # looked at, never touched
    assert set(wrong.values()) - {"file_999999999999"} <= set(google.files)


def test_a_file_is_recorded_once_and_saying_it_again_is_fine(member, client_for, google):
    e = check_in(member)
    c = client_for(member)
    data = sent("Front", member, google)
    for _ in range(2):  # the first answer got lost
        assert c.post(reverse("photos:add", args=[e.pk]), data).json() == {"ok": True}
    p = ProgressPhoto.objects.get()
    for entry, view in ((e, "Side"), (check_in(member, ago=7), "Front")):
        r = c.post(reverse("photos:add", args=[entry.pk]), {**data, "view": view})
        assert r.status_code == 400 and r.json()["refused"] and not r.json()["leftover"]  # it isn't one to clean up
    assert ProgressPhoto.objects.get() == p and p.drive_id in google.files


def test_only_a_certain_no_says_that_the_file_is_left_over(member, client_for, google):
    e = check_in(member)
    c = client_for(member)
    data = sent("Front", member, google)
    google.down = True
    r = c.post(reverse("photos:add", args=[e.pk]), data)
    assert r.status_code == 502 and "refused" not in r.json()
    google.down = False
    url = reverse("photos:add", args=[e.pk])
    e.delete()
    r = c.post(url, data)
    assert r.status_code == 404 and r.json()["refused"] and r.json()["leftover"]


def test_one_google_account_belongs_to_one_member(member, client_for, google):
    photo(member, google)
    other = make_user("b@example.com", onboarded_at=timezone.now())
    days.set_enabled(other, ["photos"])
    c = client_for(other)
    for _ in ("connected", "disconnected"):
        assert "already used by another member" in back(c, state=start(c)["state"], code="y")
        assert services.connection(other) is None
        assert services.connection(member).connected == bool(google.grants)
        services.disconnect(member)
    google.account = "perm-2"
    assert "Google Drive connected." in back(c, state=start(c)["state"], code="y")


def test_access_that_is_not_kept_is_ended_again(member, client_for, google):
    photo(member, google)
    c = client_for(member)
    google.account = "perm-2"
    assert "Your photos are in the Google Drive of" in back(c, state=start(c)["state"], code="y")
    assert set(google.grants.values()) == {"perm-1"} and services.connection(member).connected
    google.fails = {("POST", "/revoke"): 500}
    assert "https://myaccount.google.com/connections" in back(c, state=start(c)["state"], code="y")


def test_changing_accounts_without_photos_leaves_the_old_one(member, client_for, google):
    folder = services.connection(member).folder_id
    c = client_for(member)
    google.account, google.address = "perm-2", "other@example.com"
    page = back(c, state=start(c)["state"], code="y")
    assert "Google Drive connected." in page and "About the Google account you used before: Your photo folder is in the trash" in page
    assert google.files[folder]["trashed"] and set(google.grants.values()) == {"perm-2"}
    conn = services.connection(member)
    assert conn.account_id == "perm-2" and not conn.folder_id


# ---- a slow answer for a connection that has changed meanwhile --------------------------------------------------------------------

def during(google, wanted, act):
    """Run `act` once, while a call to `wanted` is on its way."""
    def before(method, path):
        if path == wanted:
            google.before = None
            act()
    google.before = before


def reconnect(user, google, account="perm-1"):
    google.account = account
    services.connect(user, google.consent(), account, f"{account}@example.com")


def state(user):
    return DriveConnection.objects.filter(user=user).values("key", "account_id", "folder_id", "access_token", "refresh_token").get()


@pytest.mark.parametrize("act", [lambda u, g: services.disconnect(u), lambda u, g: reconnect(u, g), lambda u, g: reconnect(u, g, "perm-2")],
                         ids=["disconnected", "connected again", "another account"])
def test_a_slow_refresh_never_overwrites_what_came_after(member, client_for, google, act):
    seen = {}

    def go():
        act(member, google)
        seen.update(state(member))
    during(google, "/token", go)
    assert client_for(member).post(reverse("photos:drive_token"), {"fresh": "1"}).status_code == 409
    assert seen and state(member) == seen


def test_access_that_ended_for_the_old_connection_does_not_end_the_new_one(member, google):
    old = services.connection(member)

    def go():
        google.end()
        reconnect(member, google)
    during(google, "/token", go)
    with pytest.raises(drive.NotConnected):
        drive.token(old, fresh=True)
    assert services.connection(member).connected and drive.token(services.connection(member), fresh=True)


def test_a_folder_for_the_old_connection_is_never_made_or_kept(member, google):
    old = services.connection(member)
    access = drive.token(old)
    reconnect(member, google, "perm-2")
    before, folders = state(member), len(google.folders)
    with pytest.raises(drive.NotConnected):
        drive.folder(old, access)
    assert state(member) == before and len(google.folders) == folders


@pytest.mark.parametrize("when", ["before", "while Google is asked"])
def test_a_photo_sent_with_an_earlier_connection_is_not_recorded(member, client_for, google, when):
    e = check_in(member)
    data = sent("Front", member, google)
    if when == "before":
        reconnect(member, google, "perm-2")
    else:
        during(google, f"/drive/v3/files/{data['drive_id']}", lambda: reconnect(member, google, "perm-2"))
    r = client_for(member).post(reverse("photos:add", args=[e.pk]), data)
    assert r.status_code == 400 and "connected again meanwhile" in r.json()["error"]
    assert not ProgressPhoto.objects.exists()


def test_a_photo_sent_to_a_folder_that_was_replaced_is_not_recorded(member, client_for, google):
    e = check_in(member)
    data = sent("Front", member, google)
    google.files[services.connection(member).folder_id]["trashed"] = True
    assert client_for(member).post(reverse("photos:drive_token"), {"folder": "photos"}).status_code == 200
    assert "isn't in your photo folder" in client_for(member).post(reverse("photos:add", args=[e.pk]), data).json()["error"]


def test_folders_that_were_replaced_are_cleaned_up_too(member, client_for, google, commit):
    first = services.connection(member).folder_id
    photo(member, google)
    google.files[first]["trashed"] = True
    second = client_for(member).post(reverse("photos:drive_token"), {"folder": "photos"}).json()["folder"]
    google.files[first]["trashed"] = False  # the member took it out of the trash again
    with commit():
        days.delete_entries(member, "photos")
    assert google.files[first]["trashed"] and google.files[second]["trashed"]


@pytest.mark.django_db(transaction=True)
def test_two_first_photos_at_once_share_one_folder(planned_user, google):
    from django.db import connection as db
    days.set_enabled(planned_user, ["photos"])
    services.connect(planned_user, google.consent(), google.account, google.address)
    gate, got = threading.Barrier(2), []

    def go():
        try:
            gate.wait(10)
            got.append(services.drive_access(planned_user, folder="photos")[2])
        finally:
            db.close()
    threads = [threading.Thread(target=go) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert len(got) == 2 and len(set(got)) == 1 and list(google.folders) == [got[0]]


# ---- the member's copy, and nobody else's -----------------------------------------------------------------------------------

def test_photos_are_in_no_export_ai_context_or_email(member, client_for, google):
    from accounts.models import EmailDelivery
    from coach import context
    from django.core import mail
    from wellness import ai
    from training.exchange import EXPORT_PARTS, build_export
    p = photo(member, google, "Synthetic pose")
    text = json.dumps(build_export(member, {c for c, *_ in EXPORT_PARTS}))
    assert str(p.pk) not in text and "Synthetic pose" not in text
    root = Path(context.__file__).parents[1]
    for f in [*root.joinpath("coach").rglob("*.py"), root / "wellness" / "ai.py"]:
        text = f.read_text()
        assert "from photos" not in text and "import photos" not in text and "ProgressPhoto" not in text, f
    everything = json.dumps(context.build(member, include_notes=True, include_health=True, features=[s.code for s in ai.SCOPES])[0])
    assert "Synthetic pose" not in everything and "photo" not in everything.lower()
    days.set_reminders(member, ["photos"])
    check_in(member, title="Synthetic title")
    noon = dt.datetime.combine(member.profile.today(), dt.time(12), tzinfo=member.profile.tz)
    with mock.patch("django.utils.timezone.now", return_value=noon):
        call_command("send_reminders")
    [m] = [x for x in mail.outbox if "week" not in x.subject]
    assert EmailDelivery.objects.filter(kind="reminder").count() == 1
    assert not m.attachments and not any(w in m.body + m.alternatives[0][0] for w in ("hoto", "Synthetic", str(p.pk)))


# ---- comparing -------------------------------------------------------------------------------------------------------------

def test_compare_defaults_to_oldest_and_newest_and_keeps_dates_across_views(member, client_for, google):
    c = client_for(member)
    assert "two different days" in body(c.get(reverse("photos:compare")))
    old, mid, new = (check_in(member, ago=a) for a in (60, 30, 0))
    a, m, b = (photo(member, google, "Front", entry=e) for e in (old, mid, new))
    side = photo(member, google, "Side", entry=old)
    url = reverse("photos:compare")

    def shown(**q):
        page = body(c.get(url, q))
        return [p for p in (a, m, b, side) if f'data-p12-photo-id="{p.drive_id}"' in page], page
    assert shown()[0] == [a, b]
    assert shown(view="Front", a=old.pk, b=mid.pk)[0] == [a, m]
    found, page = shown(view="Side", a=old.pk, b=new.pk)
    assert found == [side] and "No Side photo on this day." in page
    assert shown(view="nope", a="x", b="999999999")[0] == [a, b]


# ---- the day a check-in belongs to -------------------------------------------------------------------------------------------

def test_day_name_and_note_can_be_corrected_but_photos_never_move_to_the_future(member, client_for, google):
    p = photo(member, google)
    c = client_for(member)
    url = reverse("photos:checkin", args=[p.entry_id])
    day = member.profile.today() - dt.timedelta(days=500)
    c.post(url, {"date": day.isoformat(), "title": "Start", "note": "synthetic"})
    p.entry.refresh_from_db()
    assert (p.entry.date, p.entry.title, p.entry.note, p.entry.status) == (day, "Start", "synthetic", "done")
    for bad in (member.profile.today() + dt.timedelta(days=1), dt.date(1999, 1, 1), ""):
        assert "p12-error" in body(c.post(url, {"date": str(bad), "title": "Start"}))
    planned = check_in(member, ago=-5)
    later = member.profile.today() + dt.timedelta(days=9)
    c.post(reverse("photos:checkin", args=[planned.pk]), {"date": later.isoformat(), "title": "Later"})
    planned.refresh_from_db()
    assert planned.date == later


# ---- repeating ----------------------------------------------------------------------------------------------------------------

def planned_dates(user):
    return list(services.check_ins(user).filter(status="planned").order_by("date").values_list("date", flat=True))


def test_repeat_plans_ahead_once_and_changes_only_what_is_still_planned(member, client_for, google):
    c = client_for(member)
    today = member.profile.today()
    done = photo(member, google).entry
    c.post(reverse("photos:schedule"), {"weeks": "4", "start": today.isoformat()})
    every4 = [today + dt.timedelta(weeks=4 * k) for k in range(1, 7)]  # today already has its check-in
    assert planned_dates(member) == every4
    c.get(reverse("photos:journal"))
    services.top_up(member)
    assert planned_dates(member) == every4
    DayEntry.objects.filter(date=every4[0]).delete()  # the member doesn't want that one
    with mock.patch("django.utils.timezone.now", return_value=timezone.now() + dt.timedelta(weeks=16)):
        services.top_up(member)
        assert every4[0] not in planned_dates(member) and planned_dates(member)[-1] == today + dt.timedelta(weeks=40)
    hand = check_in(member, ago=-3)
    c.post(reverse("photos:schedule"), {"weeks": "0", "start": today.isoformat()})
    assert planned_dates(member) == [hand.date] and not PhotoSchedule.objects.exists()
    done.refresh_from_db()
    assert done.status == "done"
    assert not days.reminder_modules(member)  # repeating never turns emails on


def test_repeat_never_fills_in_days_that_passed_and_checks_its_input(member, client_for):
    today = member.profile.today()
    services.set_schedule(member, 1, today)
    PhotoSchedule.objects.update(start=today - dt.timedelta(weeks=60), through=today - dt.timedelta(weeks=30))
    services.check_ins(member).delete()
    services.top_up(member)
    assert planned_dates(member)[0] == today
    r = client_for(member).post(reverse("photos:schedule"), {"weeks": "3", "start": (today - dt.timedelta(days=1)).isoformat()})
    assert r.status_code == 200 and "p12-error" in body(r)


# ---- the server switch (P12_PHOTOS) -------------------------------------------------------------------------------------

def test_with_the_switch_off_nobody_can_turn_photos_on(planned_user, client_for, settings):
    settings.P12_PHOTOS = False
    c = client_for(planned_user)
    page = body(c.get(reverse("settings_features")))
    assert 'value="photos"' not in page and 'value="measurements"' in page
    assert "Progress photos" not in body(c.get(reverse("privacy")))
    c.post(reverse("settings_features"), {"modules": ["photos", "measurements"]})  # a form that says it anyway
    assert days.enabled(planned_user) == ["measurements"] and not ModuleSetting.objects.filter(module="photos").exists()
    assert c.get(reverse("photos:journal")).status_code == 403


def test_with_the_switch_off_photos_stop_everywhere_but_stay_the_members_own(member, client_for, settings, commit, google):
    photo(member, google)
    folder = services.connection(member).folder_id
    days.set_reminders(member, ["photos"])
    planned = check_in(member)
    settings.P12_PHOTOS = False
    c = client_for(member)
    today = member.profile.today()
    for name, args in (("journal", []), ("compare", []), ("schedule", []), ("checkin", [planned.pk]), ("drive_callback", [])):
        assert c.get(reverse(f"photos:{name}", args=args)).status_code == 403, name
    c.post(reverse("photos:add", args=[planned.pk]), sent("Side"))
    c.post(reverse("wellness:record", args=[planned.pk]), {"status": "done"})
    with pytest.raises(days.ModuleOff), transaction.atomic():
        services.add_photo(member, planned.pk, "Side", "file_000000000000", uuid.uuid4(), **SIZE)
    planned.refresh_from_db()
    assert planned.status == "planned" and ProgressPhoto.objects.count() == 1
    for url in (reverse("today"), reverse("plan"), reverse("progress"), reverse("profile"), reverse("settings_reminders")):
        assert "hoto" not in body(c.get(url)), url
    assert days.agenda(member, today) is None and not days.planned_for_reminder(member, today)

    c.post(reverse("settings_features"), {"modules": ["nutrition"]})  # saving the page without it changes nothing for later
    assert ModuleSetting.objects.get(user=member, module="photos").enabled
    data = body(c.get(reverse("data:home")))
    assert "Progress photographs" in data and "in your own Google Drive" in data
    with commit():
        c.post(reverse("features_delete"), {"modules": ["photos"], "confirm": "delete"})
    assert not ProgressPhoto.objects.exists() and google.files[folder]["trashed"]


@pytest.mark.parametrize("missing", ["", "P12_PHOTOS", "P12_GOOGLE_CLIENT_ID", "P12_GOOGLE_CLIENT_SECRET", "P12_COACH_SECRET"])
def test_the_switch_needs_the_whole_google_setup(missing):
    import subprocess
    import sys
    env = {**os.environ, "P12_TESTING": "1", "P12_PHOTOS": "1", "P12_GOOGLE_CLIENT_ID": "x", "P12_GOOGLE_CLIENT_SECRET": "x", "P12_COACH_SECRET": "x"}
    env.pop(missing, None)
    out = subprocess.run([sys.executable, "-c", "from config import settings; print(settings.P12_PHOTOS)"], check=True, text=True, capture_output=True, env=env)
    assert out.stdout.strip() == str(not missing)
    assert "\nP12_PHOTOS=0\n" in (Path(__file__).parents[1] / "deploy" / "project12.env.example").read_text()


def test_a_restored_database_has_forgotten_every_access(member, client_for, google):
    from django.db import connection as db
    p = photo(member, google)
    with db.cursor() as cur:
        cur.execute((Path(__file__).parents[1] / "deploy" / "forget_drive_access.sql").read_text())
    conn = services.connection(member)
    assert not conn.connected and not conn.access_token and conn.folder_id
    assert client_for(member).post(reverse("photos:drive_token")).status_code == 409
    assert "Connect Google Drive again" in body(client_for(member).get(reverse("photos:journal"))) and p.drive_id in google.files
