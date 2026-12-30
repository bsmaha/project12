"""Optional feature settings and day entries (#30). Synthetic data only."""
import datetime as dt
import json
import re
import threading
from unittest import mock
from zoneinfo import ZoneInfo

import pytest
from django.core import mail
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.urls import reverse
from django.utils import timezone

from accounts import emails
from accounts.models import EmailDelivery
from conftest import make_user
from training import planner
from training.models import ScheduledSession
from wellness import services
from wellness.models import DayEntry, ModuleSetting
from wellness.modules import BY_CODE, CODES, DAY_CODES

pytestmark = pytest.mark.django_db


def entry(user, **kw):
    return DayEntry.objects.create(**{"user": user, "module": "nutrition", "date": user.profile.today(), "title": "Lentil soup", **kw})


def at(user, day, hour, minute=0):
    """Freeze 'now' at a wall-clock time in the member's timezone."""
    moment = dt.datetime.combine(day, dt.time(hour, minute), tzinfo=user.profile.tz)
    return mock.patch("django.utils.timezone.now", return_value=moment.astimezone(dt.UTC))


def body(response):
    return response.content.decode()


# ---- off by default -------------------------------------------------------------------------------------------------

def test_everything_is_off_without_a_choice_and_pages_do_not_change(planned_user, client_for):
    c = client_for(planned_user)
    assert services.enabled(planned_user) == []
    before = {n: re.sub(r'csrfmiddlewaretoken" value="[^"]+', "", body(c.get(reverse(n)))) for n in ("today", "plan", "settings_reminders", "data:home")}
    entry(planned_user)  # stored, but its module is off
    services.set_enabled(planned_user, ["strength"])  # adds nothing to a day
    for n in ("today", "plan", "settings_reminders"):
        assert re.sub(r'csrfmiddlewaretoken" value="[^"]+', "", body(c.get(reverse(n)))) == before[n]
    assert "Lentil soup" not in before["today"] and "/app/day/" not in before["plan"] + before["today"]
    assert c.get(reverse("wellness:day", args=[planned_user.profile.today().isoformat()]))["Location"] == reverse("plan")


def test_signup_and_onboarding_never_turn_anything_on(user):
    assert not ModuleSetting.objects.filter(user=user).exists()


@pytest.mark.parametrize("code", CODES)
def test_each_module_turns_on_and_off_alone(planned_user, client_for, code):
    c = client_for(planned_user)
    needs = [BY_CODE[code].needs] if BY_CODE[code].needs else []
    c.post(reverse("settings_features"), {"modules": [code, "made-up", *needs]})
    assert services.enabled(planned_user) == [*needs, code]
    assert (services.agenda(planned_user, planned_user.profile.today()) is not None) == (code in DAY_CODES or bool(needs) or code == "alcohol")
    assert c.get(reverse("today")).status_code == c.get(reverse("plan")).status_code == 200
    c.post(reverse("settings_features"), {})
    assert services.enabled(planned_user) == []


def test_turning_off_hides_keeps_and_stops_reminders_and_back_on_restores_without_emails(planned_user, client_for):
    c = client_for(planned_user)
    services.set_enabled(planned_user, ["nutrition", "photos"])
    services.set_reminders(planned_user, ["nutrition"])
    e = entry(planned_user, status="done", done_at=timezone.now())
    assert "Lentil soup" in body(c.get(reverse("today")))
    c.post(reverse("settings_features"), {"modules": ["photos"]})
    assert "Lentil soup" not in body(c.get(reverse("today")))
    c.post(reverse("settings_features"), {"modules": ["nutrition", "photos"]})
    assert "Lentil soup" in body(c.get(reverse("today")))
    e.refresh_from_db()
    assert e.status == "done"
    assert services.reminder_modules(planned_user) == []


# ---- access ----------------------------------------------------------------------------------------------------------

def test_writes_to_a_module_that_is_off_are_refused(planned_user, client_for):
    c = client_for(planned_user)
    services.set_enabled(planned_user, ["photos"])
    e = entry(planned_user)
    day = planned_user.profile.today().isoformat()
    assert c.post(reverse("wellness:add"), {"module": "nutrition", "title": "x", "date": day}).status_code == 403
    for name, data in (("edit", {"title": "x", "date": day, "status": "planned"}), ("record", {"status": "done"}), ("delete", {})):
        assert c.post(reverse(f"wellness:{name}", args=[e.pk]), data).status_code == 403
    assert c.get(reverse("wellness:edit", args=[e.pk])).status_code == 403
    e.refresh_from_db()
    assert (DayEntry.objects.count(), e.title, e.status) == (1, "Lentil soup", "planned")
    services.set_enabled(planned_user, [])
    assert c.get(reverse("wellness:add")).status_code == 403


