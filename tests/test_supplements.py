"""Supplements: schedules, recording, stock and history (#32). Synthetic data only."""
import datetime as dt
import json
import uuid
from decimal import Decimal
from unittest import mock

import pytest
from django.core import mail
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from conftest import make_user
from supplements import services, units
from supplements.models import Dose, Supplement
from wellness import services as wellness
from wellness.models import DayEntry

pytestmark = pytest.mark.django_db
DAY = dt.timedelta(days=1)


def at(user, day, hour, minute=0):
    moment = dt.datetime.combine(day, dt.time(hour, minute), tzinfo=user.profile.tz)
    return mock.patch("django.utils.timezone.now", return_value=moment.astimezone(dt.UTC))


def body(r):
    return r.content.decode()


@pytest.fixture
def member(planned_user):
    wellness.set_enabled(planned_user, ["supplements"])
    return planned_user


def fields(user, **kw):
    return {"key": str(uuid.uuid4()), "name": "Sample D", "form": "capsule", "quantity": "2", "strength": "25", "strength_unit": "mcg",
            "repeat": "daily", "start_date": user.profile.today().isoformat(), "time_1": "08:00", **kw}


def add(client, user, **kw):
    r = client.post(reverse("supplements:add"), fields(user, **kw))
    assert r.status_code == 302, body(r)
    return Supplement.objects.filter(user=user).latest("pk")


def change(client, s, **kw):
    """Post the edit form as the page shows it, with some fields changed."""
    form = client.get(reverse("supplements:edit", args=[s.pk])).context["form"]
    data = {k: form[k].value() for k in form.fields}
    data = {k: (f"{v:%H:%M}" if isinstance(v, dt.time) else v) for k, v in data.items() if v not in (None, "")}
    data.update(kw)
    return client.post(reverse("supplements:edit", args=[s.pk]), {k: v for k, v in data.items() if v is not None})


def days(s, **kw):
    return list(DayEntry.objects.filter(dose__supplement=s, **kw).values_list("date", flat=True))


# ---- schedules ---------------------------------------------------------------------------------------------------------

def test_a_daily_supplement_shows_on_today_and_plan_without_marking_anything(member, client_for):
    c, today = client_for(member), member.profile.today()
    s = add(c, member, labels=["breakfast"])
    page = body(c.get(reverse("today")))
    assert "Sample D" in page and "2 capsules · 25 mcg per capsule" in page and "With breakfast" in page and "Taken: Sample D" in page
    assert "2 entries" in body(c.get(reverse("plan")))
    assert len(days(s)) == 2 * (services.HORIZON_DAYS + 1) and min(days(s)) == today
    assert set(DayEntry.objects.values_list("status", flat=True)) == {"planned"}
    [clock, label] = DayEntry.objects.filter(date=today)
    assert clock.time == dt.time(8) and label.time is None  # words, never an invented time


@pytest.mark.parametrize("kw,offsets", [
    ({"repeat": "interval", "every": "3"}, [0, 3, 6, 9]),
    ({"repeat": "once"}, [0]),
    ({"repeat": "daily", "end": 2}, [0, 1, 2]),
])
def test_repeats(member, client_for, kw, offsets):
    today = member.profile.today()
    if "end" in kw:
        kw = {**kw, "end_date": (today + kw.pop("end") * DAY).isoformat()}
    s = add(client_for(member), member, **kw)
    assert days(s, date__lte=today + 10 * DAY) == [today + n * DAY for n in offsets]


def test_weekdays_and_a_start_in_the_past_plan_only_from_today(member, client_for):
    today = member.profile.today()
    s = add(client_for(member), member, repeat="weekdays", weekdays=["1", "5"], start_date=(today - 30 * DAY).isoformat())
    assert {d.weekday() for d in days(s)} == {1, 5} and min(days(s)) >= today


def test_the_schedule_keeps_going_and_repeated_visits_add_nothing(member, client_for):
    c, today = client_for(member), member.profile.today()
    s = add(c, member)
    for _ in range(2):
        c.get(reverse("today"))
        c.get(reverse("plan"))
    assert DayEntry.objects.count() == services.HORIZON_DAYS + 1
    with at(member, today + 50 * DAY, 9):  # away for a while: no gaps, nothing twice
        services.extend(member)
        services.extend(member)
    assert days(s) == [today + n * DAY for n in range(50 + services.HORIZON_DAYS + 1)]


