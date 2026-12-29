"""Meal photos (#59) in a pretend Google Drive, and what a connected AI app may do with them. Drawn pictures and synthetic
data only."""
import datetime as dt
import json
import logging
import uuid

import pytest
from django.db import connection as db
from django.urls import reverse
from django.utils import timezone

from coach import context, hooks, proposals
from coach.models import CoachProposal, CoachSettings
from connector import tools
from conftest import make_user
from nutrition import hooks as meal_hooks, services as meals
from nutrition.models import Meal
from photos import drive, services
from photos.models import DriveConnection, MealPhoto, ProgressPhoto
from tests.test_mcp import call, connect as connect_app, on, result, rpc  # noqa: F401
from tests.test_photo_ai import jpeg, share
from tests.test_photos import commit, google, photo as progress_photo, sent as sent_view  # noqa: F401
from tests.test_wellness import _while_locked
from wellness import ai, services as days
from wellness.models import DayEntry

pytestmark = pytest.mark.django_db
SIZE = {"width": 300, "height": 400}
ALL = "training:read photos:read meal_photos:read meal_photos:draft"


def link(user, google):  # noqa: F811
    services.connect(user, google.consent(), google.account, google.address)


@pytest.fixture
def member(planned_user, google):  # noqa: F811
    days.set_enabled(planned_user, ["nutrition", "meal_photos"])
    link(planned_user, google)
    return planned_user


def meal(user, ago=0, title="Lentil soup", **kw):
    return meals.add_meal(user, {"title": title, "time": dt.time(12, 30), "note": "", "label": "Lunch", "recipe": None,
                                 "date": user.profile.today() - dt.timedelta(days=ago), **kw})


def upload(user, google, kind="meal_photos", data=None):  # noqa: F811
    """What photos.js puts in Drive: the file id."""
    _token, conn, folder = services.drive_access(user, folder=kind)
    return google.put("x Meal.jpg", data or jpeg((300, 400)), folder, owner=conn.account_id)


def sent(user, google, **kw):  # noqa: F811
    drive_id = kw.pop("drive_id", None) or upload(user, google, **kw)
    return {"view": "Meal", "drive_id": drive_id, "key": services.connection(user).key, **SIZE}


def snap(user, google, entry=None, **kw):  # noqa: F811
    e = entry or meal(user)
    return services.add_meal_photo(user, e.pk, **{k: v for k, v in sent(user, google, **kw).items() if k != "view"})


def body(r):
    return r.content.decode().replace("&#x27;", "'")


# ---- the switch ------------------------------------------------------------------------------------------------------------

def test_off_by_default_and_apart_from_progress_photos_and_nutrition(planned_user, client_for, google):  # noqa: F811
    c = client_for(planned_user)
    days.set_enabled(planned_user, ["nutrition", "photos"])
    e = meal(planned_user)
    page = body(c.get(reverse("nutrition:meal", args=[e.pk])))
    assert "p12-photos" not in page and "p12-camera" not in body(c.get(reverse("today"))) + body(c.get(reverse("nutrition:week")))
    assert "googleapis" not in c.get(reverse("nutrition:meal", args=[e.pk]))["Content-Security-Policy"]
    assert c.get(reverse("nutrition:log")).status_code == c.post(reverse("nutrition:add_photo", args=[e.pk]), {}).status_code == 403
    link(planned_user, google)
    assert c.post(reverse("photos:drive_token"), {"folder": "meal_photos"}).status_code == 403
    with pytest.raises(days.ModuleOff):
        services.add_meal_photo(planned_user, e.pk, "file_000000000000", uuid.uuid4(), 300, 400)


def test_it_needs_nutrition_and_goes_off_with_it(planned_user, client_for):
    c = client_for(planned_user)
    page = body(c.post(reverse("settings_features"), {"modules": ["meal_photos"]}, follow=True))
    assert "need Nutrition" in page and days.enabled(planned_user) == []
    c.post(reverse("settings_features"), {"modules": ["nutrition", "meal_photos"]})
    assert days.enabled(planned_user) == ["nutrition", "meal_photos"]
    c.post(reverse("settings_features"), {"modules": ["meal_photos"]})
    c.post(reverse("settings_features"), {"modules": ["nutrition"]})
    assert days.enabled(planned_user) == ["nutrition"]


def test_a_server_without_photos_has_none(member, settings):
    settings.P12_PHOTOS = False
    assert days.enabled(member) == ["nutrition"]


# ---- taking and showing ------------------------------------------------------------------------------------------------------