def test_another_member_cannot_see_or_change_an_entry(planned_user, client_for):
    services.set_enabled(planned_user, ["nutrition"])
    e = entry(planned_user)
    other = make_user("b@example.com", onboarded_at=timezone.now())
    services.set_enabled(other, ["nutrition"])
    c = client_for(other)
    for name in ("edit", "record", "delete"):
        assert c.post(reverse(f"wellness:{name}", args=[e.pk]), {"status": "done"}).status_code == 404
    assert c.get(reverse("wellness:edit", args=[e.pk])).status_code == 404
    assert "Lentil soup" not in body(c.get(reverse("wellness:day", args=[e.date.isoformat()])))
    c.post(reverse("features_delete"), {"modules": ["nutrition"], "confirm": "delete"})
    assert DayEntry.objects.filter(pk=e.pk, status="planned").exists()


def test_signed_out_and_get_requests_change_nothing(planned_user, client, client_for):
    services.set_enabled(planned_user, ["nutrition"])
    e = entry(planned_user)
    assert "/account/login/" in client.post(reverse("wellness:record", args=[e.pk]), {"status": "done"})["Location"]
    c = client_for(planned_user)
    assert c.get(reverse("wellness:record", args=[e.pk])).status_code == 405
    assert c.get(reverse("wellness:delete", args=[e.pk])).status_code == 405
    e.refresh_from_db()
    assert e.status == "planned"


def test_the_services_themselves_check_module_owner_and_status(planned_user):
    e = entry(planned_user)
    today = planned_user.profile.today()
    for write in (lambda: services.record(planned_user, e.pk, "done"), lambda: services.delete(planned_user, e.pk),
                  lambda: services.add(planned_user, "nutrition", title="x", date=today)):
        with pytest.raises(services.ModuleOff):
            write()
    services.set_enabled(planned_user, ["nutrition"])
    with pytest.raises(ValueError):
        services.record(planned_user, e.pk, "eaten")
    other = make_user("b@example.com")
    services.set_enabled(other, ["nutrition"])
    for write in (lambda: services.record(other, e.pk, "done"), lambda: services.delete(other, e.pk)):
        with pytest.raises(DayEntry.DoesNotExist):
            write()
    e.refresh_from_db()
    assert e.status == "planned" and DayEntry.objects.count() == 1


def _while_locked(change, write):
    """Runs `change` in an open transaction, starts `write` on another connection, then commits. Returns what write did."""
    out = []

    def run():
        try:
            out.append(write())
        except Exception as err:  # noqa: BLE001 - the outcome under test
            out.append(err)
        finally:
            connection.close()
    t = threading.Thread(target=run)
    with transaction.atomic():
        change()
        t.start()
        t.join(0.5)
        assert t.is_alive(), out  # waiting for this transaction, not deciding on old data
    t.join(10)
    return out[0]


@pytest.mark.django_db(transaction=True)
def test_a_write_waits_for_a_simultaneous_turn_off_or_deletion():
    u = make_user(onboarded_at=timezone.now())
    services.set_enabled(u, ["nutrition"])
    e = entry(u)
    assert isinstance(_while_locked(lambda: services.set_enabled(u, []), lambda: services.record(u, e.pk, "done")), services.ModuleOff)
    e.refresh_from_db()
    assert e.status == "planned"
    services.set_enabled(u, ["nutrition"])
    assert isinstance(_while_locked(lambda: services.delete_entries(u, "nutrition"), lambda: services.record(u, e.pk, "done")),
                      DayEntry.DoesNotExist)
    assert not DayEntry.objects.exists()
    # and the other way round: deleting waits for a write in progress, then removes what it added
    assert _while_locked(lambda: services.add(u, "nutrition", title="Oats", date=u.profile.today()),
                         lambda: services.delete_entries(u, "nutrition")) == 1
    assert not DayEntry.objects.exists()


# ---- the day ---------------------------------------------------------------------------------------------------------