def test_sending_the_add_form_twice_adds_one(member, client_for):
    c, data = client_for(member), fields(member)
    c.post(reverse("supplements:add"), data)
    c.post(reverse("supplements:add"), data)
    assert Supplement.objects.count() == 1 and DayEntry.objects.count() == services.HORIZON_DAYS + 1


@pytest.mark.parametrize("bad", [
    {"quantity": ""}, {"quantity": "0"}, {"quantity": "-1"}, {"quantity": "NaN"}, {"name": ""}, {"strength_unit": ""}, {"strength": ""},
    {"time_1": ""}, {"repeat": "weekdays"}, {"repeat": "interval"}, {"repeat": "interval", "every": "0"}, {"start_date": "1999-01-01"},
    {"end_date": "2001-01-01"}, {"form": "pill"}, {"stock": "-5"}])
def test_bad_input_is_explained_and_not_saved(member, client_for, bad):
    r = client_for(member).post(reverse("supplements:add"), fields(member, **bad))
    assert r.status_code == 200 and "p12-error" in body(r)
    assert not Supplement.objects.exists()


def test_the_add_form_suggests_no_amount(member, client_for):
    page = body(client_for(member).get(reverse("supplements:add")))
    assert 'name="quantity" min="0" step="any" inputmode="decimal" required value=""' in page
    assert "ask a pharmacist or doctor" in page


# ---- changing the schedule ------------------------------------------------------------------------------------------------

def test_editing_changes_the_future_and_never_the_log(member, client_for):
    c, today = client_for(member), member.profile.today()
    s = add(c, member)
    with at(member, today + 2 * DAY, 9):
        first, second, third = DayEntry.objects.filter(date__lte=today + 2 * DAY)
        wellness.record(member, first.pk, "done")
        assert change(c, s, name="Sample D3", quantity="1", strength="50", form="tablet", time_1="21:00").status_code == 302
    first.refresh_from_db()
    assert (first.title, first.status, first.dose.detail) == ("Sample D", "done", "2 capsules · 25 mcg per capsule")
    second.refresh_from_db()
    assert (second.title, second.time) == ("Sample D", dt.time(8))  # past and not logged: also history
    assert not DayEntry.objects.filter(pk=third.pk).exists()
    new = DayEntry.objects.filter(date__gte=today + 2 * DAY)
    assert {(e.title, e.time, e.dose.detail) for e in new} == {("Sample D3", dt.time(21), "1 tablet · 50 mcg per tablet")}
    assert len({e.date for e in new}) == len(new) == services.HORIZON_DAYS + 1


def test_editing_after_recording_today_starts_tomorrow(member, client_for):
    c, today = client_for(member), member.profile.today()
    s = add(c, member)
    wellness.record(member, DayEntry.objects.get(date=today).pk, "done")
    page = body(c.get(change(c, s, time_1="20:00")["Location"]))
    assert "starts tomorrow" in page
    assert [(e.time, e.status) for e in DayEntry.objects.filter(date=today)] == [(dt.time(8), "done")]
    assert DayEntry.objects.get(date=today + DAY).time == dt.time(20)


def test_changing_only_notes_or_stock_leaves_the_plan_alone(member, client_for):
    c = client_for(member)
    s = add(c, member)
    before = list(DayEntry.objects.values_list("pk", flat=True))
    change(c, s, notes="top shelf", stock="60")
    assert list(DayEntry.objects.values_list("pk", flat=True)) == before


def test_deleting_a_supplement_keeps_its_log(member, client_for):
    c, today = client_for(member), member.profile.today()
    s = add(c, member)
    e = DayEntry.objects.get(date=today)
    wellness.record(member, e.pk, "done")
    c.post(reverse("supplements:delete", args=[s.pk]))
    assert not Supplement.objects.exists()
    assert [x.pk for x in DayEntry.objects.all()] == [e.pk]
    page = body(c.get(reverse("supplements:history")))
    assert "Sample D" in page and "2 capsules · 25 mcg per capsule" in page


