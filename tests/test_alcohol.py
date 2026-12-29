"""The optional alcohol journal (#79): days, episodes, totals, the nutrition link and the member's own data. Synthetic data only."""
import datetime as dt
import json
import uuid
from decimal import Decimal as D

import pytest
from django.core import mail
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from alcohol import estimates, services
from alcohol.forms import DrinkForm, EpisodeForm
from alcohol.models import AlcoholFreeDay, Episode, Favorite
from conftest import make_user
from nutrition import services as nutrition
from tests.test_wellness import _while_locked, at
from wellness import services as wellness
from wellness.models import DayEntry

pytestmark = pytest.mark.django_db
DAY = dt.date(2027, 1, 13)  # a Wednesday
NEW_YORK = "America/New_York"


@pytest.fixture
def member(user):
    user.profile.timezone = NEW_YORK
    user.profile.onboarded_at = timezone.now()
    user.profile.save()
    wellness.set_enabled(user, ["alcohol"])
    with at(user, DAY, 23, 30):
        yield user


def form(user, episode=None, meals=None, **data):
    base = {"kind": "wine", "unit": "ml", "date": DAY.isoformat(), "start_time": "17:00", "form_key": str(uuid.uuid4())}
    return EpisodeForm(user, {**base, **{k: v for k, v in data.items() if v is not None}}, episode=episode, meals=meals)


def drink(user, replace_free=False, **data):
    f = form(user, **data)
    assert f.is_valid(), f.errors
    return services.add(user, f.values(), f.cleaned_data["form_key"], replace_free)


def change(user, e, **data):
    local = {"start_time": f"{e.started_at.astimezone(services.tz(e)):%H:%M}", "date": e.date.isoformat(), "kind": e.kind, "unit": e.unit}
    f = form(user, episode=e, **{**local, "revision": e.revision, **data})
    assert f.is_valid(), f.errors
    return services.update(user, e.pk, f.cleaned_data["revision"], f.values(), f.replaces)


def state(user, date=DAY):
    return services.day(user, date)["state"]


# ---- off by default ---------------------------------------------------------------------------------------------------------

def test_the_server_switch_and_the_members_choice_are_both_needed(user, settings, client_for):
    assert "alcohol" not in wellness.enabled(user)
    settings.P12_ALCOHOL = False
    wellness.set_enabled(user, ["alcohol"])
    assert wellness.enabled(user) == [] and "Alcohol" not in client_for(user).get(reverse("settings_features")).content.decode()
    settings.P12_ALCOHOL = True
    wellness.set_enabled(user, ["alcohol"])
    assert wellness.enabled(user) == ["alcohol"]
    settings.P12_ALCOHOL = False  # taken away later: nothing can be written, and what is there can still be deleted
    assert wellness.enabled(user) == []
    with pytest.raises(wellness.ModuleOff):
        services.declare_free(user, user.profile.today())


def test_every_write_is_refused_while_it_is_off_and_nothing_is_lost(member):
    e = drink(member)
    f = form(member)
    assert f.is_valid()
    values = f.values()
    fav = services.save_favorite(member, values)
    wellness.set_enabled(member, [])
    for write in (lambda: services.add(member, values, uuid.uuid4()), lambda: services.update(member, e.pk, 1, values), lambda: services.delete(member, e.pk, 1),
                  lambda: services.declare_free(member, DAY), lambda: services.undo_free(member, DAY), lambda: services.save_favorite(member, values),
                  lambda: services.delete_favorite(member, fav.pk), lambda: services.restore(member, {"episodes": [], "free": [], "favorites": []})):
        with pytest.raises(wellness.ModuleOff):
            write()
    assert (Episode.objects.count(), Favorite.objects.count(), AlcoholFreeDay.objects.count()) == (1, 1, 0)
    wellness.set_enabled(member, ["alcohol"])
    assert state(member) == "recorded" and wellness.reminder_modules(member) == []


def test_other_features_are_unaffected(member):
    assert wellness.day_modules(member) == [] and wellness.calendar_notes(member, DAY, DAY) is None
    drink(member)
    agenda = wellness.agenda(member, DAY)  # only the way to the journal, nothing it holds
    assert (agenda["rows"], agenda["can_add"], [x["tile"] for x in agenda["links"]]) == ([], False, ["Alcohol"])
    assert not DayEntry.objects.exists()


# ---- a day --------------------------------------------------------------------------------------------------------------------