def test_today_combines_every_module_in_time_order_with_any_time_last(planned_user, client_for):
    c = client_for(planned_user)
    services.set_enabled(planned_user, CODES)
    assert "Nothing else planned" in body(c.get(reverse("today")))
    entry(planned_user, title="Photo day", module="photos")
    entry(planned_user, title="Supper", time=dt.time(19))
    entry(planned_user, title="Vitamin D", module="supplements", time=dt.time(8))
    entry(planned_user, title="Waist", module="measurements", time=dt.time(7, 30))
    entry(planned_user, title="Not today", date=planned_user.profile.today() + dt.timedelta(days=1))
    page = body(c.get(reverse("today")))
    order = [page.index(t) for t in ("Waist", "Vitamin D", "Supper", "Photo day")]
    assert order == sorted(order) and "Not today" not in page


def test_entries_show_on_rest_and_paused_days(planned_user, client_for):
    c = client_for(planned_user)
    services.set_enabled(planned_user, ["nutrition"])
    entry(planned_user)
    ScheduledSession.objects.filter(user=planned_user).delete()
    ScheduledSession.objects.create(user=planned_user, date=planned_user.profile.today() + dt.timedelta(days=20), kind="mobility",
                                    plan_version=planner.latest_version(planned_user), title="M", week=3, day_number=1, seq=0)
    page = body(c.get(reverse("today")))
    assert "Rest day" in page and "Lentil soup" in page
    planner.pause(planned_user, "pain")
    page = body(c.get(reverse("today")))
    assert "Plan paused" in page and "Lentil soup" in page


def test_plan_calendar_counts_entries_and_opens_the_day(planned_user, client_for):
    c = client_for(planned_user)
    services.set_enabled(planned_user, ["nutrition", "supplements"])
    s = ScheduledSession.objects.filter(user=planned_user, date__gt=planned_user.profile.today()).first()
    entry(planned_user, date=s.date)
    entry(planned_user, date=s.date, module="supplements", title="Vitamin D", status="done", done_at=timezone.now())
    page = body(c.get(reverse("plan")))
    url = reverse("wellness:day", args=[s.date.isoformat()])
    assert "2 entries · 1 done" in page and url in page
    day = body(c.get(url))
    assert s.title in day and "Lentil soup" in day and "Vitamin D" in day


@pytest.mark.parametrize("day", ["nope", "2027-02-30", "0001-01-01", "9999-12-31"])
def test_a_bad_day_is_not_found(planned_user, client_for, day):
    services.set_enabled(planned_user, ["nutrition"])
    assert client_for(planned_user).get(f"/app/day/{day}/").status_code == 404


def test_moving_or_replanning_workouts_never_moves_entries(planned_user):
    services.set_enabled(planned_user, ["nutrition"])
    s = ScheduledSession.objects.filter(user=planned_user, kind="strength", date__gte=planned_user.profile.today()).first()
    entry(planned_user, date=s.date)
    before = list(DayEntry.objects.values("pk", "date", "time", "status", "updated_at"))
    planner.postpone(s)
    planner.revise_from_settings(planned_user)
    planner.pause(planned_user, "unwell")
    planner.resume(planned_user, reduced=True)
    assert list(DayEntry.objects.values("pk", "date", "time", "status", "updated_at")) == before


# ---- adding, recording, correcting -------------------------------------------------------------------------------------

def test_add_edit_and_delete_a_planned_entry(planned_user, client_for):
    c = client_for(planned_user)
    services.set_enabled(planned_user, ["nutrition"])
    today = planned_user.profile.today()
    r = c.post(reverse("wellness:add"), {"module": "nutrition", "title": "Oats", "date": today.isoformat(), "time": "07:15"})
    assert r["Location"] == reverse("today")
    e = DayEntry.objects.get()
    assert (e.time, e.origin, e.status) == (dt.time(7, 15), "", "planned")
    later = today + dt.timedelta(days=2)
    r = c.post(reverse("wellness:edit", args=[e.pk]), {"title": "Porridge", "date": later.isoformat(), "time": "", "status": "planned"})
    assert r["Location"] == reverse("wellness:day", args=[later.isoformat()])
    e.refresh_from_db()
    assert (e.title, e.date, e.time) == ("Porridge", later, None)
    c.post(reverse("wellness:delete", args=[e.pk]))
    assert not DayEntry.objects.exists()


@pytest.mark.parametrize("bad", [{"title": ""}, {"date": "x/y"}, {"date": ""}, {"date": "1999-01-01"}, {"time": "99:99"}, {"title": "x" * 81}])
def test_invalid_entries_are_explained_and_not_saved(planned_user, client_for, bad):
    services.set_enabled(planned_user, ["nutrition"])
    data = {"module": "nutrition", "title": "Oats", "date": planned_user.profile.today().isoformat(), **bad}
    r = client_for(planned_user).post(reverse("wellness:add"), data)
    assert r.status_code == 200 and "p12-error" in body(r)
    assert not DayEntry.objects.exists()