@pytest.fixture
def half_taken(member, client_for):
    """Three times a day since yesterday: yesterday one skipped, today one taken; the rest not recorded."""
    c, today = client_for(member), member.profile.today()
    with at(member, today - DAY, 7):
        s = add(c, member, labels=["dinner", "bedtime"], stock="60")
    skipped = DayEntry.objects.filter(date=today - DAY).first()
    taken = DayEntry.objects.filter(date=today).first()
    wellness.record(member, skipped.pk, "skipped")
    wellness.record(member, taken.pk, "done")
    wellness.set_reminders(member, ["supplements"])
    return s, skipped, taken


def test_deleting_a_half_taken_day_removes_the_rest_everywhere(member, client_for, half_taken):
    c, today = client_for(member), member.profile.today()
    s, skipped, taken = half_taken
    assert wellness.planned_for_reminder(member, today) == 2 and services.stock_left(s)["left"] == "58 capsules"
    c.post(reverse("supplements:delete", args=[s.pk]))
    assert set(DayEntry.objects.values_list("pk", "status")) == {(skipped.pk, "skipped"), (taken.pk, "done")}
    assert [r["pk"] for r in wellness.agenda(member, today)["rows"]] == [taken.pk]
    page = body(c.get(reverse("supplements:history")))
    assert page.count("<strong>Sample D</strong>") == 2 and "Not logged" not in page and "Planned" not in page
    home = body(c.get(reverse("supplements:home")))
    assert "left" not in home.split("Before you rely")[0] and "Sample D" not in home
    assert Dose.objects.get(entry=taken).taken == 2
    with at(member, today, 23, 0):
        assert wellness.planned_for_reminder(member, today) == 0
    with at(member, today + DAY, 9):
        call_command("send_reminders")
    assert not [m for m in mail.outbox if "entr" in m.body]


def test_turning_off_a_half_taken_day_removes_the_rest_and_on_restores_it(member, half_taken):
    s, _skipped, taken = half_taken
    today = member.profile.today()
    wellness.set_enabled(member, [])
    assert list(DayEntry.objects.filter(date__gte=today).values_list("pk", flat=True)) == [taken.pk]
    wellness.set_enabled(member, ["supplements"])
    assert sorted(DayEntry.objects.filter(date=today).values_list("status", flat=True)) == ["done", "planned", "planned"]
    assert services.stock_left(s)["left"] == "58 capsules"


def test_on_again_after_a_new_schedule_does_not_plan_a_started_day_twice(member, client_for, half_taken):
    s, _skipped, taken = half_taken
    today = member.profile.today()
    change(client_for(member), s, time_1="21:00", labels=[])
    wellness.set_enabled(member, [])
    wellness.set_enabled(member, ["supplements"])
    assert list(DayEntry.objects.filter(date=today).values_list("pk", flat=True)) == [taken.pk]
    assert DayEntry.objects.get(date=today + DAY).time == dt.time(21)


@pytest.mark.parametrize("status", ["planned", "done", "skipped"])
def test_an_entry_added_by_hand_can_be_recorded_and_deleted_today(member, client_for, status):
    c, today = client_for(member), member.profile.today()
    c.post(reverse("wellness:add"), {"module": "supplements", "title": "By hand", "date": today.isoformat()})
    e = DayEntry.objects.get()
    assert not hasattr(e, "dose")
    if status != "planned":
        c.post(reverse("wellness:record", args=[e.pk]), {"status": status})
    assert "By hand" in body(c.get(reverse("today"))) and c.get(reverse("wellness:edit", args=[e.pk])).status_code == 200
    assert c.post(reverse("wellness:delete", args=[e.pk])).status_code == 302
    assert not DayEntry.objects.exists()


# ---- recording ---------------------------------------------------------------------------------------------------------------

def test_one_tap_records_the_planned_amount_once_and_undo_clears_it(member, client_for):
    c, today = client_for(member), member.profile.today()
    add(c, member)
    e = DayEntry.objects.get(date=today)
    url = reverse("wellness:record", args=[e.pk])
    c.post(url, {"status": "done"})
    e.refresh_from_db()
    first = e.done_at
    c.post(url, {"status": "done"})
    e.refresh_from_db()
    assert e.done_at == first and Dose.objects.get(entry=e).taken == 2
    c.post(url, {"status": "planned"})
    assert Dose.objects.get(entry=e).taken is None


