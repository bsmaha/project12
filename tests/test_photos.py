"""Progress photos (#31). Every image here is drawn by the test; no real photo is ever used."""
import datetime as dt
import io
import json
import os
import struct
import uuid
import zipfile
import zlib
from pathlib import Path
from unittest import mock

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from conftest import make_user
from photos import images, services, storage
from photos.models import PhotoSchedule, ProgressPhoto
from wellness import services as days
from wellness.models import DayEntry, ModuleSetting

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def folder(settings, tmp_path):
    settings.P12_PHOTOS_DIR = str(tmp_path / "photos")
    return tmp_path / "photos"


@pytest.fixture
def member(planned_user):
    days.set_enabled(planned_user, ["photos"])
    return planned_user


@pytest.fixture
def commit(django_capture_on_commit_callbacks):
    return lambda: django_capture_on_commit_callbacks(execute=True)


def picture(size=(300, 400), fmt="JPEG", color="steelblue", **kw):
    out = io.BytesIO()
    Image.new("RGBA" if fmt != "JPEG" else "RGB", size, color).save(out, fmt, **kw)
    return out.getvalue()


def upload(data=None, name="x.jpg"):
    return SimpleUploadedFile(name, picture() if data is None else data, content_type="image/jpeg")


def check_in(user, ago=0, **kw):
    return DayEntry.objects.create(**{"user": user, "module": "photos", "title": "Photo check-in",
                                      "date": user.profile.today() - dt.timedelta(days=ago), **kw})


def photo(user, view="Front", ago=0, entry=None):
    return services.add_photo(user, (entry or check_in(user, ago)).pk, view, upload())


def files(folder):
    return sorted(p.name for p in folder.glob("*")) if folder.exists() else []


def body(r):
    return r.content.decode()


# ---- adding -----------------------------------------------------------------------------------------------------------

def test_front_side_back_and_own_view_make_one_done_check_in(member, client_for, folder):
    c = client_for(member)
    today = member.profile.today().isoformat()
    r = c.post(reverse("photos:new"), {"date": today})
    assert c.post(reverse("photos:new"), {"date": today})["Location"] == r["Location"]  # one a day
    e = DayEntry.objects.get()
    assert e.status == "planned" and r["Location"] == reverse("photos:checkin", args=[e.pk])
    for view in ("front", "Side", " BACK ", "Arms  up"):
        c.post(reverse("photos:add", args=[e.pk]), {"view": view, "photo": upload()})
    e.refresh_from_db()
    assert e.status == "done" and {p.view for p in e.photos.all()} == {"Front", "Side", "Back", "Arms up"}
    assert len(files(folder)) == 8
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


def test_a_second_photo_for_a_view_never_replaces_the_first(member, client_for, folder):
    p = photo(member)
    page = body(client_for(member).post(reverse("photos:add", args=[p.entry_id]), {"view": "FRONT", "photo": upload()}, follow=True))
    assert "already has a Front photo" in page
    assert ProgressPhoto.objects.get() == p and len(files(folder)) == 2
    with pytest.raises(IntegrityError), transaction.atomic():
        ProgressPhoto.objects.create(entry=p.entry, view="Front", width=1, height=1)


def test_no_photos_on_a_later_day_and_a_limit_per_member(member, monkeypatch):
    with pytest.raises(services.Refused, match="later day"):
        photo(member, ago=-1)
    photo(member)
    monkeypatch.setattr(services, "MAX_PHOTOS", 1)
    with pytest.raises(services.Refused, match="limit of 1"):
        photo(member, ago=1)


# ---- what is stored ------------------------------------------------------------------------------------------------------

