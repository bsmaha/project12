"""The pages of the alcohol journal (#78, #79): what they show, and that a form counts only for what its page showed. Synthetic data only."""
import datetime as dt
import re
from html import unescape

import pytest
from django.urls import reverse

from alcohol import services
from alcohol.models import AlcoholFreeDay, Episode, Favorite, Preferences
from conftest import make_user
from nutrition import services as nutrition
from tests.test_alcohol import DAY, drink, member  # noqa: F401
from tests.test_alcohol_sharing import share
from tests.test_wellness import at
from wellness import services as wellness
from wellness.models import ModuleSetting

pytestmark = pytest.mark.django_db
YESTERDAY = DAY - dt.timedelta(days=1)
D = DAY.isoformat()


@pytest.fixture
def web(member, client):  # noqa: F811
    client.force_login(member)
    return client


def url(name, *args):
    return reverse(f"alcohol:{name}", args=args)


def text(r):
    assert r.status_code == 200, r.status_code
    return re.sub(r"\s+", " ", r.content.decode())


def hidden(page, name):
    return re.search(rf'name="{name}" value="([^"]*)"', page)[1]


def posted(page, **data):
    """What the browser sends from this page's drink form, with the member's changes."""
    out = {"kind": "wine", "unit": "ml", "date": D, "start_time": "18:00"}
    for name in ("form_key", "revision", "replace_free"):
        if f'name="{name}"' in page:
            out[name] = hidden(page, name)
    return {**out, **data}


# ---- who gets in ------------------------------------------------------------------------------------------------------------------

def test_every_page_is_closed_while_the_feature_is_off(web, member):  # noqa: F811
    e, f = drink(member), services.save_favorite(member, services_fields())
    wellness.set_enabled(member, [])
    for u in (url("day_today"), url("day", D), url("day_pick"), url("add"), url("edit", e.pk), url("history"), url("settings"), url("favorite_add"), url("favorite_edit", f.pk)):
        assert web.get(u).status_code == 403, u
    for u in (url("add"), url("edit", e.pk), url("delete", e.pk), url("free"), url("undo_free"), url("settings"), url("favorite_add"), url("favorite_delete", f.pk)):
        assert web.post(u, {"date": D}).status_code == 403, u
    assert Episode.objects.count() == Favorite.objects.count() == 1
    for u in ("/app/", "/app/profile/", "/app/plan/"):
        assert b"/app/alcohol/" not in web.get(u, follow=True).content


def services_fields(**data):
    return {"kind": "beer", "name": "Lager", "amount": 330, "unit": "ml", "abv": 5, "energy_kcal": None, **data}


def test_the_server_switch_closes_it_too(web, settings):
    settings.P12_ALCOHOL = False
    assert web.get(url("day_today")).status_code == 403


def test_someone_elses_drinks_and_favorites_are_not_found(web, member):  # noqa: F811
    other = make_user("other@example.com")
    wellness.set_enabled(other, ["alcohol"])
    with at(other, DAY, 23, 30):
        e, f = drink(other, name="Secret"), services.save_favorite(other, services_fields(name="Secret"))
    for u in (url("edit", e.pk), url("favorite_edit", f.pk), url("add") + f"?fav={f.pk}"):
        assert web.get(u).status_code == 404, u
    for u in (url("edit", e.pk), url("delete", e.pk), url("favorite_edit", f.pk), url("favorite_delete", f.pk)):
        assert web.post(u, {"revision": 1, "kind": "wine", "unit": "ml", "date": D, "start_time": "10:00"}).status_code == 404, u
    assert Episode.objects.get(pk=e.pk).name == Favorite.objects.get(pk=f.pk).name == "Secret"
    assert "Secret" not in text(web.get(url("day_today"))) + text(web.get(url("settings"))) + text(web.get(url("history")))


def test_the_pages_are_never_cached_and_changes_need_post(web, member):  # noqa: F811
    e = drink(member)
    assert "no-store" in web.get(url("day_today"))["Cache-Control"]
    for u in (url("delete", e.pk), url("free"), url("undo_free")):
        assert web.get(u).status_code == 405


# ---- the way there ----------------------------------------------------------------------------------------------------------------