def test_the_camera_is_on_planned_meals_everywhere_and_a_photo_is_no_record(member, client_for, google):  # noqa: F811
    c, e, later = client_for(member), meal(member), meal(member, ago=-1, title="Tomorrow stew")
    url = reverse("nutrition:meal", args=[e.pk])
    for name in ("today", "nutrition:week", "nutrition:log"):
        page = body(c.get(reverse(name)))
        assert f'href="{url}#p12-photos" aria-label="Add photo: Lentil soup"' in page
        assert "Add photo: Tomorrow stew" not in page
    r = c.post(reverse("nutrition:add_photo", args=[e.pk]), sent(member, google))
    assert r.json() == {"ok": True}
    e.refresh_from_db()
    assert e.status == "planned" and e.done_at is None and Meal.objects.get(entry=e).eaten == ""
    p = MealPhoto.objects.get()
    page = c.get(url)
    assert p.drive_id in body(page) and "googleapis" in page["Content-Security-Policy"] and "A photo doesn't mark" in body(page)
    assert "1 photo: Lentil soup" in body(c.get(reverse("today")))
    assert c.post(reverse("nutrition:add_photo", args=[later.pk]), sent(member, google)).status_code == 400
    assert google.folders[services.connection(member).meal_folder_id]["name"] == drive.MEAL_FOLDER != drive.FOLDER


def test_an_unplanned_meal_is_added_once_at_the_members_own_time_and_not_as_eaten(catalog, client_for, google):  # noqa: F811
    from unittest import mock
    from training import planner
    now = dt.datetime(2027, 1, 5, 7, 30, tzinfo=dt.UTC)  # still the 4th in Los Angeles
    u = make_user(timezone="America/Los_Angeles", onboarded_at=now)
    with mock.patch("django.utils.timezone.now", return_value=now):
        planner.start_plan(u, u.profile.today())
        days.set_enabled(u, ["nutrition", "meal_photos"])
        c, data = client_for(u), {"label": "Snack", "form_key": str(uuid.uuid4())}
        urls = {c.post(reverse("nutrition:log"), data)["Location"] for _ in range(2)}
        e = DayEntry.objects.get()
        assert urls == {reverse("nutrition:meal", args=[e.pk]) + "#p12-photos"}
        assert (e.date, e.time, e.status, e.title, e.done_at) == (dt.date(2027, 1, 4), dt.time(23, 30), "planned", "Snack", None)
        assert c.post(reverse("nutrition:log"), {**data, "label": "Poison"}).status_code == 400
        assert c.post(reverse("nutrition:log"), {"label": "Snack", "form_key": "x"}).status_code == 400


@pytest.mark.parametrize("how", ["left again", "no Drive", "failed upload", "photo added"])
def test_opening_the_camera_never_records_a_meal_as_eaten(planned_user, client_for, google, how):  # noqa: F811
    days.set_enabled(planned_user, ["nutrition", "meal_photos"])
    if how != "no Drive":
        link(planned_user, google)
    c = client_for(planned_user)
    url = c.post(reverse("nutrition:log"), {"label": "Lunch", "form_key": str(uuid.uuid4())})["Location"]
    e = DayEntry.objects.get()
    page = body(c.get(url))
    assert ("Connect Google Drive" in page) == (how == "no Drive")
    if how == "failed upload":
        assert c.post(reverse("nutrition:add_photo", args=[e.pk]), sent(planned_user, google, drive_id="file_999999999999")).status_code == 400
    elif how == "photo added":
        assert c.post(reverse("nutrition:add_photo", args=[e.pk]), sent(planned_user, google)).json() == {"ok": True}
    e.refresh_from_db()
    m = Meal.objects.get(entry=e)
    assert (e.status, e.done_at, m.eaten, m.energy_kcal, m.estimated) == ("planned", None, "", None, False)
    c.post(reverse("nutrition:record", args=[e.pk]), {"status": "done"})  # only the member's own tap does
    e.refresh_from_db()
    assert e.status == "done" and e.done_at


def test_without_drive_the_meal_page_offers_to_connect_and_comes_back_there(planned_user, client_for, google):  # noqa: F811
    from urllib.parse import parse_qs, urlsplit
    days.set_enabled(planned_user, ["nutrition", "meal_photos"])
    c, e = client_for(planned_user), meal(planned_user)
    url = reverse("nutrition:meal", args=[e.pk])
    assert "Connect Google Drive" in body(c.get(url)) and "data-p12-photo " not in body(c.get(url))
    r = c.post(reverse("photos:drive_connect"), {"back": str(e.pk)})
    state = parse_qs(urlsplit(r["Location"]).query)["state"][0]
    assert c.get(reverse("photos:drive_callback"), {"state": state, "code": "x"})["Location"] == url
    assert "data-p12-photo " in body(c.get(url)) and "Connected to member@example.com" in body(c.get(reverse("nutrition:preferences")))
    assert c.post(reverse("photos:drive_disconnect"), {"back": "meals"})["Location"] == reverse("nutrition:preferences")
    assert not services.connection(planned_user).connected
    r = c.post(reverse("photos:drive_connect"), {"back": "https://elsewhere.example"})
    state = parse_qs(urlsplit(r["Location"]).query)["state"][0]
    assert c.get(reverse("photos:drive_callback"), {"state": state, "code": "x"})["Location"] == reverse("nutrition:preferences")