def test_two_episodes_on_one_day_stay_apart_and_both_count(member):
    whiskey = drink(member, kind="spirits", start_time="22:00", amount="50", abv="40")
    wine = drink(member, start_time="17:00", amount="150", abv="12", notes="Dinner with friends", tags=["social", "dinner"])
    day = services.day(member, DAY)
    assert (day["state"], day["episodes"], day["over"]) == ("recorded", [wine, whiskey], False)
    assert day["totals"].grams == D("150") * D("0.12") * D("0.789") + D("50") * D("0.4") * D("0.789")
    change(member, wine, amount="300", abv="12", start_time="17:30")
    assert [e.amount for e in services.day(member, DAY)["episodes"]] == [300, 50]


def test_nothing_recorded_is_not_alcohol_free(member):
    assert state(member) == "not_recorded"
    e = drink(member)
    services.delete(member, e.pk, 1)
    assert state(member) == "not_recorded" and not AlcoholFreeDay.objects.exists()
    services.declare_free(member, DAY)
    services.declare_free(member, DAY)
    assert state(member) == "alcohol_free" and AlcoholFreeDay.objects.count() == 1
    assert services.undo_free(member, DAY) and not services.undo_free(member, DAY)
    assert state(member) == "not_recorded"


def test_a_day_is_never_both(member):
    services.declare_free(member, DAY)
    with pytest.raises(services.NeedsConfirmation):
        drink(member)
    assert state(member) == "alcohol_free"
    e = drink(member, replace_free=True)
    assert state(member) == "recorded" and not AlcoholFreeDay.objects.exists()
    yesterday = DAY - dt.timedelta(days=1)
    services.declare_free(member, yesterday)
    with pytest.raises(services.NeedsConfirmation):  # moving one onto it asks too
        change(member, e, date=yesterday.isoformat())
    e = change(member, e, date=yesterday.isoformat(), replace_free=yesterday.isoformat())
    assert (state(member, yesterday), state(member)) == ("recorded", "not_recorded")


def test_marking_a_day_free_deletes_only_what_the_page_showed(member):
    e = drink(member)
    with pytest.raises(services.NeedsConfirmation):
        services.declare_free(member, DAY)
    seen = services.day(member, DAY)["mark"]
    drink(member, start_time="22:00")  # added in another tab
    with pytest.raises(services.Stale):
        services.declare_free(member, DAY, seen)
    seen = services.day(member, DAY)["mark"]
    change(member, e, notes="Changed in another tab")
    with pytest.raises(services.Stale):
        services.declare_free(member, DAY, seen)
    assert Episode.objects.count() == 2
    services.declare_free(member, DAY, services.day(member, DAY)["mark"])
    assert state(member) == "alcohol_free" and not Episode.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_an_episode_and_an_alcohol_free_mark_at_the_same_moment():
    u = make_user(onboarded_at=timezone.now())
    wellness.set_enabled(u, ["alcohol"])
    yesterday = u.profile.today() - dt.timedelta(days=1)

    def add():
        return drink(u, date=yesterday.isoformat())
    assert isinstance(_while_locked(add, lambda: services.declare_free(u, yesterday)), services.NeedsConfirmation)
    assert services.day(u, yesterday)["state"] == "recorded" and not AlcoholFreeDay.objects.exists()
    Episode.objects.all().delete()
    assert isinstance(_while_locked(lambda: services.declare_free(u, yesterday), add), services.NeedsConfirmation)
    assert not Episode.objects.exists()
    services.undo_free(u, yesterday)
    # the same form twice at once, and turning the feature off during a write
    key = str(uuid.uuid4())
    _while_locked(lambda: drink(u, date=yesterday.isoformat(), form_key=key), lambda: drink(u, date=yesterday.isoformat(), form_key=key))
    assert Episode.objects.count() == 1
    assert isinstance(_while_locked(lambda: wellness.set_enabled(u, []), add), wellness.ModuleOff)
    assert Episode.objects.count() == 1


# ---- episodes --------------------------------------------------------------------------------------------------------------------

def test_a_form_sent_twice_is_saved_once_and_never_loses_a_change(member):
    key = str(uuid.uuid4())
    assert drink(member, form_key=key, amount="150") == drink(member, form_key=key, amount="150")
    with pytest.raises(services.Stale):
        drink(member, form_key=key, amount="200")
    assert [e.amount for e in Episode.objects.all()] == [150]
    drink(member, amount="150")  # a second, equal drink is another form
    assert Episode.objects.count() == 2