def test_the_ways_in(web, member):  # noqa: F811
    for u in ("/app/", "/app/profile/"):
        assert url("day_today") in web.get(u, follow=True).content.decode(), u
    page = web.get("/app/", follow=True).content.decode()
    assert "Add entry" not in page and "Nothing else planned" not in page  # no other feature is on
    assert wellness.links(member, YESTERDAY)[0]["url"] == url("day", YESTERDAY.isoformat())


# ---- a day --------------------------------------------------------------------------------------------------------------------------

def test_an_empty_day_a_free_day_and_back(web, member):  # noqa: F811
    page = text(web.get(url("day_today")))
    assert "Nothing recorded today" in page and "Not recorded" in page and "marked today" not in page
    r = web.post(url("free"), {"date": D, "seen": hidden(page, "seen")})
    assert r.url == url("day_today")
    page = text(web.get(r.url))
    assert "You marked today as no alcohol so far" in page and "Saved Wed 13 Jan, 23:30" in page
    web.post(url("undo_free"), {"date": D})
    assert "Nothing recorded today" in text(web.get(url("day_today")))


def test_a_day_with_drinks_says_what_marking_it_deletes(web, member):  # noqa: F811
    drink(member, name="Rioja", start_time="17:00", notes="Dinner")
    seen = hidden(text(web.get(url("day_today"))), "seen")
    page = text(web.post(url("free"), {"date": D, "seen": seen}))
    assert "This day has 1 recorded drink" in page and "Rioja" in page and "changed since you looked" not in page and Episode.objects.exists()
    # Another tab adds one before the yes: nothing goes, and the page shows the new list
    drink(member, name="Whiskey", kind="spirits", start_time="22:00")
    again = text(web.post(url("free"), {"date": D, "seen": hidden(page, "seen"), "confirm": "1"}))
    assert "changed since you looked" in again and "Whiskey" in again and Episode.objects.count() == 2
    assert web.post(url("free"), {"date": D, "seen": hidden(again, "seen"), "confirm": "1"}).url == url("day_today")
    assert not Episode.objects.exists() and AlcoholFreeDay.objects.get().date == DAY


def test_a_yes_without_the_list_it_was_for_deletes_nothing(web, member):  # noqa: F811
    drink(member)
    for data in ({"confirm": "1"}, {"confirm": "1", "seen": ""}, {"confirm": "1", "seen": "x"}, {}):
        assert "Delete it, mark no alcohol" in text(web.post(url("free"), {"date": D, **data}))
    assert Episode.objects.count() == 1 and not AlcoholFreeDay.objects.exists()


def test_days_that_cannot_be_opened(web):
    tomorrow = (DAY + dt.timedelta(days=1)).isoformat()
    for bad in (tomorrow, "1999-01-01", "2027-13-01", "x"):
        assert web.get(url("day", bad)).status_code == 404
        assert web.post(url("free"), {"date": bad}).status_code == 404
        assert web.get(url("day_pick") + f"?date={bad}").url == url("day_today")
    assert web.get(url("day_pick") + f"?date={YESTERDAY}").url == url("day", YESTERDAY.isoformat())
    assert not AlcoholFreeDay.objects.exists()


# ---- a drink ----------------------------------------------------------------------------------------------------------------------

def test_add_two_drinks_and_see_them_apart(web, member):  # noqa: F811
    for data in ({"name": "Rioja", "amount": "150", "abv": "12", "start_time": "17:00", "finish_time": "19:00", "notes": "Dinner", "tags": ["social", "dinner"]},
                 {"kind": "spirits", "name": "Whiskey", "amount": "50", "abv": "40", "start_time": "22:00", "finish_time": "00:30"}):
        page = text(web.get(url("add") + f"?date={YESTERDAY}"))
        assert web.post(url("add"), posted(page, date=YESTERDAY.isoformat(), **data)).url == url("day", YESTERDAY.isoformat())
    page = text(web.get(url("day", YESTERDAY.isoformat())))
    assert page.index("Rioja") < page.index("Whiskey") and "17:00–19:00" in page and "22:00–00:30" in page and "2 recorded drinks" in page
    assert "Dinner" in page and "Social" in page