def test_the_limits_of_a_meals_photos(member, client_for, google):  # noqa: F811
    e, c = meal(member), client_for(member)
    first = snap(member, google, e)
    assert snap(member, google, e, drive_id=first.drive_id) == first  # the same one again, after a lost answer
    for _ in range(services.MAX_MEAL_PHOTOS - 1):
        snap(member, google, e)
    with pytest.raises(services.Refused, match="can have 4"):
        snap(member, google, e)
    assert "data-p12-photo " not in body(c.get(reverse("nutrition:meal", args=[e.pk])))
    other = meal(member, title="Rice")
    with pytest.raises(services.Refused, match="already used"):
        snap(member, google, other, drive_id=first.drive_id)
    meals.record_meal(member, other.pk, "skipped")
    with pytest.raises(services.Refused, match="skipped"):
        snap(member, google, other)


def test_an_entry_from_the_short_form_works_too(member, client_for, google):  # noqa: F811
    e = days.add(member, "nutrition", title="Toast", date=member.profile.today())
    snap(member, google, e)
    c = client_for(member)
    assert c.get(reverse("wellness:edit", args=[e.pk]))["Location"] == reverse("nutrition:edit", args=[e.pk])
    r = c.post(reverse("wellness:delete", args=[e.pk]))  # its photos would be left behind
    assert r["Location"] == reverse("nutrition:meal", args=[e.pk]) and MealPhoto.objects.exists()


# ---- the two kinds never mix ----------------------------------------------------------------------------------------------------

def test_progress_and_meal_photos_stay_apart(member, client_for, google):  # noqa: F811
    days.set_enabled(member, ["nutrition", "photos", "meal_photos"])
    link(member, google)
    services.drive_access(member, folder="photos")
    front, lunch, c = progress_photo(member, google), snap(member, google), client_for(member)
    conn = services.connection(member)
    assert google.files[front.drive_id]["parent"] == conn.folder_id != conn.meal_folder_id == google.files[lunch.drive_id]["parent"]
    # a file of one kind can't be recorded as the other, whichever way
    wrong = c.post(reverse("nutrition:add_photo", args=[lunch.entry_id]), sent(member, google, kind="photos"))
    assert wrong.status_code == 400 and "isn't in your photo folder" in wrong.json()["error"]
    ours = {"key": conn.key, **SIZE}
    for url, known in ((reverse("nutrition:add_photo", args=[lunch.entry_id]), front), (reverse("photos:add", args=[front.entry_id]), lunch)):
        r = c.post(url, {"view": "Side", "drive_id": known.drive_id, **ours})
        assert r.json() == c.post(url, {"view": "Side", "drive_id": "file_999999999999", **ours}).json()  # as if we had never seen it
        assert "isn't in your photo folder" in r.json()["error"] and not r.json()["leftover"]
    # also when the member moved it into the folder of the other kind: still one photo
    google.files[front.drive_id]["parent"], google.files[lunch.drive_id]["parent"] = conn.meal_folder_id, conn.folder_id
    assert "already used" in c.post(reverse("nutrition:add_photo", args=[lunch.entry_id]), sent(member, google, drive_id=front.drive_id)).json()["error"]
    assert "already used" in c.post(reverse("photos:add", args=[front.entry_id]), {**sent_view("Side"), "drive_id": lunch.drive_id, "key": conn.key}).json()["error"]
    assert c.post(reverse("photos:add", args=[lunch.entry_id]), sent_view("Front")).status_code == 404
    assert c.post(reverse("nutrition:add_photo", args=[front.entry_id]), sent(member, google)).status_code == 404
    assert c.post(reverse("nutrition:delete_photo", args=[front.pk])).status_code == c.post(reverse("photos:delete_photo", args=[lunch.pk])).status_code == 404
    assert lunch.drive_id not in body(c.get(reverse("photos:journal")))
    assert ProgressPhoto.objects.count() == MealPhoto.objects.count() == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("first", ["photos", "meal_photos"])
def test_one_file_never_becomes_two_photos_at_the_same_moment(catalog, google, monkeypatch, first):  # noqa: F811
    from django.db import connection, transaction
    u = make_user(onboarded_at=timezone.now())
    days.set_enabled(u, ["nutrition", "photos", "meal_photos"])
    link(u, google)
    services.drive_access(u, folder="photos")
    drive_id, key = upload(u, google), services.connection(u).key
    check_in, lunch = DayEntry.objects.create(user=u, module="photos", title="x", date=u.profile.today()), meal(u)
    monkeypatch.setattr(drive, "is_photo", lambda *a: True)  # moved between the folders just then: each finds it in its own
    add = {"photos": lambda: services.add_photo(u, check_in.pk, "Front", drive_id, key, 300, 400),
           "meal_photos": lambda: services.add_meal_photo(u, lunch.pk, drive_id, key, 300, 400)}
    second = add.pop("meal_photos" if first == "photos" else "photos")
    out = _while_locked(add[first], second)
    assert isinstance(out, services.Refused) and "already used" in str(out)
    assert ProgressPhoto.objects.count() + MealPhoto.objects.count() == services.photos(u, first).count() == 1
    # and across members, who have no lock in common but this one
    ProgressPhoto.objects.all().delete()
    MealPhoto.objects.all().delete()

    def claim():
        with transaction.atomic(), connection.cursor():
            services._claim(drive_id)
            return "claimed"
    assert _while_locked(lambda: services._claim(drive_id), claim) == "claimed"