def test_log_page_records_actual_time_and_amount_then_corrects_it(member, client_for):
    c, yesterday = client_for(member), member.profile.today() - DAY
    with at(member, yesterday, 7):
        add(c, member)
    e = DayEntry.objects.get(date=yesterday)
    assert c.get(reverse("wellness:edit", args=[e.pk]))["Location"] == reverse("supplements:log", args=[e.pk])
    assert "Not logged" in body(c.get(reverse("wellness:day", args=[yesterday.isoformat()])))
    url = reverse("supplements:log", args=[e.pk])
    data = {"was": "planned", "status": "done", "done_date": yesterday.isoformat(), "done_time": "09:40", "taken": "1", "note": "late"}
    assert c.post(url, data).status_code == 302
    page = body(c.get(reverse("wellness:day", args=[yesterday.isoformat()])))
    assert "Taken 09:40" in page and "took 1 capsule" in page
    assert "changed in the meantime" in body(c.post(url, {**data, "done_time": "10:00"}, follow=True))  # the same form again
    assert "happened yet" in body(c.post(url, {**data, "was": "done", "done_date": (yesterday + 2 * DAY).isoformat()}))
    c.post(url, {**data, "was": "done", "taken": ""})  # amount not known
    e.refresh_from_db()
    assert e.done_at.astimezone(member.profile.tz).strftime("%H:%M") == "09:40" and Dose.objects.get(entry=e).taken is None
    c.post(url, {"was": "done", "status": "skipped"})
    e.refresh_from_db()
    assert (e.status, e.done_at) == ("skipped", None)


def test_a_later_day_cannot_be_logged_as_taken(member, client_for):
    c, today = client_for(member), member.profile.today()
    add(c, member)
    url = reverse("supplements:log", args=[DayEntry.objects.get(date=today + DAY).pk])
    now = timezone.now().astimezone(member.profile.tz)
    r = c.post(url, {"was": "planned", "status": "done", "done_date": today.isoformat(), "done_time": f"{now:%H:%M}"})
    assert "later day" in body(r)
    assert c.post(url, {"was": "planned", "status": "skipped"}).status_code == 302


def test_local_day_and_clock_changes(catalog):
    u = make_user(timezone="America/New_York", onboarded_at=timezone.now())
    start = dt.date(2027, 3, 12)
    with at(u, start, 22):  # already the 13th in UTC
        wellness.set_enabled(u, ["supplements"])
        s = services.create(u, uuid.uuid4(), {
            "name": "Sample D", "form": "drop", "strength": None, "strength_unit": "", "quantity": Decimal("3"), "instructions": "", "notes": "",
            "repeat": "interval", "weekdays": [], "every": 2, "start_date": start, "end_date": None, "slots": ["02:30"], "stock": None})
    assert days(s)[:3] == [start, start + 2 * DAY, start + 4 * DAY]  # the short day in between is still one day
    with at(u, dt.date(2027, 3, 14), 9):
        row = wellness.agenda(u, dt.date(2027, 3, 14))["rows"][0]
        assert row["time"] == "02:30" and row["status"] == "planned"


# ---- on and off, reminders -----------------------------------------------------------------------------------------------------

def test_off_hides_and_keeps_the_log_and_the_days_off_are_not_gaps(member, client_for):
    c, today = client_for(member), member.profile.today()
    s = add(c, member)
    wellness.record(member, DayEntry.objects.get(date=today).pk, "done")
    wellness.set_reminders(member, ["supplements"])
    wellness.set_enabled(member, [])
    assert "Sample D" not in body(c.get(reverse("today")))
    for name, args in (("home", []), ("add", []), ("history", []), ("edit", [s.pk]), ("log", [DayEntry.objects.get().pk])):
        assert c.get(reverse(f"supplements:{name}", args=args)).status_code == 403
    for name in ("refill", "delete"):
        assert c.post(reverse(f"supplements:{name}", args=[s.pk])).status_code == 403
    assert days(s) == [today]
    with at(member, today + 10 * DAY, 9):
        call_command("send_reminders")
        wellness.set_enabled(member, ["supplements"])
        assert wellness.reminder_modules(member) == []
        assert days(s, date__lt=today + 12 * DAY) == [today, today + 10 * DAY, today + 11 * DAY]
    assert not mail.outbox