def test_a_missing_answer_keeps_what_was_typed(web):
    r = web.post(url("add"), {**posted(text(web.get(url("add")))), "kind": "", "name": "Rioja", "abv": "120", "date": YESTERDAY.isoformat()})
    page = text(r)
    assert "Not saved yet" in page and 'value="Rioja"' in page and "p12-error" in page and "Tue 12 Jan" in page
    assert not Episode.objects.exists()


def test_the_same_form_twice_is_saved_once(web):
    data = posted(text(web.get(url("add"))))
    for _ in range(2):
        assert web.post(url("add"), data).url == url("day_today")
    assert "Already saved" in text(web.post(url("add"), {**data, "notes": "Changed after going back"})) and Episode.objects.count() == 1


def test_a_drink_on_a_free_day_asks_first(web, member):  # noqa: F811
    services.declare_free(member, DAY)
    services.declare_free(member, YESTERDAY)
    page = text(web.post(url("add"), posted(text(web.get(url("add"))), name="Rioja")))
    assert "is marked as no alcohol" in page and 'value="Rioja"' in page and not Episode.objects.exists()
    # The yes is for the day the page named: another day chosen on that page asks again
    other = text(web.post(url("add"), posted(page, date=YESTERDAY.isoformat())))
    assert "Tue 12 Jan is marked as no alcohol" in other and AlcoholFreeDay.objects.count() == 2 and not Episode.objects.exists()
    assert web.post(url("add"), posted(page)).url == url("day_today")
    assert AlcoholFreeDay.objects.get().date == YESTERDAY and Episode.objects.get().date == DAY


def test_moving_a_drink_onto_a_free_day_asks_too(web, member):  # noqa: F811
    e = drink(member)
    services.declare_free(member, YESTERDAY)
    y = YESTERDAY.isoformat()
    page = text(web.post(url("edit", e.pk), posted(text(web.get(url("edit", e.pk))), date=y)))
    assert "Tue 12 Jan is marked as no alcohol" in page and Episode.objects.get().date == DAY
    assert web.post(url("edit", e.pk), posted(page, date=y)).url == url("day", y)
    assert Episode.objects.get().date == YESTERDAY and not AlcoholFreeDay.objects.exists()


def test_a_drink_past_midnight_moves_with_its_finish(web, member):  # noqa: F811
    e = drink(member, date=YESTERDAY.isoformat(), start_time="22:00", finish_time="00:30")
    page = text(web.get(url("edit", e.pk)))
    assert hidden(page, "finish_date") == ""
    day_before = (YESTERDAY - dt.timedelta(days=1)).isoformat()
    web.post(url("edit", e.pk), posted(page, date=day_before, start_time="22:00", finish_time="00:30", finish_date=""))
    before, e = e, Episode.objects.get()
    assert (before.finished_at - e.finished_at, e.date.isoformat()) == (dt.timedelta(days=1), day_before)


def test_a_change_made_elsewhere_wins_and_nothing_typed_is_lost(web, member):  # noqa: F811
    e = drink(member, name="Rioja", amount="150")
    old = text(web.get(url("edit", e.pk)))
    web.post(url("edit", e.pk), posted(old, name="Malbec", amount="175"))
    page = text(web.post(url("edit", e.pk), posted(old, name="Rioja", amount="200", notes="Mine")))
    assert "changed somewhere else" in page and 'value="Malbec"' in page
    listed = page[page.index("What you tried to save"):page.index("Make your change again")]
    assert "200 ml" in listed and "Rioja" in listed and "Mine" in listed and "Started" not in listed
    assert Episode.objects.get().amount == 175
    web.post(url("edit", e.pk), posted(page, amount="200"))  # the page now carries the latest revision
    assert Episode.objects.get().amount == 200


def test_an_old_page_cannot_delete_a_changed_drink(web, member):  # noqa: F811
    e = drink(member)
    old = hidden(text(web.get(url("edit", e.pk))), "revision")
    web.post(url("edit", e.pk), posted(text(web.get(url("edit", e.pk))), notes="New"))
    for revision in (old, "", "x", "²"):
        assert web.post(url("delete", e.pk), {"revision": revision}).url == url("edit", e.pk)
    assert Episode.objects.exists()
    web.post(url("delete", e.pk), {"revision": hidden(text(web.get(url("edit", e.pk))), "revision")})
    assert not Episode.objects.exists() and "Nothing recorded today" in text(web.get(url("day_today")))