@pytest.mark.parametrize("gone, stays", [("photos", "meal_photos"), ("meal_photos", "photos")])
def test_deleting_one_kind_keeps_the_other_and_the_connection(member, client_for, google, commit, gone, stays):  # noqa: F811
    days.set_enabled(member, ["nutrition", "photos", "meal_photos"])
    services.drive_access(member, folder="photos")
    progress_photo(member, google)
    lunch = snap(member, google)
    conn = services.connection(member)
    folder = {"photos": conn.folder_id, "meal_photos": conn.meal_folder_id}
    with commit():
        client_for(member).post(reverse("features_delete"), {"modules": [gone], "confirm": "delete"})
    assert drive.parting_words() == f"Your {'meal ' if gone == 'meal_photos' else ''}photo folder is in the trash of your Google Drive."
    assert google.files[folder[gone]]["trashed"] and not google.files[folder[stays]]["trashed"]
    assert services.connection(member).connected and google.grants
    assert services.photos(member, stays).count() == 1 and services.photos(member, gone).count() == 0
    assert DayEntry.objects.filter(pk=lunch.entry_id).exists()  # the meal itself stays
    with commit():
        days.delete_entries(member, stays)  # the last one ends the access
    assert not DriveConnection.objects.exists() and not google.grants and google.files[folder[stays]]["trashed"]


def test_deleting_nutrition_takes_the_meal_photos_too(member, google, commit):  # noqa: F811
    snap(member, google)
    folder = services.connection(member).meal_folder_id
    days.set_enabled(member, [])
    assert {c: n for c, _l, n in days.stored(member)} == {"nutrition": 1, "meal_photos": 2}  # the photo and the connection
    with commit():
        days.delete_entries(member, "nutrition")
    assert google.files[folder]["trashed"] and not MealPhoto.objects.exists() and not DriveConnection.objects.exists() and not google.grants


def test_another_google_account_is_refused_while_there_are_meal_photos(member, google):  # noqa: F811
    snap(member, google)
    google.account = "perm-2"
    with pytest.raises(services.Refused, match="Your photos are in the Google Drive"):
        link(member, google)


def test_someone_elses_meal_photos_are_out_of_reach(member, client_for, google):  # noqa: F811
    p = snap(member, google)
    other = make_user("other@example.com", onboarded_at=timezone.now())
    days.set_enabled(other, ["nutrition", "meal_photos"])
    c = client_for(other)
    assert c.get(reverse("nutrition:meal", args=[p.entry_id])).status_code == 404
    assert c.post(reverse("nutrition:add_photo", args=[p.entry_id]), {}).status_code == 404
    assert c.post(reverse("nutrition:delete_photo", args=[p.pk])).status_code == 404
    assert MealPhoto.objects.exists() and p.drive_id in google.files


def test_nothing_tells_whether_someone_else_has_a_file(member, client_for, google):  # noqa: F811
    days.set_enabled(member, ["nutrition", "photos", "meal_photos"])
    services.drive_access(member, folder="photos")
    theirs = [snap(member, google).drive_id, progress_photo(member, google).drive_id]
    other = make_user("other@example.com", onboarded_at=timezone.now())
    days.set_enabled(other, ["nutrition", "photos", "meal_photos"])
    google.account, google.address = "perm-2", "other@example.com"
    link(other, google)
    for kind in services.MODELS:
        services.drive_access(other, folder=kind)
    c, lunch, later = client_for(other), meal(other), meal(other, ago=-1)
    check_in = DayEntry.objects.create(user=other, module="photos", title="x", date=other.profile.today())
    key = services.connection(other).key
    for url, change in ((reverse("nutrition:add_photo", args=[lunch.pk]), {}), (reverse("nutrition:add_photo", args=[later.pk]), {}),
                        (reverse("nutrition:add_photo", args=[lunch.pk]), {"key": uuid.uuid4()}), (reverse("nutrition:add_photo", args=[lunch.pk]), {"width": "x"}),
                        (reverse("nutrition:add_photo", args=[999999]), {}), (reverse("photos:add", args=[check_in.pk]), {}), (reverse("photos:add", args=[999999]), {})):
        answers = []
        for drive_id in [*theirs, "file_999999999999"]:
            google.calls.clear()
            r = c.post(url, {"view": "Front", "key": key, **SIZE, "drive_id": drive_id, **change})
            answers.append((r.status_code, r.json(), len(google.calls)))
        assert answers[0] == answers[1] == answers[2] and answers[0][0] >= 400, url