def test_recording_is_one_tap_and_a_retry_changes_nothing(planned_user, client_for):
    c = client_for(planned_user)
    services.set_enabled(planned_user, ["nutrition"])
    e = entry(planned_user)
    url = reverse("wellness:record", args=[e.pk])
    c.post(url, {"status": "done"})
    e.refresh_from_db()
    first = e.done_at
    assert e.status == "done" and first
    c.post(url, {"status": "done"})
    page = body(c.post(url, {"status": "skipped"}, follow=True))  # a stale page can't overwrite a record
    e.refresh_from_db()
    assert (e.status, e.done_at) == ("done", first) and "Already recorded as done" in page
    c.post(url, {"status": "planned"})
    c.post(url, {"status": "skipped"})
    e.refresh_from_db()
    assert (e.status, e.done_at) == ("skipped", None)
    assert c.post(url, {"status": "eaten"}).status_code == 400


def test_missed_is_shown_never_stored_and_can_be_recorded_late(planned_user, client_for):
    c = client_for(planned_user)
    services.set_enabled(planned_user, ["nutrition"])
    e = entry(planned_user, date=planned_user.profile.today() - dt.timedelta(days=1))
    url = reverse("wellness:day", args=[e.date.isoformat()])
    assert "Missed" in body(c.get(url)) and services.agenda(planned_user, e.date)["rows"][0]["status_label"] == "Missed"
    e.refresh_from_db()
    assert e.status == "planned"
    c.post(reverse("wellness:record", args=[e.pk]), {"status": "done"})
    assert services.agenda(planned_user, e.date)["rows"][0]["status_label"].startswith("Done ")


def test_a_later_day_can_be_skipped_but_not_done(planned_user):
    services.set_enabled(planned_user, ["nutrition"])
    e = entry(planned_user, date=planned_user.profile.today() + dt.timedelta(days=1))
    with pytest.raises(services.Refused):
        services.record(planned_user, e.pk, "done")
    assert services.record(planned_user, e.pk, "skipped").status == "skipped"


def test_correcting_a_recorded_entry_keeps_what_was_planned(planned_user, client_for):
    c = client_for(planned_user)
    services.set_enabled(planned_user, ["nutrition"])
    yesterday = planned_user.profile.today() - dt.timedelta(days=1)
    e = entry(planned_user, date=yesterday, time=dt.time(12), status="done", done_at=timezone.now())
    url = reverse("wellness:edit", args=[e.pk])
    data = {"status": "done", "done_date": yesterday.isoformat(), "done_time": "12:40", "note": "half", "title": "Other", "date": "2027-01-01"}
    assert c.post(url, data).status_code == 302
    e.refresh_from_db()
    assert (e.title, e.date, e.time, e.note) == ("Lentil soup", yesterday, dt.time(12), "half")
    assert e.done_at.astimezone(planned_user.profile.tz).strftime("%H:%M") == "12:40"
    future = planned_user.profile.today() + dt.timedelta(days=1)
    assert "happened yet" in body(c.post(url, {**data, "done_date": future.isoformat()}))
    assert "within a year" in body(c.post(url, {**data, "done_date": "0001-01-01"}))
    c.post(url, {**data, "status": "planned", "note": "stale form"})  # opened before it was recorded
    e.refresh_from_db()
    assert e.note == "half"


def test_database_refuses_done_without_a_time_and_a_repeated_origin(planned_user):
    for bad in ({"status": "done"}, {"status": "planned", "done_at": timezone.now()}):
        with pytest.raises(IntegrityError), transaction.atomic():
            entry(planned_user, **bad)
    entry(planned_user, origin="schedule:1:2027-01-04")
    with pytest.raises(IntegrityError), transaction.atomic():
        entry(planned_user, origin="schedule:1:2027-01-04")
    entry(planned_user)
    entry(planned_user)  # by hand: the same meal twice is allowed


# ---- local time and clock changes --------------------------------------------------------------------------------------