def test_off_and_on_the_same_day_plans_nothing_twice(member, client_for):
    today = member.profile.today()
    add(client_for(member), member, time_2="20:00")
    wellness.record(member, DayEntry.objects.filter(date=today).first().pk, "done")
    before = list(DayEntry.objects.values_list("date", "time", "status"))
    wellness.set_enabled(member, [])
    wellness.set_enabled(member, ["supplements"])
    assert list(DayEntry.objects.values_list("date", "time", "status")) == before


def test_the_reminder_counts_days_nobody_opened_sends_once_and_marks_nothing(member, client_for):
    today = member.profile.today()
    add(client_for(member), member)
    wellness.set_reminders(member, ["supplements"])
    type(member.profile).objects.filter(pk=member.profile.pk).update(paused_at=timezone.now())
    later = today + 60 * DAY
    with at(member, later, 9):
        call_command("send_reminders")
        call_command("send_reminders")
    [m] = mail.outbox
    assert "1 entry planned" in m.body and "Sample" not in m.body + m.subject
    assert DayEntry.objects.get(date=later).status == "planned"


# ---- stock, units, refills --------------------------------------------------------------------------------------------------------

def test_stock_uses_recorded_amounts_only(member, client_for):
    c, today = client_for(member), member.profile.today()
    with at(member, today, 9):
        s = add(c, member, stock="60")
    assert services.stock_left(s)["left"] == "60 capsules"  # planned entries count for nothing
    for n in range(10):
        with at(member, today + n * DAY, 23, 58):
            wellness.record(member, DayEntry.objects.get(date=today + n * DAY).pk, "done" if n % 2 else "skipped")
    with at(member, today + 10 * DAY, 9):
        left = services.stock_left(s)
        assert left["left"] == "50 capsules" and left["days"] == 50  # ten used in ten days
        change(c, s, notes="untouched estimate")
        s.refresh_from_db()
        assert s.stock == 60
        change(c, s, stock="60")  # a refill, even when the number is the same as the first count
        s.refresh_from_db()
        assert services.stock_left(s)["left"] == "60 capsules"
        change(c, s, form="ml")  # capsules say nothing about ml
    s.refresh_from_db()
    assert s.stock is None


def test_an_unknown_amount_is_said_not_guessed(member, client_for):
    c, today = client_for(member), member.profile.today()
    s = add(c, member, stock="10")
    e = DayEntry.objects.get(date=today)
    wellness.record(member, e.pk, "done")
    Dose.objects.filter(entry=e).update(taken=None)
    assert services.stock_left(s)["left"] == "10 capsules"
    assert "1 without an amount is not counted" in body(c.get(reverse("supplements:home")))


@pytest.mark.parametrize("value,form,text", [("1", "gummy", "1 gummy"), ("2.500", "gummy", "2.5 gummies"), ("1000", "ml", "1000 ml"),
                                             ("0.125", "g", "0.125 g"), ("100", "drop", "100 drops")])
def test_unit_words(value, form, text):
    assert units.amount(Decimal(value), form) == text


def test_strength_is_shown_as_entered():
    assert units.strength(Decimal("1000"), "IU", "softgel") == "1000 IU per softgel"
    assert units.strength(Decimal("5"), "%", "ml") == "5% per ml"


def test_refill_list(member, client_for):
    c = client_for(member)
    s = add(c, member)
    assert services.refills(member) == []
    c.post(reverse("supplements:refill", args=[s.pk]), {"refill": "on"})
    assert services.refills(member) == [{"name": "Sample D", "detail": "25 mcg per capsule"}]
    assert "To refill" in body(c.get(reverse("supplements:home")))
    c.post(reverse("supplements:refill", args=[s.pk]), {"refill": "off"})
    assert services.refills(member) == []


# ---- the services refuse too, not only the pages ------------------------------------------------------------------------------------