def test_an_old_form_changes_and_deletes_nothing(member):
    e = drink(member, amount="150")
    change(member, e, amount="200")
    with pytest.raises(services.Stale):
        change(member, e, amount="100")
    with pytest.raises(services.Stale):
        services.delete(member, e.pk, 1)
    assert Episode.objects.get().amount == 200
    f = form(member, episode=e)
    assert not f.is_valid() and "revision" in f.errors  # there is no default for it
    services.delete(member, e.pk, 2)
    with pytest.raises(Episode.DoesNotExist):
        services.delete(member, e.pk, 2)


def test_what_is_not_known_stays_empty(member):
    e = drink(member, kind="other")
    assert (e.amount, e.abv, e.finished_at, e.name, e.energy_kcal, e.tags) == (None, None, None, "", None, [])
    totals = services.day(member, DAY)["totals"].shown(energy=True)
    assert (totals["episodes"], totals["volume_ml"], totals["alcohol_g"], totals["standard_drinks"], totals["kcal"]) == (1, None, None, None, None)
    assert (totals["amount_unknown"], totals["alcohol_unknown"], totals["energy_unknown"]) == (1, 1, 1)


def test_past_days_and_midnight(member):
    past = DAY - dt.timedelta(days=40)
    e = drink(member, date=past.isoformat(), start_time="22:30", finish_time="01:15", amount="100", abv="10")
    assert (e.date, e.finished_at - e.started_at) == (past, dt.timedelta(hours=2, minutes=45))
    assert state(member, past) == "recorded" and state(member, past + dt.timedelta(days=1)) == "not_recorded"
    assert services.summary(member, past, past + dt.timedelta(days=1))["totals"].episodes == 1
    page = EpisodeForm(member, episode=e)
    assert page["finish_date"].value() is None  # the time alone says it
    same = drink(member, date=past.isoformat(), start_time="22:30", finish_date=(past + dt.timedelta(days=1)).isoformat(), finish_time="01:15")
    assert same.finished_at == e.finished_at


@pytest.mark.parametrize("data, field", [
    ({"date": "2027-01-14"}, "date"), ({"date": "1999-12-31"}, "date"), ({"start_time": "23:45"}, "start_time"), ({"finish_time": "23:45"}, "finish_time"),
    ({"finish_date": "2027-01-13"}, "finish_time"), ({"date": "2027-01-10", "finish_date": "2027-01-12", "finish_time": "10:00"}, "finish_time"),
    ({"finish_date": "2027-01-13", "finish_time": "16:00"}, "finish_time"), ({"start_time": ""}, "start_time"), ({"kind": "vodka"}, "kind"),
    ({"amount": "0"}, "amount"), ({"amount": "-1"}, "amount"), ({"amount": "400", "unit": "fl_oz"}, "amount"), ({"amount": "NaN"}, "amount"),
    ({"abv": "101"}, "abv"), ({"abv": "12.345"}, "abv"), ({"tags": ["wild"]}, "tags"), ({"notes": "x" * 501}, "notes"), ({"name": "x" * 81}, "name"),
    ({"energy_kcal": "1.5"}, "energy_kcal"), ({"unit": "pint"}, "unit"), ({"form_key": "7"}, "form_key"), ({"finish_time": "25:00"}, "finish_time")])
def test_impossible_values_are_refused(member, data, field):
    f = form(member, **data)
    assert not f.is_valid() and field in f.errors


def test_the_service_refuses_what_the_form_would(member):
    f = form(member)
    assert f.is_valid()
    good = f.values()
    for bad in ({"date": DAY - dt.timedelta(days=1)}, {"started_at": good["started_at"] + dt.timedelta(hours=7)},
                {"finished_at": good["started_at"]}, {"finished_at": good["started_at"] - dt.timedelta(hours=1)}):
        with pytest.raises(wellness.Refused):
            services.add(member, {**good, **bad}, uuid.uuid4())
    for date in (DAY + dt.timedelta(days=1), dt.date(1999, 1, 1)):
        with pytest.raises(wellness.Refused):
            services.declare_free(member, date)
    with pytest.raises(IntegrityError), transaction.atomic():
        Episode.objects.create(user=member, **{**good, "abv": D(101)})