def test_local_day_and_clock_changes():
    u = make_user(timezone="America/New_York", onboarded_at=timezone.now())
    services.set_enabled(u, ["nutrition"])
    with mock.patch("django.utils.timezone.now", return_value=dt.datetime(2027, 1, 5, 3, 0, tzinfo=dt.UTC)):  # still 4 Jan there
        e = entry(u, time=dt.time(21))
        assert e.date == dt.date(2027, 1, 4)
        services.record(u, e.pk, "done")
        assert services.agenda(u, e.date)["rows"][0]["status_label"] == "Done 22:00"
    p = u.profile
    assert services.local_moment(p, dt.date(2027, 3, 14), dt.time(2, 30)) is None  # skipped
    assert services.local_moment(p, dt.date(2027, 11, 7), dt.time(1, 30)).astimezone(dt.UTC).hour == 5  # first pass
    # 08:00 stays 08:00 on both sides of the change
    for day in (dt.date(2027, 3, 13), dt.date(2027, 3, 14)):
        entry(u, date=day, time=dt.time(8))
        assert services.agenda(u, day)["rows"][0]["time"] == "08:00"


def test_saving_a_repeated_hour_unchanged_keeps_the_exact_moment(catalog, client_for):
    u = make_user(timezone="America/New_York", onboarded_at=timezone.now())
    services.set_enabled(u, ["nutrition"])
    second_pass = dt.datetime(2026, 11, 1, 1, 30, 12, tzinfo=ZoneInfo("America/New_York")).replace(fold=1).astimezone(dt.UTC)
    e = entry(u, date=dt.date(2026, 11, 1), status="done", done_at=second_pass)
    with mock.patch("django.utils.timezone.now", return_value=dt.datetime(2026, 11, 2, 12, tzinfo=dt.UTC)):
        from wellness.forms import RecordedForm
        form = RecordedForm(u.profile, e, {"note": "ok", "done_date": "2026-11-01", "done_time": "01:30"})
        assert form.is_valid() and form.cleaned_data["done_at"] == second_pass


# ---- reminders ---------------------------------------------------------------------------------------------------------

@pytest.fixture
def quiet_user(planned_user):
    """No workouts today and workout emails off."""
    ScheduledSession.objects.filter(user=planned_user).delete()
    services.set_enabled(planned_user, ["nutrition", "supplements"])
    return planned_user


def test_entry_reminders_need_the_module_on_and_its_own_opt_in(quiet_user):
    u, day = quiet_user, dt.date(2027, 1, 5)
    entry(u, date=day, title="Private title", note="Private note")
    with at(u, day, 9):
        call_command("send_reminders")
        assert not mail.outbox
        services.set_reminders(u, ["supplements"])  # a different category
        call_command("send_reminders")
        assert not mail.outbox
        services.set_reminders(u, ["nutrition"])
        services.set_enabled(u, ["supplements"])
        call_command("send_reminders")
        assert not mail.outbox
        services.set_enabled(u, ["nutrition"])
        services.set_reminders(u, ["nutrition"])
        call_command("send_reminders")
        call_command("send_reminders")
    [m] = mail.outbox
    assert m.subject == "Your day in Project12"
    text = m.subject + m.body + m.alternatives[0][0]
    assert "You have 1 entry planned for today." in m.body
    assert not any(w in text for w in ("Private", "Meal", "utrition", "upplement"))


def test_recorded_entries_and_quiet_hours_send_nothing(quiet_user):
    u, day = quiet_user, dt.date(2027, 1, 5)
    services.set_reminders(u, ["nutrition"])
    e = entry(u, date=day)
    for hour in (3, 6, 22):  # quiet, before the chosen 07:30, quiet
        with at(u, day, hour):
            call_command("send_reminders")
    with at(u, day, 9):
        services.record(u, e.pk, "skipped")
        call_command("send_reminders")
    assert not mail.outbox


def test_workout_and_entries_share_one_email_a_day(planned_user):
    u = planned_user
    s = ScheduledSession.objects.filter(user=u, date__gt=u.profile.today(), kind="strength").first()
    services.set_enabled(u, ["nutrition"])
    services.set_reminders(u, ["nutrition"])
    entry(u, date=s.date)
    type(u.profile).objects.filter(pk=u.profile.pk).update(reminder_enabled=True)
    with at(u, s.date, 9):
        call_command("send_reminders")
        call_command("send_reminders")
    daily = [m for m in mail.outbox if "week" not in m.subject]
    assert len(daily) == 1 == EmailDelivery.objects.filter(kind="reminder").count()
    assert daily[0].subject == "Today's Project12 session"
    assert s.title in daily[0].body and "1 other entry planned" in daily[0].body