def off_calls(user, s, e):
    now = timezone.now()
    return [lambda: wellness.record(user, e.pk, "done"), lambda: wellness.delete(user, e.pk), lambda: wellness.lock_entry(user, e.pk),
            lambda: wellness.add(user, "supplements", date=e.date, title="x"), lambda: services.create(user, uuid.uuid4(), {}),
            lambda: services.change(user, s.pk, {}), lambda: services.remove(user, s.pk), lambda: services.set_refill(user, s.pk, True),
            lambda: services.log(user, e.pk, "planned", "done", now, Decimal(1))]


def test_services_refuse_while_off_and_across_accounts(member, client_for):
    today = member.profile.today()
    s = add(client_for(member), member, time_2="20:00")
    e, later = DayEntry.objects.filter(date=today)
    wellness.record(member, e.pk, "done")
    Supplement.objects.update(planned_through=today)
    from wellness.models import ModuleSetting
    ModuleSetting.objects.update(enabled=False)
    n = DayEntry.objects.count()
    for call in off_calls(member, s, later):
        with pytest.raises(wellness.ModuleOff):
            call()
    services.extend(member)
    assert DayEntry.objects.count() == n
    ModuleSetting.objects.update(enabled=True)
    other = make_user("b@example.com", onboarded_at=timezone.now())
    wellness.set_enabled(other, ["supplements"])
    for i, call in enumerate(off_calls(other, s, later)):
        if i not in (3, 4):  # adding their own is theirs to do
            with pytest.raises((DayEntry.DoesNotExist, Supplement.DoesNotExist)):
                call()
    later.refresh_from_db()
    assert later.status == "planned"


def test_services_refuse_a_status_that_cannot_be(member, client_for):
    today = member.profile.today()
    add(client_for(member), member)
    e, tomorrow = DayEntry.objects.filter(date__lte=today + DAY)
    now = timezone.now()
    with pytest.raises(ValueError):
        wellness.record(member, e.pk, "eaten")
    for args in (("eaten", None), ("done", None), ("skipped", now), ("done", now + DAY), ("done", now, Decimal(0))):
        with pytest.raises(ValueError):
            services.log(member, e.pk, "planned", *args)
    with pytest.raises(ValueError):
        services.log(member, tomorrow.pk, "planned", "done", now)
    e.refresh_from_db()
    assert e.status == "planned"


@pytest.mark.parametrize("again", ["edit", "off and on"])
def test_a_deleted_entry_of_today_does_not_come_back(member, client_for, again):
    c, today = client_for(member), member.profile.today()
    s = add(c, member)
    e = DayEntry.objects.get(date=today)
    wellness.record(member, e.pk, "done")
    assert c.post(reverse("wellness:delete", args=[e.pk])).status_code == 302
    if again == "edit":
        change(c, s, time_1="20:00")
    else:
        wellness.set_enabled(member, [])
        wellness.set_enabled(member, ["supplements"])
    assert min(days(s)) == today + DAY


def together(first, second):
    """Run `first` and hold its transaction open while `second` runs in another connection. Returns what second raised."""
    import threading

    from django.db import connection, transaction
    raised, started = [], threading.Event()

    def run():
        started.set()
        try:
            second()
        except Exception as err:  # noqa: BLE001
            raised.append(type(err).__name__)
        finally:
            connection.close()
    t = threading.Thread(target=run)
    with transaction.atomic():
        first()
        t.start()
        started.wait()
        t.join(0.5)
        assert t.is_alive(), "the second write did not wait"
    t.join(10)
    assert not t.is_alive()
    return raised


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("first,raised", [
    (lambda u, s, e: wellness.set_enabled(u, []), ["ModuleOff"]),
    (lambda u, s, e: wellness.delete_entries(u, "supplements"), ["DoesNotExist"]),
    (lambda u, s, e: wellness.delete(u, e.pk), ["DoesNotExist"]),
    (lambda u, s, e: services.change(u, s.pk, {**CHANGE, "slots": ["20:00"]}), ["DoesNotExist"]),
], ids=["off", "delete all", "delete one", "new schedule"])
@pytest.mark.parametrize("write", [lambda u, e: wellness.record(u, e.pk, "done"),
                                   lambda u, e: services.log(u, e.pk, "planned", "done", timezone.now(), Decimal(1))], ids=["tap", "log"])