def test_metadata_never_reaches_the_disk_and_orientation_is_kept(member, folder):
    exif = Image.Exif()
    exif[0x0112] = 6  # turned a quarter
    exif[0x010F] = "SyntheticCam"
    exif.get_ifd(0x8825).update({1: "N", 2: (10.0, 20.0, 30.0)})
    source = picture((400, 300), exif=exif, comment=b"SyntheticComment", icc_profile=b"SyntheticICC" * 20)
    assert b"SyntheticCam" in source and b"SyntheticComment" in source
    p = services.add_photo(member, check_in(member).pk, "Front", upload(source))
    assert (p.width, p.height) == (300, 400)
    for name in files(folder):
        data = (folder / name).read_bytes()
        assert not any(w in data for w in (b"Exif", b"Synthetic", b"http://ns.adobe.com", b"ICC_PROFILE"))
        with Image.open(io.BytesIO(data)) as img:
            assert img.format == "JPEG" and not img.getexif() and img.height > img.width


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP"])
def test_large_photos_become_bounded_jpegs_whatever_they_are_called(fmt):
    out, size = images.clean(io.BytesIO(picture((2400, 3200), fmt)))
    assert size == (1200, 1600)
    for kind, longest in (("full", 1600), ("thumb", 360)):
        with Image.open(io.BytesIO(out[kind])) as img:
            assert img.format == "JPEG" and max(img.size) == longest


def test_transparency_becomes_white():
    out, _ = images.clean(io.BytesIO(picture((200, 200), "PNG", (255, 0, 0, 0))))
    with Image.open(io.BytesIO(out["full"])) as img:
        assert min(img.getpixel((100, 100))) > 250


def test_files_are_private_and_names_say_nothing(member, folder):
    p = photo(member)
    assert files(folder) == [f"{p.pk}-full.jpg", f"{p.pk}-thumb.jpg"]
    assert folder.stat().st_mode & 0o777 == 0o700
    assert all((folder / f).stat().st_mode & 0o777 == 0o600 for f in files(folder))