def test_a_day_and_the_favorites_have_a_limit(member, monkeypatch):
    monkeypatch.setattr(services, "MAX_PER_DAY", 2)
    monkeypatch.setattr(services, "MAX_FAVORITES", 1)
    first = drink(member)
    drink(member)
    with pytest.raises(wellness.Refused):
        drink(member)
    change(member, first, notes="Still fits")
    f = DrinkForm({"kind": "wine", "unit": "ml", "amount": "150", "abv": "12.5", "name": "House red"})
    assert f.is_valid()
    fav = services.save_favorite(member, f.drink())
    assert services.save_favorite(member, f.drink()) == fav
    with pytest.raises(wellness.Refused):
        services.save_favorite(member, {**f.drink(), "name": "Another"})
    assert Episode.objects.count() == 2  # a favorite records nothing
    services.delete_favorite(member, fav.pk)
    assert not Favorite.objects.exists()


def test_another_members_rows_are_out_of_reach(member):
    e, other = drink(member, notes="Mine"), make_user("b@example.com")
    wellness.set_enabled(other, ["alcohol", "nutrition"])
    f = form(other)
    assert f.is_valid()
    fav = services.save_favorite(member, f.values())
    for reach in (lambda: services.update(other, e.pk, 1, f.values()), lambda: services.delete(other, e.pk, 1), lambda: services.delete_favorite(other, fav.pk)):
        with pytest.raises((Episode.DoesNotExist, Favorite.DoesNotExist)):
            reach()
    assert state(other) == "not_recorded" and services.history(other, DAY, DAY) == [] and services.count(other) == 0
    assert "Mine" not in json.dumps(wellness.export_rows(other))
    services.declare_free(other, DAY, services.day(member, DAY)["mark"])
    wellness.delete_entries(other, "alcohol")
    assert Episode.objects.get() == e
    drink(other, form_key=str(e.form_key))  # the same key from someone else is their own
    assert Episode.objects.count() == 2


# ---- clocks -----------------------------------------------------------------------------------------------------------------------

def test_clock_changes(member):
    with at(member, dt.date(2027, 3, 20), 12):
        f = form(member, date="2027-03-14", start_time="02:30")  # skipped that night
        assert not f.is_valid() and "start_time" in f.errors
        e = drink(member, date="2027-03-13", start_time="23:30", finish_time="03:30")
        assert e.finished_at - e.started_at == dt.timedelta(hours=3)
        long = drink(member, date="2027-03-13", start_time="20:00", finish_date="2027-03-14", finish_time="20:30")
        assert long.finished_at - long.started_at == dt.timedelta(hours=23, minutes=30)
    with at(member, dt.date(2027, 11, 20), 12):
        e = drink(member, date="2027-11-07", start_time="01:30", finish_time="01:15")  # the hour that came twice
        assert e.finished_at - e.started_at == dt.timedelta(minutes=45) and e.date == dt.date(2027, 11, 7)
        page = EpisodeForm(member, episode=e)
        e = change(member, e, finish_date="2027-11-07", finish_time=page["finish_time"].value(), notes="Untouched times stay exact")
        assert e.finished_at - e.started_at == dt.timedelta(minutes=45)
        days = services.summary(member, dt.date(2027, 11, 1), dt.date(2027, 11, 14), "week")
        assert [p["start"].day for p in days["periods"]] == [1, 8] and sum(days["days"].values()) == 14


def test_moving_to_another_timezone_moves_no_day(member):
    e = drink(member, date=(DAY - dt.timedelta(days=1)).isoformat(), start_time="22:00")
    member.profile.timezone = "Asia/Tokyo"
    member.profile.save()
    assert state(member, e.date) == "recorded" and EpisodeForm(member, episode=e)["start_time"].value() == dt.time(22)
    changed = change(member, e, notes="Edited in Tokyo")
    assert (changed.date, changed.started_at, changed.timezone) == (e.date, e.started_at, NEW_YORK)


# ---- totals -----------------------------------------------------------------------------------------------------------------------