def test_recording_at_the_same_moment_is_refused_cleanly(first, raised, write):
    u, s, e = concurrent_member()
    assert together(lambda: first(u, s, e), lambda: write(u, e)) == raised
    assert not DayEntry.objects.filter(status="done").exists()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("second", [
    lambda u, s, e: wellness.set_enabled(u, []),
    lambda u, s, e: services.change(u, s.pk, {**CHANGE, "slots": ["20:00"]}),
    lambda u, s, e: services.remove(u, s.pk)], ids=["off", "new schedule", "delete supplement"])
def test_what_was_recorded_first_survives(second):
    u, s, e = concurrent_member()
    assert together(lambda: wellness.record(u, e.pk, "done"), lambda: second(u, s, e)) == []
    [kept] = DayEntry.objects.filter(date=e.date)  # one entry today: not lost, not planned a second time
    assert (kept.pk, kept.status, kept.dose.taken) == (e.pk, "done", 1)


@pytest.mark.django_db(transaction=True)
def test_two_pages_extending_together_plan_each_day_once():
    u, s, _e = concurrent_member()
    DayEntry.objects.all().delete()
    Supplement.objects.update(planned_through=u.profile.today() - DAY)
    assert together(lambda: services.extend(u), lambda: services.extend(u)) == []
    assert len(days(s)) == len(set(days(s))) == services.HORIZON_DAYS + 1


CHANGE = {"name": "Sample D", "form": "capsule", "strength": None, "strength_unit": "", "quantity": Decimal(1), "instructions": "", "notes": "",
          "repeat": "daily", "weekdays": [], "every": None, "end_date": None, "slots": ["08:00"], "stock": None}


def concurrent_member():
    u = make_user(onboarded_at=timezone.now())
    CHANGE["start_date"] = u.profile.today()
    wellness.set_enabled(u, ["supplements"])
    s = services.create(u, uuid.uuid4(), CHANGE)
    return u, s, DayEntry.objects.get(date=u.profile.today())


# ---- access, export, deletion --------------------------------------------------------------------------------------------------------

def test_another_member_sees_and_changes_nothing(member, client_for):
    s = add(client_for(member), member)
    e = DayEntry.objects.first()
    other = make_user("b@example.com", onboarded_at=timezone.now())
    wellness.set_enabled(other, ["supplements"])
    c = client_for(other)
    for name in ("edit", "refill", "delete"):
        assert c.post(reverse(f"supplements:{name}", args=[s.pk]), fields(other)).status_code == 404
    assert c.get(reverse("supplements:edit", args=[s.pk])).status_code == 404
    assert c.get(reverse("supplements:log", args=[e.pk])).status_code == 404
    assert c.post(reverse("supplements:log", args=[e.pk]), {"was": "planned", "status": "skipped"}).status_code == 404
    for name in ("home", "history"):
        assert "Sample D" not in body(c.get(reverse(f"supplements:{name}")))
    e.refresh_from_db()
    s.refresh_from_db()
    assert e.status == "planned" and not s.refill


def test_export_and_deletion_work_while_off(member, client_for):
    c, today = client_for(member), member.profile.today()
    add(c, member, stock="60", instructions="With food")
    wellness.record(member, DayEntry.objects.get(date=today).pk, "done")
    DayEntry.objects.create(user=member, module="nutrition", date=today, title="Soup")
    wellness.set_enabled(member, [])
    data = json.loads(c.get(reverse("data:export") + "?format=json&include=wellness").content)["wellness"]
    [s] = data["supplements"]
    assert (s["name"], s["quantity"], s["strength"], s["times"], s["stock"], s["instructions"]) == ("Sample D", "2", "25", ["08:00"], "60", "With food")
    [e] = [e for e in data["entries"] if e["module"] == "supplements"]
    assert e["supplement"]["taken_quantity"] == "2" and e["supplement"]["strength_unit"] == "mcg"
    c.post(reverse("features_delete"), {"modules": ["supplements"], "confirm": "delete"})
    assert not Supplement.objects.exists() and not Dose.objects.exists()
    assert list(DayEntry.objects.values_list("title", flat=True)) == ["Soup"]


def test_deleting_the_account_deletes_supplements(member, client_for):
    from accounts.views import delete_user
    add(client_for(member), member)
    delete_user(member)
    assert not Supplement.objects.exists() and not Dose.objects.exists() and not DayEntry.objects.exists()