def png_claiming(width, height):
    """A tiny PNG whose header claims a huge picture."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\0" * 100)) + chunk(b"IEND", b""))


BAD = {
    "text": b"not a photo", "empty-ish": b"\xff\xd8\xff", "svg": b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>",
    "html in a jpeg name": b"<!doctype html><script>alert(1)</script>", "truncated": picture((800, 800), "PNG", (9, 9, 9, 255))[:-200],
    "gif": picture(fmt="GIF"), "tiff": picture(fmt="TIFF"), "tiny": picture((20, 20)), "bomb": png_claiming(40_000, 40_000),
    "too many pixels": png_claiming(4000, 4000), "too many for webp": picture((3000, 3000), "WEBP"), "too long": png_claiming(12_000, 200),
}


@pytest.mark.parametrize("data", BAD.values(), ids=BAD.keys())
def test_bad_files_are_refused_and_leave_nothing(member, client_for, folder, data):
    e = check_in(member)
    r = client_for(member).post(reverse("photos:add", args=[e.pk]), {"view": "Front", "photo": upload(data)}, follow=True)
    assert "photo" in body(r) and "photo added" not in body(r)
    e.refresh_from_db()
    assert e.status == "planned" and not ProgressPhoto.objects.exists() and not files(folder)


def test_an_oversized_upload_is_dropped_while_it_arrives(member, client_for, folder, settings):
    settings.P12_MAX_UPLOAD_BYTES = 100_000
    e = check_in(member)
    url = reverse("photos:add", args=[e.pk])
    c = client_for(member)
    with mock.patch("photos.services.add_photo") as add:
        r = c.post(url, {"view": "Front", "photo": upload(b"x" * 100_001)}, follow=True)
        assert "larger than 12 MB" in body(r)
        c.post(url, {"view": "Front", "other": upload(b"x" * 60_000), "photo": upload(b"x" * 60_000)})  # together
        assert not add.called
        c.post(url, {"view": "Front", "photo": upload(b"x" * 100_000)})
        assert add.called


def test_missing_file_or_view_is_explained(member, client_for):
    e = check_in(member)
    c = client_for(member)
    url = reverse("photos:add", args=[e.pk])
    assert "Choose a photo first" in body(c.post(url, {"view": "Front"}, follow=True))
    assert "short name" in body(c.post(url, {"view": "  ", "photo": upload()}, follow=True))


def test_when_storage_fails_nothing_is_half_added(member, client_for, folder):
    e = check_in(member)
    real = os.open

    def full_disk(path, *a, **k):
        if str(path).endswith("thumb.jpg"):
            raise OSError(28, "No space left on device")
        return real(path, *a, **k)
    with mock.patch("photos.storage.os.open", full_disk):
        r = client_for(member).post(reverse("photos:add", args=[e.pk]), {"view": "Front", "photo": upload()}, follow=True)
    assert "be saved right now" in body(r)
    with mock.patch.object(ProgressPhoto.objects, "create", side_effect=RuntimeError), pytest.raises(RuntimeError):
        photo(member, entry=e)
    e.refresh_from_db()
    assert e.status == "planned" and not ProgressPhoto.objects.exists() and not files(folder)


# ---- who can see one -----------------------------------------------------------------------------------------------------

def test_only_the_owner_gets_a_photo_and_it_is_never_cached(member, client_for, client):
    p = photo(member)
    other = make_user("b@example.com", onboarded_at=timezone.now())
    days.set_enabled(other, ["photos"])
    c, stranger = client_for(member), client_for(other)
    for name in ("photos:image", "photos:thumb"):
        url = reverse(name, args=[p.pk])
        r = c.get(url)
        assert r.status_code == 200 and r["Content-Type"] == "image/jpeg" and b"".join(r.streaming_content)[:2] == b"\xff\xd8"
        assert r["Cache-Control"] == "no-store, private" and r["X-Content-Type-Options"] == "nosniff"
        assert r["Cross-Origin-Resource-Policy"] == "same-origin"
        assert stranger.get(url).status_code == 404
        r = client.get(url)
        assert r.status_code == 302 and "/account/login/" in r["Location"]
    assert c.get(reverse("photos:image", args=[uuid.uuid4()])).status_code == 404


def test_another_member_cannot_change_compare_or_download(member, client_for, folder):
    p = photo(member)
    photo(member, ago=30)
    other = make_user("b@example.com", onboarded_at=timezone.now())
    days.set_enabled(other, ["photos"])
    c = client_for(other)
    for name, pk in (("add", p.entry_id), ("delete_checkin", p.entry_id), ("delete_photo", p.pk), ("checkin", p.entry_id)):
        assert c.post(reverse(f"photos:{name}", args=[pk]), {"view": "Side", "photo": upload()}).status_code == 404
    assert c.get(reverse("photos:checkin", args=[p.entry_id])).status_code == 404
    assert str(p.pk) not in body(c.get(reverse("photos:compare"), {"view": "Front", "a": p.entry_id, "b": p.entry_id}))
    assert c.get(reverse("photos_export", args=[1])).status_code == 404
    assert ProgressPhoto.objects.count() == 2 and len(files(folder)) == 4


def test_a_check_in_of_another_module_is_not_a_photo_check_in(member, client_for):
    days.set_enabled(member, ["photos", "nutrition"])
    meal = check_in(member, module="nutrition")
    assert client_for(member).get(reverse("photos:checkin", args=[meal.pk])).status_code == 404
    assert client_for(member).post(reverse("photos:add", args=[meal.pk]), {"view": "Front", "photo": upload()}).status_code == 404


def test_changes_need_post(member, client_for):
    p = photo(member)
    c = client_for(member)
    for name, args in (("new", []), ("add", [p.entry_id]), ("delete_checkin", [p.entry_id]), ("delete_photo", [p.pk])):
        assert c.get(reverse(f"photos:{name}", args=args)).status_code == 405
    assert ProgressPhoto.objects.exists()


# ---- off -------------------------------------------------------------------------------------------------------------------

def test_off_hides_everything_but_the_member_can_still_download_and_delete(member, client_for, folder, commit):
    c = client_for(member)
    p = photo(member)
    assert reverse("photos:journal") in body(c.get(reverse("progress")))
    days.set_enabled(member, [])
    assert "photos" not in body(c.get(reverse("progress"))).lower()
    urls = [reverse(f"photos:{n}") for n in ("journal", "compare", "schedule")]
    urls += [reverse("photos:checkin", args=[p.entry_id]), reverse("photos:image", args=[p.pk]), reverse("photos:thumb", args=[p.pk])]
    assert {c.get(u).status_code for u in urls} == {403}
    assert c.post(reverse("photos:add", args=[p.entry_id]), {"view": "Side", "photo": upload()}).status_code == 403
    assert reverse("photos_export", args=[1]) in body(c.get(reverse("data:home")))
    assert c.get(reverse("photos_export", args=[1])).status_code == 200
    with commit():
        r = c.post(reverse("features_delete"), {"modules": ["photos"], "confirm": "delete"}, follow=True)
    assert "Deleted 1 saved item." in body(r) and not files(folder)


def writes(user, entry, photo):
    """Every write there is, called the way a view that already passed its own check would."""
    today = user.profile.today()
    return [lambda: services.open_day(user, today - dt.timedelta(days=9)),
            lambda: services.change(user, entry.pk, {"date": today, "title": "Changed", "note": ""}),
            lambda: services.add_photo(user, entry.pk, "Side", upload()),
            lambda: services.delete_photo(user, photo.pk), lambda: services.delete_check_in(user, entry.pk),
            lambda: services.set_schedule(user, 4, today), lambda: services.top_up(user)]


def test_services_refuse_every_write_while_off_or_for_someone_else(member, folder):
    p = photo(member)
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
    assert p.entry.title == "Photo check-in" and DayEntry.objects.count() == 1 and len(files(folder)) == 2


def test_a_write_that_loses_the_race_with_turning_off_answers_403(member, client_for):
    e = check_in(member)
    with mock.patch("photos.views.days.day_modules", return_value=["photos"]):
        days.set_enabled(member, [])
        assert client_for(member).post(reverse("photos:add", args=[e.pk]), {"view": "Front", "photo": upload()}).status_code == 403


@pytest.mark.django_db(transaction=True)
def test_turning_off_waits_for_an_upload_in_progress(member, folder):
    """Another connection turns the module off while the photo is being decoded: it must wait for the commit."""
    import threading
    from django.db import connection
    e, real, order = check_in(member), images.clean, []

    def off():
        days.set_enabled(member, [])
        order.append("off")
        connection.close()
    t = threading.Thread(target=off)

    def slow(f):
        t.start()
        t.join(0.5)
        order.append("decoded")
        return real(f)
    with mock.patch("photos.images.clean", slow):
        services.add_photo(member, e.pk, "Front", upload())
    t.join(10)
    assert order == ["decoded", "off"] and ProgressPhoto.objects.count() == 1 and len(files(folder)) == 2


def test_undo_keeps_photos_and_a_new_schedule_leaves_them_alone(member, client_for):
    services.set_schedule(member, 1, member.profile.today())
    e = services.check_ins(member).order_by("date").first()
    p = photo(member, entry=e)
    client_for(member).post(reverse("wellness:record", args=[e.pk]), {"status": "planned"})
    services.set_schedule(member, 2, member.profile.today())
    services.set_schedule(member, 0, member.profile.today())
    assert list(services.check_ins(member)) == [e] and list(e.photos.all()) == [p]
    photo(member, "Side", entry=e)
    e.refresh_from_db()
    assert e.status == "done"


# ---- deleting --------------------------------------------------------------------------------------------------------------

def test_deleting_removes_the_files_too(member, client_for, folder, commit):
    c = client_for(member)
    e = check_in(member)
    front, side = photo(member, entry=e), photo(member, "Side", entry=e)
    with commit():
        c.post(reverse("photos:delete_photo", args=[front.pk]))
    assert files(folder) == [f"{side.pk}-full.jpg", f"{side.pk}-thumb.jpg"]
    with commit():
        c.post(reverse("photos:delete_checkin", args=[e.pk]))
    assert not files(folder) and not DayEntry.objects.exists()


def test_the_shared_entry_pages_never_delete_photos_without_showing_them(member, client_for):
    p = photo(member)
    c = client_for(member)
    for name in ("edit", "delete"):
        r = c.post(reverse(f"wellness:{name}", args=[p.entry_id]))
        assert r["Location"] == reverse("photos:checkin", args=[p.entry_id])
    assert ProgressPhoto.objects.exists()


def test_deleting_the_account_removes_the_files_only_once_it_is_certain(member, folder, commit):
    from accounts.views import delete_user
    photo(member)
    services.set_schedule(member, 4, member.profile.today())
    pk = member.pk
    with pytest.raises(RuntimeError), transaction.atomic():
        delete_user(member)
        raise RuntimeError
    assert len(files(folder)) == 2
    with commit():
        delete_user(type(member).objects.get(pk=pk))
    assert not files(folder) and not ProgressPhoto.objects.exists() and not PhotoSchedule.objects.exists()


def test_sweep_finds_only_old_files_without_a_photo(member, folder, capsys):
    p = photo(member)
    for age, name in ((7200, f"{uuid.uuid4()}-full.jpg"), (0, f"{uuid.uuid4()}-full.jpg"), (7200, "notes.jpg")):
        (folder / name).write_bytes(b"x")
        os.utime(folder / name, (timezone.now().timestamp() - age,) * 2)
    os.utime(storage.path(p.pk), (0, 0))
    call_command("sweep_photos")
    assert "1 orphaned files found\n0 photos without" in capsys.readouterr().out and len(files(folder)) == 5
    call_command("sweep_photos", "--delete")
    assert len(files(folder)) == 4 and storage.path(p.pk).exists() and (folder / "notes.jpg").exists()
    storage.path(p.pk, "thumb").unlink()
    call_command("sweep_photos")
    assert "1 photos without" in capsys.readouterr().out and ProgressPhoto.objects.exists()  # reported, never deleted


# ---- the member's copy, and nobody else's -----------------------------------------------------------------------------------

def test_photo_download_is_separate_and_complete(member, client_for, monkeypatch):
    c = client_for(member)
    e = check_in(member, ago=60, note="synthetic")
    photo(member, "Front", entry=e)
    photo(member, "../Side view", entry=e)
    photo(member, "Front")
    monkeypatch.setattr(services, "EXPORT_PART", 2)
    page = body(c.get(reverse("data:home")))
    assert "Download photos 1 to 2" in page and "Download photo 3" in page
    r = c.get(reverse("photos_export", args=[1]))
    assert r["Content-Disposition"].startswith("attachment") and r["Cache-Control"] == "no-store, private"
    with zipfile.ZipFile(io.BytesIO(b"".join(r.streaming_content))) as z:
        rows = json.loads(z.read("photos.json"))["photos"]
        assert [(x["view"], x["note"], x["date"]) for x in rows] == [(v, "synthetic", e.date.isoformat()) for v in ("Front", "../Side view")]
        assert set(z.namelist()) == {"photos.json", *(x["file"] for x in rows)} and all("/" not in n for n in z.namelist())
        assert z.read(rows[0]["file"])[:2] == b"\xff\xd8"
    assert c.get(reverse("photos_export", args=[3])).status_code == c.get(reverse("photos_export", args=[0])).status_code == 404


def test_photos_are_in_no_export_ai_context_or_email(member, client_for):
    from accounts.models import EmailDelivery
    from coach import context
    from django.core import mail
    from wellness import ai
    from training.exchange import EXPORT_PARTS, build_export
    p = photo(member, "Synthetic pose")
    text = json.dumps(build_export(member, {c for c, *_ in EXPORT_PARTS}))
    assert str(p.pk) not in text and "Synthetic pose" not in text
    root = Path(context.__file__).parents[1]
    for f in [*root.joinpath("coach").rglob("*.py"), *root.joinpath("connector").rglob("*.py"), root / "wellness" / "ai.py"]:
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

def test_compare_defaults_to_oldest_and_newest_and_keeps_dates_across_views(member, client_for):
    c = client_for(member)
    assert "two different days" in body(c.get(reverse("photos:compare")))
    old, mid, new = (check_in(member, ago=a) for a in (60, 30, 0))
    a, m, b = (photo(member, "Front", entry=e) for e in (old, mid, new))
    side = photo(member, "Side", entry=old)
    url = reverse("photos:compare")

    def shown(**q):
        page = body(c.get(url, q))
        return [p for p in (a, m, b, side) if f'src="{reverse("photos:image", args=[p.pk])}"' in page], page
    assert shown()[0] == [a, b]
    assert shown(view="Front", a=old.pk, b=mid.pk)[0] == [a, m]
    found, page = shown(view="Side", a=old.pk, b=new.pk)
    assert found == [side] and "No Side photo on this day." in page
    assert shown(view="nope", a="x", b="999999999")[0] == [a, b]


# ---- the day a check-in belongs to -------------------------------------------------------------------------------------------

def test_day_name_and_note_can_be_corrected_but_photos_never_move_to_the_future(member, client_for):
    p = photo(member)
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


def test_repeat_plans_ahead_once_and_changes_only_what_is_still_planned(member, client_for):
    c = client_for(member)
    today = member.profile.today()
    done = photo(member).entry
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

def test_the_switch_is_off_unless_the_server_sets_it():
    import subprocess
    import sys
    env = {k: v for k, v in os.environ.items() if k != "P12_PHOTOS"}
    for value, expected in ((None, "False"), ("0", "False"), ("1", "True")):
        out = subprocess.run([sys.executable, "-c", "from config import settings; print(settings.P12_PHOTOS)"], check=True, text=True,
                             capture_output=True, env={**env, "P12_TESTING": "1", **({"P12_PHOTOS": value} if value else {})})
        assert out.stdout.strip() == expected
    assert "\nP12_PHOTOS=0\n" in (Path(__file__).parents[1] / "deploy" / "project12.env.example").read_text()


def test_with_the_switch_off_nobody_can_turn_photos_on(planned_user, client_for, settings):
    settings.P12_PHOTOS = False
    c = client_for(planned_user)
    page = body(c.get(reverse("settings_features")))
    assert 'value="photos"' not in page and 'value="measurements"' in page
    assert "Progress photos" not in body(c.get(reverse("privacy")))
    c.post(reverse("settings_features"), {"modules": ["photos", "measurements"]})  # a form that says it anyway
    assert days.enabled(planned_user) == ["measurements"] and not ModuleSetting.objects.filter(module="photos").exists()
    assert c.get(reverse("photos:journal")).status_code == 403


def test_with_the_switch_off_photos_stop_everywhere_but_stay_the_members_own(member, client_for, settings, folder, commit):
    p = photo(member)
    days.set_reminders(member, ["photos"])
    planned = check_in(member)
    settings.P12_PHOTOS = False
    c = client_for(member)
    today = member.profile.today()
    for name, args in (("journal", []), ("compare", []), ("schedule", []), ("checkin", [planned.pk]), ("image", [p.pk]), ("thumb", [p.pk])):
        assert c.get(reverse(f"photos:{name}", args=args)).status_code == 403, name
    c.post(reverse("photos:add", args=[planned.pk]), {"view": "Side", "photo": upload()})
    c.post(reverse("wellness:record", args=[planned.pk]), {"status": "done"})
    with pytest.raises(days.ModuleOff), transaction.atomic():
        services.add_photo(member, planned.pk, "Side", upload())
    planned.refresh_from_db()
    assert planned.status == "planned" and ProgressPhoto.objects.count() == 1
    for url in (reverse("today"), reverse("plan"), reverse("progress"), reverse("profile"), reverse("settings_reminders")):
        assert "hoto" not in body(c.get(url)), url
    assert days.agenda(member, today) is None and not days.planned_for_reminder(member, today)

    c.post(reverse("settings_features"), {"modules": ["nutrition"]})  # saving the page without it changes nothing for later
    assert ModuleSetting.objects.get(user=member, module="photos").enabled
    data = body(c.get(reverse("data:home")))
    assert "Progress photos" in data and c.get(reverse("photos_export", args=[1])).status_code == 200
    with commit():
        c.post(reverse("features_delete"), {"modules": ["photos"], "confirm": "delete"})
    assert not ProgressPhoto.objects.exists() and not list(folder.glob("*.jpg"))