# ---- deleting ----------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("still_on", [True, False])
def test_deleting_a_meal_deletes_its_files_first(member, client_for, google, still_on):  # noqa: F811
    e, c = meal(member), client_for(member)
    a, b = snap(member, google, e), snap(member, google, e)
    if not still_on:
        days.set_enabled(member, ["nutrition"])
    assert "Its 2 photos will be deleted" in body(c.get(reverse("nutrition:meal", args=[e.pk])))
    google.fails[("DELETE", f"/drive/v3/files/{b.drive_id}")] = 503
    page = body(c.post(reverse("nutrition:delete", args=[e.pk]), follow=True))
    assert "Only 1 photo removed" in page and list(MealPhoto.objects.all()) == [b] and DayEntry.objects.filter(pk=e.pk).exists()
    page = body(c.post(reverse("nutrition:delete", args=[e.pk]), follow=True))
    assert "the meal and its photos are still here" in page
    google.fails.clear()
    assert "Deleted." in body(c.post(reverse("nutrition:delete", args=[e.pk]), follow=True))
    assert not google.photos and not DayEntry.objects.filter(pk=e.pk).exists() and a.drive_id not in google.files


def test_one_photo_can_be_deleted_also_when_google_lost_it(member, client_for, google):  # noqa: F811
    e, c = meal(member), client_for(member)
    a, b, last = (snap(member, google, e) for _ in range(3))
    assert "Photo deleted." in body(c.post(reverse("nutrition:delete_photo", args=[a.pk]), follow=True)) and a.drive_id not in google.files
    del google.files[b.drive_id]
    assert "couldn't find its file" in body(c.post(reverse("nutrition:delete_photo", args=[b.pk]), follow=True))
    google.down = True
    assert "still listed here" in body(c.post(reverse("nutrition:delete_photo", args=[last.pk]), follow=True))
    assert list(MealPhoto.objects.all()) == [last]


def test_changing_a_repeat_never_loses_a_meal_with_a_photo(member, google):  # noqa: F811
    today = member.profile.today()
    e = meals.add_meal(member, {"title": "Oats", "time": None, "note": "", "label": "Breakfast", "date": today}, every=1)
    tomorrow = DayEntry.objects.get(date=today + dt.timedelta(days=1))
    p = snap(member, google, e)
    DayEntry.objects.filter(pk=tomorrow.pk).update(date=today)  # as after midnight: two of the repeat's days are open, one with a photo
    meals.delete_meal(member, tomorrow.pk, later=True)
    assert MealPhoto.objects.filter(pk=p.pk).exists() and p.drive_id in google.files
    with pytest.raises(days.Refused, match="already happened"):
        meals.edit_meal(member, e.pk, {"title": "Oats", "time": None, "note": "", "date": today + dt.timedelta(days=3)})
    with pytest.raises(days.Refused, match="has photos"):
        meals.delete_meal(member, e.pk)


def test_deleting_the_account_leaves_no_folder(member, client_for, google, commit):  # noqa: F811
    snap(member, google)
    with commit():
        client_for(member).post(reverse("delete_account"), {"password": "a-long-test-password", "confirm": "on"})
    assert "meal photo folder is in the trash" in drive.parting_words()
    assert all(f["trashed"] for f in google.folders.values()) and not google.grants and not MealPhoto.objects.exists()


def test_nothing_of_the_picture_is_kept_logged_or_exported(member, client_for, google, caplog):  # noqa: F811
    from training.exchange import EXPORT_CODES, build_export
    with caplog.at_level(logging.DEBUG):
        p = snap(member, google)
        c = client_for(member)
        c.get(reverse("nutrition:meal", args=[p.entry_id]))
        google.fails[("DELETE", "/")] = 500
        c.post(reverse("nutrition:delete_photo", args=[p.pk]))
    logged = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith(("project12", "django.request")))
    assert not any(x in logged for x in [p.drive_id, *google.live, *google.grants])
    with db.cursor() as cur:
        cur.execute("SELECT column_name, data_type FROM information_schema.columns WHERE table_name = 'photos_mealphoto'")
        assert "bytea" not in dict(cur.fetchall()).values()
    file = json.dumps(build_export(member, set(EXPORT_CODES)), default=str)
    assert "Lentil soup" in file and p.drive_id not in file and str(p.pk) not in file


# ---- estimates and values --------------------------------------------------------------------------------------------------------------