def test_estimates_in_mixed_units():
    def of(**kw):
        return Episode(**{"kind": "wine", "unit": "ml", **{k: D(v) if k != "unit" else v for k, v in kw.items()}})
    assert estimates.tenths(estimates.grams(of(amount="12", unit="fl_oz", abv="5"))) == D("14.0")  # a US standard drink, as NIAAA defines it
    assert estimates.tenths(estimates.grams(of(amount="5", unit="fl_oz", abv="12"))) == D("14.0")
    assert estimates.grams(of(abv="0")) == 0 and estimates.grams(of(amount="100")) is None and estimates.grams(of(abv="12")) is None
    t = estimates.Totals()
    for _ in range(3):
        t.add(of(amount="1", abv="5"))  # 0.03945 g each: added up first, rounded last
    t.add(of())
    assert (t.shown()["alcohol_g"], t.shown()["alcohol_unknown"], t.shown()["volume_ml"], t.shown()["amount_unknown"]) == (D("0.1"), 1, 3, 1)
    assert estimates.Totals().shown(True)["kcal"] == 0


def test_summary_counts_days_and_keeps_today_apart(member):
    week = DAY - dt.timedelta(days=6)
    services.declare_free(member, week)
    drink(member, date=(week + dt.timedelta(days=1)).isoformat(), amount="150", abv="12")
    beer = drink(member, date=(week + dt.timedelta(days=1)).isoformat(), kind="beer", amount="500", abv="5")
    s = services.summary(member, week, DAY)
    assert s["days"] == {"recorded": 1, "alcohol_free": 1, "not_recorded": 4} and s["today"] == "not_recorded"  # six days are over
    services.declare_free(member, DAY)
    s = services.summary(member, week, DAY + dt.timedelta(days=30))
    assert s["days"]["alcohol_free"] == 1 and s["today"] == "alcohol_free" and s["end"] == DAY  # so far
    only = services.summary(member, week, DAY, "week", kind="beer")
    assert only["totals"].episodes == 1 and only["days"] == s["days"]
    assert sum((p["totals"].grams for p in only["periods"]), D(0)) == only["totals"].grams == D("19.725")
    assert [p["start"] for p in services.summary(member, dt.date(2026, 12, 30), DAY, "month")["periods"]] == [dt.date(2026, 12, 1), dt.date(2027, 1, 1)]
    services.delete(member, beer.pk, 1)
    assert services.summary(member, week, DAY)["totals"].grams == D("14.202")
    drink(member, replace_free=True)
    assert services.summary(member, week, DAY)["days"]["recorded"] == 2  # a drink today counts at once
    assert [d for d, _rows in services.history(member, week, DAY)] == [DAY, week + dt.timedelta(days=1)]
    assert services.summary(member, DAY + dt.timedelta(days=1), DAY + dt.timedelta(days=5))["periods"] == []


# ---- nutrition ---------------------------------------------------------------------------------------------------------------------

def test_a_drink_counted_in_a_meal_is_not_counted_again(member):
    wellness.set_enabled(member, ["alcohol", "nutrition"])
    meal = nutrition.add_meal(member, {"title": "Pasta and wine", "date": DAY, "time": dt.time(18), "note": ""})
    f = form(member, meals=services.linkable(member, DAY), meal=str(meal.pk), amount="150", abv="12")
    assert not f.is_valid()  # planned isn't eaten
    wellness.record(member, meal.pk, "done")
    before = nutrition.export(member), nutrition.meal_of(meal).energy_kcal
    linked = drink(member, meals=services.linkable(member, DAY), meal=str(meal.pk), amount="150", abv="12")
    drink(member, start_time="22:00", kind="spirits", amount="50", abv="40")
    drink(member, start_time="21:00", kind="mixed", energy_kcal="180")
    drink(member, start_time="20:00")
    t = services.day(member, DAY)["totals"].shown(energy=True)
    assert (t["in_meals"], t["kcal_entered"], t["kcal_alcohol_only"], t["kcal"], t["energy_unknown"]) == (1, 180, 110, 290, 1)
    assert (nutrition.export(member), nutrition.meal_of(meal).energy_kcal) == before and DayEntry.objects.count() == 1  # nothing is written there
    assert change(member, linked, amount="150", abv="12").meal_id == meal.pk  # a form without the field leaves the link
    wellness.record(member, meal.pk, "planned")  # no longer eaten: then its energy isn't counted there
    assert services.day(member, DAY)["totals"].in_meals == 0
    wellness.record(member, meal.pk, "done")
    wellness.delete(member, meal.pk)
    linked.refresh_from_db()
    assert linked.meal is None and services.day(member, DAY)["totals"].shown(True)["kcal"] == 390  # 180 + 209.87, rounded after adding