def test_a_paused_plan_still_reminds_about_entries_but_not_workouts(planned_user):
    u = planned_user
    s = ScheduledSession.objects.filter(user=u, date__gt=u.profile.today(), kind="strength").first()
    services.set_enabled(u, ["nutrition"])
    services.set_reminders(u, ["nutrition"])
    entry(u, date=s.date)
    type(u.profile).objects.filter(pk=u.profile.pk).update(reminder_enabled=True, paused_at=timezone.now())
    with at(u, s.date, 9):
        call_command("send_reminders")
    [m] = mail.outbox
    assert s.title not in m.body and "1 entry planned" in m.body


def test_reminder_during_a_skipped_hour_is_sent_once():
    u = make_user(timezone="America/New_York", onboarded_at=timezone.now())
    services.set_enabled(u, ["nutrition"])
    services.set_reminders(u, ["nutrition"])
    day = dt.date(2027, 3, 14)
    entry(u, date=day, time=dt.time(2, 30))
    with at(u, day, 8):
        call_command("send_reminders")
    with at(u, day, 9):
        call_command("send_reminders")
    assert len(mail.outbox) == 1


def test_reminder_page_offers_only_modules_that_are_on_and_unsubscribe_clears_them(planned_user, client_for, client):
    c = client_for(planned_user)
    services.set_enabled(planned_user, ["nutrition", "strength"])
    page = body(c.get(reverse("settings_reminders")))
    assert 'value="nutrition"' in page and 'value="supplements"' not in page and 'value="strength"' not in page
    c.post(reverse("settings_reminders"), {"send_time": "08:00", "modules": ["nutrition", "supplements"]})
    assert services.reminder_modules(planned_user) == ["nutrition"]
    assert "On · 08:00" in body(c.get(reverse("profile")))
    client.post(reverse("unsubscribe", args=[emails.unsubscribe_token(planned_user)]))
    assert services.reminder_modules(planned_user) == []


# ---- the member's own data ----------------------------------------------------------------------------------------------

def test_export_and_deletion_work_while_the_module_is_off(planned_user, client_for):
    c = client_for(planned_user)
    entry(planned_user, note="synthetic")
    entry(planned_user, module="photos", title="Front")
    export = reverse("data:export") + "?format=json&include="
    assert "Lentil soup" not in body(c.get(export + "profile"))  # only when asked for
    data = json.loads(c.get(export + "wellness").content)["wellness"]
    assert [(m["module"], m["enabled"]) for m in data["modules"]] == [(c, False) for c in CODES if c != "alcohol"]  # that one only by name
    assert {e["title"] for e in data["entries"]} == {"Lentil soup", "Front"}
    assert "Nutrition and meal planning" in body(c.get(reverse("data:home")))
    c.post(reverse("features_delete"), {"modules": ["nutrition"]})  # not confirmed
    assert DayEntry.objects.count() == 2
    c.post(reverse("features_delete"), {"modules": ["nutrition"], "confirm": "delete"})
    assert list(DayEntry.objects.values_list("module", flat=True)) == ["photos"]
    assert ScheduledSession.objects.filter(user=planned_user).exists()


def test_deleting_the_account_deletes_settings_and_entries(planned_user):
    from accounts.views import delete_user
    services.set_enabled(planned_user, CODES)
    entry(planned_user)
    delete_user(planned_user)
    assert not ModuleSetting.objects.exists() and not DayEntry.objects.exists()


def test_the_reminder_job_asks_no_more_for_more_members_once_they_were_told(catalog):
    """It runs every 15 minutes, so its cost must not grow with the members who have nothing coming."""
    from django.test.utils import CaptureQueriesContext

    def asked(n):
        u = make_user(f"m{n}@example.com", reminder_enabled=True, reminder_time=dt.time(5, 0), onboarded_at=timezone.now(),
                      strength_days="mon,tue,wed,thu,fri,sat,sun")
        day = dt.date(2026, 12, 28)  # a Monday, so the weekly email is looked at too
        with at(u, day, 12):
            planner.start_plan(u, day - dt.timedelta(days=1))
            call_command("send_reminders")
            assert set(EmailDelivery.objects.filter(user=u, sent_at__isnull=False).values_list("kind", flat=True)) == {"reminder", "weekly"}
            with CaptureQueriesContext(connection) as seen:
                call_command("send_reminders")
        return len(seen)

    first = asked(1)
    asked(2)
    assert asked(3) == first