def test_a_drink_after_midnight_stays_on_its_day(web):
    web.post(url("add"), posted(text(web.get(url("add"))), date=YESTERDAY.isoformat(), start_time="23:00", finish_time="01:00"))
    assert "23:00–01:00" in text(web.get(url("day", YESTERDAY.isoformat()))) and "Nothing recorded today" in text(web.get(url("day_today")))


# ---- nutrition --------------------------------------------------------------------------------------------------------------------

def test_the_meal_and_energy_fields_come_with_nutrition(web, member):  # noqa: F811
    assert "Already counted in a meal" not in text(web.get(url("add")))
    wellness.set_enabled(member, ["alcohol", "nutrition"])
    meal = nutrition.add_meal(member, {"title": "Pasta with wine", "date": DAY, "time": dt.time(18), "note": ""})
    assert "Pasta with wine" not in text(web.get(url("add")))  # planned isn't eaten
    wellness.record(member, meal.pk, "done")
    page = text(web.get(url("add")))
    assert "Wed 13 Jan: Pasta with wine" in page
    web.post(url("add"), posted(page, energy_kcal="120", meal=meal.pk))
    e = Episode.objects.get()
    assert (e.energy_kcal, e.meal_id) == (120, meal.pk)
    # Nutrition off: the fields aren't on the form, and saving it keeps both
    wellness.set_enabled(member, ["alcohol"])
    web.post(url("edit", e.pk), posted(text(web.get(url("edit", e.pk))), notes="Later"))
    e.refresh_from_db()
    assert (e.notes, e.energy_kcal, e.meal_id) == ("Later", 120, meal.pk)


# ---- favorites and settings -------------------------------------------------------------------------------------------------------

def test_favorites_fill_in_a_drink_and_never_change_old_ones(web, member):  # noqa: F811
    web.post(url("favorite_add"), {"kind": "beer", "name": "Lager", "amount": "330", "unit": "ml", "abv": "5"})
    f = Favorite.objects.get()
    page = text(web.get(url("add") + f"?date={YESTERDAY}&fav={f.pk}"))
    assert 'value="Lager"' in page and 'value="330"' in page and 'aria-current="true"' in page and f'value="{YESTERDAY}"' in page
    web.post(url("add"), posted(page, kind="beer", name="Lager", amount="330", abv="5", date=YESTERDAY.isoformat()))
    web.post(url("favorite_edit", f.pk), {"kind": "beer", "name": "Stout", "amount": "500", "unit": "ml", "abv": "4"})
    f.refresh_from_db()
    assert (f.name, f.amount, Episode.objects.get().name) == ("Stout", 500, "Lager")
    assert "Stout" in text(web.get(url("settings")))
    web.post(url("favorite_delete", f.pk))
    assert not Favorite.objects.exists() and Episode.objects.exists()


def test_a_favorite_form_says_what_is_missing(web, member):  # noqa: F811
    assert "Not saved yet" in text(web.post(url("favorite_add"), {"unit": "ml", "name": "X"}))
    for n in range(services.MAX_FAVORITES):
        services.save_favorite(member, services_fields(name=str(n)))
    page = text(web.post(url("favorite_add"), {"kind": "beer", "name": "One more", "unit": "ml"}))
    assert 'value="One more"' in page and "Check the fields" not in page and Favorite.objects.count() == services.MAX_FAVORITES


def test_unit_and_reminder(web, member):  # noqa: F811
    web.post(url("settings"), {"unit": "fl_oz", "reminder": "on"})
    assert Preferences.objects.get().unit == "fl_oz" and "alcohol" in wellness.reminder_modules(member)
    assert '<option value="fl_oz" selected>' in text(web.get(url("add")))
    assert '<option value="fl_oz" selected>' in text(web.get(url("favorite_add")))
    web.post(url("settings"), {"unit": "ml"})
    assert services.unit(member) == "ml" and not ModuleSetting.objects.get(user=member, module="alcohol").reminders
    web.post(url("settings"), {"unit": "pint", "reminder": "on"})
    assert services.unit(member) == "ml" and not ModuleSetting.objects.get(user=member, module="alcohol").reminders
    services.delete_all(member)
    assert not Preferences.objects.exists()