def test_only_an_own_meal_near_that_day_can_be_linked_and_only_with_nutrition_on(member):
    other = make_user("b@example.com")
    wellness.set_enabled(member, ["alcohol", "nutrition"])
    wellness.set_enabled(other, ["nutrition"])
    theirs = wellness.add(other, "nutrition", title="Theirs", date=DAY, status="done", done_at=timezone.now())
    far = wellness.add(member, "nutrition", title="Last week", date=DAY - dt.timedelta(days=7), status="done", done_at=timezone.now())
    near = wellness.add(member, "nutrition", title="Dinner", date=DAY, status="done", done_at=timezone.now())
    f = form(member)
    assert f.is_valid()
    for meal in (theirs, far):
        with pytest.raises(wellness.Refused):
            services.add(member, {**f.values(), "meal": meal}, uuid.uuid4())
    wellness.set_enabled(member, ["alcohol"])
    with pytest.raises(wellness.ModuleOff):
        services.add(member, {**f.values(), "meal": near}, uuid.uuid4())
    assert not services.with_energy(member) and not Episode.objects.exists()
    drink(member)  # and it works without nutrition


# ---- reminder and the member's own data ------------------------------------------------------------------------------------------

def test_the_reminder_is_a_separate_choice_and_never_says_what_it_is(member):
    member.profile.reminder_enabled = False
    member.profile.save()
    with at(member, DAY, 9):
        call_command("send_reminders")
        assert not mail.outbox
        wellness.set_reminders(member, ["alcohol"])
        services.declare_free(member, DAY)
        call_command("send_reminders")
        assert not mail.outbox  # already recorded
        services.undo_free(member, DAY)
        call_command("send_reminders")
        call_command("send_reminders")
    [m] = mail.outbox
    text = (m.subject + m.body + m.alternatives[0][0]).lower()
    assert "you have 1 entry planned for today." in text and not any(w in text for w in ("alcohol", "drink", "wine"))
    wellness.set_enabled(member, [])
    wellness.set_enabled(member, ["alcohol"])
    assert wellness.reminder_modules(member) == []


def test_the_reminder_choice_is_on_the_reminders_page(member, client_for):
    page = client_for(member).get(reverse("settings_reminders")).content.decode()
    assert "Alcohol tracking" in page and "The email never says what it is" in page


def test_export_only_when_chosen_and_deletion_work_while_it_is_off(member, client_for):
    e = drink(member, start_time="22:30", finish_time="23:10", amount="150.50", abv="12.5", name="House red", notes="Synthetic note", tags=["dinner"])
    services.save_favorite(member, {f: getattr(e, f) for f in services.DRINK})
    services.declare_free(member, DAY - dt.timedelta(days=1))
    wellness.set_enabled(member, [])
    c = client_for(member)
    export = reverse("data:export") + "?format=json&include="
    for other in ("wellness", "nutrition&include=health&include=notes&include=coach&include=profile"):
        assert "Synthetic note" not in c.get(export + other).content.decode() and "alcohol_free_days" not in c.get(export + other).content.decode()
    data = json.loads(c.get(export + "alcohol").content)["wellness"]
    assert data["modules"] == [{"module": "alcohol", "enabled": False, "reminders": False}] and data["entries"] == []
    [row] = data["alcohol"]["episodes"]
    assert row == {"type": "wine", "name": "House red", "amount": "150.5", "unit": "ml", "abv_percent": "12.5", "energy_kcal": None, "date": "2027-01-13",
                   "timezone": NEW_YORK, "started_at": "2027-01-13T22:30:00-05:00", "finished_at": "2027-01-13T23:10:00-05:00",
                   "notes": "Synthetic note", "context": ["dinner"], "counted_in_meal": False}
    assert data["alcohol"]["alcohol_free_days"] == ["2027-01-12"] and data["alcohol"]["favorites"][0]["name"] == "House red"
    assert "Synthetic" not in c.get(reverse("data:export") + "?format=csv").content.decode()
    assert ("alcohol", "Alcohol tracking", 3) in wellness.stored(member)
    c.post(reverse("features_delete"), {"modules": ["alcohol"], "confirm": "delete"})
    assert services.count(member) == 0


def test_deleting_the_account_deletes_it_all(member):
    e = drink(member)
    services.save_favorite(member, {f: getattr(e, f) for f in services.DRINK})
    services.declare_free(member, DAY - dt.timedelta(days=1))
    member.delete()
    assert not (Episode.objects.exists() or Favorite.objects.exists() or AlcoholFreeDay.objects.exists())