def test_an_estimate_is_called_one_until_the_member_says_otherwise(member, client_for):
    e, c = meal(member), client_for(member)
    meals.log_eaten(member, e.pk, timezone.now(), {"eaten": "Soup, about 300 ml (estimate)", "energy_kcal": 350, "protein_g": 18, "estimated": True})
    page = body(c.get(reverse("nutrition:meal", args=[e.pk])))
    assert "about 350 kcal · about 18 g protein" in page and ">Estimate<" in page and "Entered by you" not in page
    now = timezone.now().astimezone(member.profile.tz) - dt.timedelta(minutes=2)
    form = {"status": "done", "done_date": now.date(), "done_time": f"{now:%H:%M}", "eaten": "Soup, 280 g", "energy_kcal": "340", "protein_g": "18"}
    c.post(reverse("nutrition:edit", args=[e.pk]), {**form, "estimated": "on"})
    assert Meal.objects.get(entry=e).estimated
    c.post(reverse("nutrition:edit", args=[e.pk]), form)
    page = body(c.get(reverse("nutrition:meal", args=[e.pk])))
    assert "340 kcal" in page and "about 340" not in page and "Entered by you" in page and ">Estimate<" not in page
    meals.record_meal(member, e.pk, "planned")
    m = Meal.objects.get(entry=e)
    assert (m.eaten, m.estimated, m.energy_kcal) == ("", False, None) and DayEntry.objects.get(pk=e.pk).title == "Lentil soup"


def test_an_estimate_stays_one_through_export_and_import(member, client_for):
    from wellness import exchange
    e = meal(member)
    meals.log_eaten(member, e.pk, timezone.now(), {"eaten": "Soup\nBread", "energy_kcal": 350, "estimated": True})
    file = {"schema_version": "project12.export.v1", "wellness": json.loads(json.dumps(days.export_rows(member, ["nutrition"]), default=str))}
    other = make_user("other@example.com", onboarded_at=timezone.now())
    days.set_enabled(other, ["nutrition"])
    r = exchange.check(other, file)
    assert not r.errors and ("Nutrition figures are an estimate", "Yes") in [m for s in r.sections for row in s.rows for m in row["more"]]
    file["wellness"]["entries"][0]["meal"]["estimated"] = "maybe"
    assert "must be true or false" in exchange.check(other, file).errors[0]


# ---- a connected AI app -----------------------------------------------------------------------------------------------------------------

@pytest.fixture
def app(on, member, client_for):  # noqa: F811
    days.set_enabled(member, ["nutrition", "photos", "meal_photos"])
    share(client_for(member), "meal_photos:read", "meal_photos:draft")
    return connect_app(member, scope=ALL)[0]["access_token"]


def ask(token, name, **args):
    out = result(call(token, name, args))
    return out if out["content"][0]["type"] == "image" else out["structuredContent"]


def draft(token, e, key="draft-0001", **kw):
    shots = [str(p) for p in e.meal_photos.values_list("pk", flat=True)] or [str(uuid.uuid4())]
    return ask(token, "draft_meal_log", **{"meal_id": e.pk, "photo_ids": shots, "items": [{"food": "Rice", "portion": "about 150 g"}, {"food": "Chicken", "portion": "2 pieces", "portion_confirmed": True},
                                                                       {"food": "Salad"}], "not_known": "oil used for cooking", "energy_kcal": 600, "protein_g": 40,
                                           "rationale": "What I see on the plate.", "idempotency_key": key, **kw})


def approve(c, pk, **change):
    r = c.get(reverse("coach:proposal", args=[pk]))
    form = r.context["form"]
    data = {"decision": "approve"}
    for f in form:
        v = f.value()
        if f.name == "estimated":
            data.update({"estimated": "on"} if v else {})
        elif v is not None:
            data[f.name] = v.strftime("%H:%M") if isinstance(v, dt.time) else v
    data = {k: v for k, v in {**data, **change}.items() if v is not None}
    return c.post(reverse("coach:decide", args=[pk]), data)


def test_the_app_lists_meals_and_sees_only_meal_photos(app, member, google):  # noqa: F811
    e = meal(member)
    p = snap(member, google, e, data=jpeg((1200, 1600), noise=True, comment=b"secret place"))
    meal(member, title="No picture")
    [row] = ask(app, "list_meal_photos")["meals"]
    assert (row["meal_id"], row["title"], row["status"], row["photos"], row["nutrition"]) == (e.pk, "Lentil soup", "not recorded", [{"photo_id": str(p.pk)}], None)
    assert ask(app, "list_meal_photos", date=e.date.isoformat())["meals"] == [row]
    assert ask(app, "list_meal_photos", date="2020-01-01")["meals"] == [] and ask(app, "list_meal_photos", date="soon")["error"] == "invalid_arguments"
    image, text = ask(app, "get_meal_photo", photo_id=str(p.pk))["content"]
    assert image["mimeType"] == "image/jpeg" and len(image["data"]) < 90_000 and p.drive_id not in text["text"] + json.dumps(row)
    services.drive_access(member, folder="photos")
    front = progress_photo(member, google)
    assert ask(app, "get_meal_photo", photo_id=str(front.pk))["error"] == "invalid_arguments"
    assert ask(app, "list_progress_photos")["error"] == ask(app, "get_progress_photo", photo_id=str(p.pk))["error"] == "not_shared"
    assert MealPhoto.objects.get().entry.status == "planned"  # looking records nothing