def test_settings_names_the_ai_only_where_there_is_one(web, settings):
    for on in (True, False):
        settings.PROJECT12_COACH_ENABLED = on
        assert (reverse("ai:consent") in text(web.get(url("settings")))) == on


def test_the_pages_say_who_can_see_it_now(web, member, settings):  # noqa: F811
    settings.PROJECT12_COACH_ENABLED = True
    read, notes = "alcohol:read", "alcohol_notes:read"

    def says():
        return text(web.get(url("day_today"))) + text(web.get(url("add")))
    page = says()
    assert "Right now you don't share it with anyone." in unescape(page) and "Right now you don't.<" in unescape(page) and "Only you" not in page
    share(web, read)
    page = unescape(says())
    assert "Right now you share the summary with AI." in page and "Right now you don't.<" in page
    share(web, read, notes)
    page = says()
    assert "Right now you share the summary, notes and context with AI." in page and "Right now you share them with AI." in page
    assert "Summary, names, notes and context are shared" in text(web.get(url("settings")))
    share(web)  # taken back
    assert "don't share it with anyone" in unescape(says())
    share(web, read, notes)
    settings.PROJECT12_COACH_ENABLED = False  # no AI on this server, so nobody reads it
    assert "don't share it with anyone" in unescape(says())


def test_a_sum_that_leaves_drinks_out_is_named_incomplete(web, member):  # noqa: F811
    drink(member, amount="150", abv="12")
    pages = (url("day_today"), url("history"), url("history") + "?by=week")
    assert not any("ncomplete," in text(web.get(u)) or "std, incomplete" in text(web.get(u)) for u in pages)
    drink(member, kind="beer", start_time="20:00")
    page = text(web.get(pages[0]))
    assert "150 ml<small>Incomplete, 1 left out</small>" in page and page.count("Incomplete, 1 left out") == 3 and "2 recorded drinks" in page
    assert "about 1.0 US std, incomplete" in text(web.get(pages[2])) and "1.0 (incomplete)" in text(web.get(pages[1]))


# ---- look back --------------------------------------------------------------------------------------------------------------------

def test_history_counts_days_and_totals(web, member):  # noqa: F811
    drink(member, amount="150", abv="12")
    drink(member, kind="beer", start_time="20:00")
    services.declare_free(member, YESTERDAY)
    page = text(web.get(url("history")))
    assert "January 2027" in page and url("day", YESTERDAY.isoformat()) in page
    assert re.search(r"<strong>1</strong> [^<]*no alcohol", page) and re.search(r"<strong>11</strong> not recorded", page), page
    week = text(web.get(url("history") + "?by=week"))
    assert "11–17 Jan 2027" in week
    beer = text(web.get(url("history") + "?kind=beer&date=2027-01-05"))
    # Days with other drinks still count as days with drinks, and the page says which numbers are only beer
    assert "The days show drinks of any type" in beer and "totals below count only beer or cider" in beer and "<strong>1</strong> day with drinks of any type" in beer
    assert "kind=beer" in beer and 'name="date" value="2027-01-05"' in beer


def test_history_copes_with_any_address(web):
    for q in ("?by=x&kind=x&date=x", "?date=2099-01-01", "?date=0001-01-01", "?by=week&date=2024-12-31", "?date=2000-01-01", "?by=week&date=2000-01-01"):
        assert web.get(url("history") + q).status_code == 200, q
    assert "30 Dec 2024–5 Jan 2025" in text(web.get(url("history") + "?by=week&date=2024-12-31"))


def test_a_week_with_nothing_recorded_is_not_a_week_of_zero(web, member):  # noqa: F811
    drink(member, amount="150", abv="12")
    page = text(web.get(url("history")))
    assert page.count("Nothing recorded") == 11 and "Not known" not in page