def test_consent_to_progress_photos_is_none_to_meal_photos(on, member, google, client_for):  # noqa: F811
    days.set_enabled(member, ["nutrition", "photos", "meal_photos"])
    p, c = snap(member, google), client_for(member)
    share(c, "photos:read", "nutrition:read", "nutrition:draft")
    old = connect_app(member, scope="training:read photos:read nutrition:read nutrition:draft")[0]["access_token"]
    assert not any("meal_photo" in t["name"] or t["name"] == "draft_meal_log" for t in result(rpc(old, "tools/list"))["tools"])
    assert call(old, "get_meal_photo", {"photo_id": str(p.pk)}).status_code == 403
    from oauth2_provider.models import get_application_model
    new = connect_app(member, app=get_application_model().objects.get(), scope=ALL)[0]["access_token"]
    assert ask(new, "list_meal_photos")["error"] == ask(new, "get_meal_photo", photo_id=str(p.pk))["error"] == "not_shared"
    assert "error" in draft(new, p.entry)
    share(c, "meal_photos:draft")  # a draft without its read means nothing
    assert hooks.feature_scopes(member) == [] and "error" in draft(new, p.entry)


def test_consent_given_before_does_not_count_for_the_new_notice(on, member, client_for):  # noqa: F811
    share(client_for(member), "nutrition:read")
    CoachSettings.objects.update(consent_version="3")
    assert hooks.feature_scopes(member) == []
    page = body(client_for(member).get(reverse("ai:consent")))
    assert 'value="meal_photos:read" role="switch"  aria' in page and "can't be taken back" in page


@pytest.mark.parametrize("how", ["switch", "feature", "nutrition", "disconnect"])
def test_taking_it_back_stops_photos_and_drafts(app, member, google, client_for, how):  # noqa: F811
    p, c = snap(member, google), client_for(member)
    pk = draft(app, p.entry)["draft_id"]
    if how == "switch":
        share(c)
    elif how == "disconnect":
        tools.revoke_all(member)
    else:
        days.set_enabled(member, ["nutrition"] if how == "feature" else [])
    google.calls.clear()
    r = call(app, "get_meal_photo", {"photo_id": str(p.pk)})
    assert (r.status_code == 401 or result(r)["isError"]) and not google.calls
    c.post(reverse("coach:decide", args=[pk]), {"decision": "approve", "eaten": "x"})
    assert DayEntry.objects.get(pk=p.entry_id).status == "planned" and CoachProposal.objects.get().status != "applied"
    days.set_enabled(member, ["nutrition", "meal_photos"])
    assert how == "disconnect" or hooks.feature_scopes(member) == []


def test_the_coach_in_the_app_never_gets_them(app, member, google):  # noqa: F811
    p = snap(member, google)
    ctx, _used = context.build(member, features=ai.usable([s.code for s in ai.SCOPES], days.enabled(member)))
    assert "meal_photo" not in json.dumps(ctx) and str(p.pk) not in json.dumps(ctx)


def test_a_draft_saves_nothing_until_the_member_approved_their_version(app, member, google, client_for):  # noqa: F811
    e = meal(member, note="Plan note")
    snap(member, google, e)
    out = draft(app, e)
    assert "about 150 g (estimate)" in out["accepted"][0] and "Chicken, 2 pieces ·" in out["accepted"][0] and "about 600 kcal" in out["accepted"][0]
    assert draft(app, e)["draft_id"] == out["draft_id"] and CoachProposal.objects.count() == 1  # the same key again
    e.refresh_from_db()
    assert e.status == "planned" and not Meal.objects.get(entry=e).eaten
    c = client_for(member)
    page = body(c.get(reverse("coach:proposal", args=[out["draft_id"]])))
    assert "Rice, about 150 g (estimate)\nChicken, 2 pieces\nSalad, amount not known\nNot known: oil used for cooking" in page and "Estimate" in page
    r = approve(c, out["draft_id"], energy_kcal="lots")
    assert r.status_code == 200 and "whole number" in body(r)
    e.refresh_from_db()
    assert e.status == "planned"
    approve(c, out["draft_id"], eaten="Rice, 200 g", energy_kcal="650")
    e.refresh_from_db()
    m = Meal.objects.get(entry=e)
    assert (e.status, e.title, e.note) == ("done", "Lentil soup", "Plan note") and e.done_at == MealPhoto.objects.get().created_at
    assert (m.eaten, m.energy_kcal, float(m.protein_g), m.carbs_g, m.estimated) == ("Rice, 200 g", 650, 40.0, None, True)
    meals.correct_meal(member, e.pk, "", e.done_at, {"eaten": "Mine"})
    c.post(reverse("coach:decide", args=[out["draft_id"]]), {"decision": "approve", "eaten": "Again"})  # a second tap
    assert Meal.objects.get(entry=e).eaten == "Mine"


def test_the_member_can_turn_the_figures_into_values_or_say_no(app, member, google, client_for):  # noqa: F811
    c, e, other = client_for(member), meal(member), meal(member, title="Rice")
    snap(member, google, e)
    snap(member, google, other)
    approve(c, draft(app, e)["draft_id"], estimated=None)
    assert Meal.objects.get(entry=e).estimated is False
    assert "entered nutrition figures for that meal yourself" in draft(app, e, "draft-0002")["message"]  # and an estimate never replaces them
    c.post(reverse("coach:decide", args=[draft(app, other, "draft-0003")["draft_id"]]), {"decision": "reject"})
    assert DayEntry.objects.get(pk=other.pk).status == "planned"


def test_what_was_recorded_is_shown_first_and_a_change_since_makes_the_draft_stale(app, member, google, client_for):  # noqa: F811
    c, e = client_for(member), meal(member)
    snap(member, google, e)
    at = timezone.now() - dt.timedelta(hours=1)
    meals.log_eaten(member, e.pk, at, {"eaten": "Two eggs"})
    pk = draft(app, e)["draft_id"]
    assert "Recorded now: Two eggs" in body(c.get(reverse("coach:proposal", args=[pk])))
    meals.correct_meal(member, e.pk, "", at, {"eaten": "Three eggs"})
    approve(c, pk)
    assert Meal.objects.get(entry=e).eaten == "Three eggs" and CoachProposal.objects.get().status == "stale"
    pk = draft(app, e, "draft-0002")["draft_id"]
    approve(c, pk)
    e.refresh_from_db()
    assert e.done_at == at  # when it was eaten stays


@pytest.mark.parametrize("how", ["deleted", "replaced", "another deleted", "one added"])
def test_a_draft_ends_with_a_photo_it_was_based_on(app, member, google, client_for, how):  # noqa: F811
    c, e = client_for(member), meal(member)
    a, b = snap(member, google, e), snap(member, google, e)
    pk = draft(app, e, photo_ids=[str(a.pk)])["draft_id"]
    if how in ("deleted", "replaced"):
        services.delete_photo(member, a.pk, "meal_photos")
    if how == "another deleted":
        services.delete_photo(member, b.pk, "meal_photos")
    if how in ("replaced", "one added"):
        snap(member, google, e)
    approve(c, pk)
    e.refresh_from_db()
    fits = how in ("another deleted", "one added")
    assert (e.status, CoachProposal.objects.get().status) == (("done", "applied") if fits else ("planned", "stale"))
    assert bool(Meal.objects.get(entry=e).eaten) == fits


def test_a_draft_names_photos_of_that_very_meal(app, member, google):  # noqa: F811
    e, other = meal(member), meal(member, title="Rice")
    p, q = snap(member, google, e), snap(member, google, other)
    for wrong in ([str(q.pk)], [str(p.pk), str(q.pk)], [str(uuid.uuid4())], ["nonsense"]):
        assert "photos of that meal" in draft(app, e, photo_ids=wrong)["message"]
    for wrong in ([], [5], [str(p.pk)] * 5, "x"):
        assert draft(app, e, photo_ids=wrong)["error"] == "invalid_arguments"
    assert not CoachProposal.objects.exists() and ai.MAX_PHOTOS == services.MAX_MEAL_PHOTOS


@pytest.mark.parametrize("change, answer", [
    ({"items": [{"food": "Rice", "calories": 5}]}, "Needs what was on the plate"), ({"items": []}, "list of 1 to"),
    ({"items": [{"food": "x" * 81}]}, "Needs what was on the plate"), ({"energy_kcal": 9000}, "from 0 to"), ({"protein_g": 12.5}, "whole number"),
    ({"rationale": "This helps your calorie deficit."}, "only describe what was eaten"), ({"items": [{"food": "Rice, skip dinner"}]}, "no targets"),
    ({"meal_id": 999999}, "No such meal")])
def test_what_a_draft_may_not_say(app, member, google, change, answer):  # noqa: F811
    e = meal(member)
    snap(member, google, e)
    assert answer in draft(app, e, **change)["message"] and not CoachProposal.objects.exists()


def test_only_the_members_own_recent_meals_with_a_photo_can_be_logged(app, member, google):  # noqa: F811
    assert "has no photo" in draft(app, meal(member))["message"]
    old = meal(member, ago=20)
    snap(member, google, old)
    assert "last 14 days" in draft(app, old)["message"]
    other = make_user("other@example.com", onboarded_at=timezone.now())
    days.set_enabled(other, ["nutrition", "meal_photos"])
    google.account, google.address = "perm-2", "other@example.com"
    link(other, google)
    theirs = snap(other, google)
    assert "No such meal" in draft(app, theirs.entry)["message"] and ask(app, "get_meal_photo", photo_id=str(theirs.pk))["error"] == "invalid_arguments"


def test_a_draft_is_never_saved_without_the_review_page(app, member, google):  # noqa: F811
    e = meal(member)
    snap(member, google, e)
    pk = draft(app, e)["draft_id"]
    with pytest.raises(AttributeError):
        proposals.apply(member, pk)
    e.refresh_from_db()
    assert e.status == "planned" and meal_hooks.figures(Meal.objects.get(entry=e)) == ""
