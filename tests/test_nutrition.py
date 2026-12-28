"""Meals, repeats, recipes and the shopping list (#26). Synthetic data only."""
import datetime as dt
import json
import threading
import uuid
from decimal import Decimal
from fractions import Fraction
from unittest import mock

import pytest
from django.core import mail
from django.core.exceptions import ObjectDoesNotExist
from django.core.management import call_command
from django.db import connection, transaction
from django.urls import reverse
from django.utils import timezone

from conftest import make_user
from nutrition import ingredients, services
from nutrition.models import FoodPreferences, ItemCategory, Meal, MealRepeat, Recipe, ShoppingItem, ShoppingList
from training.models import ScheduledSession
from wellness import services as wellness
from wellness.models import DayEntry

pytestmark = pytest.mark.django_db
DAY = dt.timedelta(days=1)


def body(r):
    return r.content.decode()


@pytest.fixture
def member(planned_user):
    wellness.set_enabled(planned_user, ["nutrition"])
    return planned_user


@pytest.fixture
def today(member):
    return member.profile.today()


def recipe(user, **kw):
    return Recipe.objects.create(user=user, **{"title": "Lentil soup", "servings": 2, "ingredients": "200 g red lentils\n1 onion, chopped\nsalt",
                                               "instructions": "Simmer for 20 minutes.", **kw})


def add(user, day, every=0, **kw):
    data = {"title": "Lentil soup", "time": None, "note": "", "label": "Dinner", "recipe": None, "date": day, **kw}
    return services.add_meal(user, data, every)


def change(user, entry, every=0, later=False, **kw):
    meal = services.meal_of(entry)
    data = {"title": entry.title, "date": entry.date, "time": entry.time, "note": entry.note, "label": meal.label, "recipe": meal.recipe, **kw}
    return services.edit_meal(user, entry.pk, data, every, later)


def dates(user, **kw):
    return list(DayEntry.objects.filter(user=user, **kw).values_list("date", flat=True))


def form(day, **kw):
    return {"label": "Dinner", "title": "Lentil soup", "date": day.isoformat(), "every": "0", **kw}


# ---- reading ingredients -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text, name, amount, group", [
    ("400 g chickpeas", "chickpeas", 400, "g"), ("1.5kg Potatoes", "Potatoes", 1500, "g"), ("1,5 l milk", "milk", 1500, "ml"),
    ("1/2 tsp salt, fine", "salt", Fraction(1, 2), "tsp"), ("1 1/2 cups of rice", "rice", Fraction(3, 2), "cup"),
    ("½ tbsp oil", "oil", Fraction(3, 2), "tsp"), ("1½ lb beef", "beef", 24, "oz"), ("2 eggs", "eggs", 2, ""),
    ("- 2 cans chopped tomatoes (400 g)", "chopped tomatoes", 2, "can"), ("salt", "salt", None, "none"),
    ("2-3 carrots", "2-3 carrots", None, "none"), ("1/0 onion", "1/0 onion", None, "none"), ("5% fat mince", "5% fat mince", None, "none"),
    ("2 slices", "slices", 2, ""), ("12345678 g rice", "12345678 g rice", None, "none"),
])
def test_ingredient_lines(text, name, amount, group):
    line = ingredients.parse_line(text)
    assert (line.name, line.amount, line.group) == (name, amount, group)


def test_names_match_without_case_or_plural_and_amounts_read_naturally():
    for a, b in (("Tomatoes", "tomato"), ("Red  Onions", "red onion"), ("berries", "Berry")):
        assert ingredients.name_key(a) == ingredients.name_key(b)
    assert ingredients.name_key("large eggs") != ingredients.name_key("eggs")
    shown = [ingredients.show(*x) for x in ((1500, "g"), (6, "tsp"), (4, "tsp"), (2, "can"), (1, "can"), (3, ""), (24, "oz"), (None, "none"))]
    assert shown == ["1.5 kg", "2 tbsp", "4 tsp", "2 cans", "1 can", "3", "1.5 lb", ""]
    assert [ingredients.guess_category(ingredients.name_key(n)) for n in ("Coconut milk", "whole milk", "frozen peas", "zzz")] == [
        "dry", "dairy", "frozen", "other"]


# ---- access ----------------------------------------------------------------------------------------------------------------

def urls(entry, r, item):
    return [reverse(f"nutrition:{n}", args=a) for n, a in (
        ("week", []), ("week_of", ["2027-01-04"]), ("add", []), ("meal", [entry.pk]), ("edit", [entry.pk]), ("recipes", []),
        ("recipe_add", []), ("recipe", [r.pk]), ("recipe_edit", [r.pk]), ("shopping", []), ("preferences", []),
        ("copy_week", []), ("record", [entry.pk]), ("delete", [entry.pk]), ("recipe_delete", [r.pk]), ("item_add", []), ("item", [item.pk]))]


def test_everything_is_refused_while_off_and_nothing_changes(member, today, client_for):
    r = recipe(member)
    e = add(member, today, recipe=r)
    item = services.make_list(member, today, today).items.first()
    c = client_for(member)
    assert all(c.get(u).status_code == 200 for u in urls(e, r, item)[:11])
    assert all(c.get(u).status_code == 405 for u in urls(e, r, item)[11:])
    wellness.set_enabled(member, ["supplements"])
    for u in urls(e, r, item):
        assert c.post(u, {"status": "done", "state": "bought", "action": "start"}).status_code == 403
    assert "/app/meals/" not in body(c.get(reverse("today"))) + body(c.get(reverse("plan")))
    e.refresh_from_db()
    assert e.status == "planned" and Recipe.objects.count() == 1 and not FoodPreferences.objects.exists()


def test_another_member_sees_and_changes_nothing(member, today, client_for):
    r = recipe(member)
    e = add(member, today, recipe=r)
    item = services.make_list(member, today, today).items.first()
    other = make_user("b@example.com", onboarded_at=timezone.now())
    wellness.set_enabled(other, ["nutrition"])
    c = client_for(other)
    for name, pk in (("meal", e.pk), ("edit", e.pk), ("record", e.pk), ("delete", e.pk), ("recipe", r.pk), ("recipe_edit", r.pk),
                     ("recipe_delete", r.pk), ("item", item.pk)):
        assert c.post(reverse(f"nutrition:{name}", args=[pk]), {"status": "done", "state": "bought"}).status_code == 404
    for name in ("week", "recipes", "shopping", "add"):
        assert "Lentil soup" not in body(c.get(reverse(f"nutrition:{name}")))
    page = body(c.post(reverse("nutrition:add"), form(today, recipe=r.pk)))  # someone else's recipe
    assert "Choose one of your recipes" in page and not DayEntry.objects.filter(user=other).exists()


def test_services_refuse_writes_while_off_or_for_someone_else(member, today):
    r = recipe(member)
    e = add(member, today, every=1, recipe=r)
    item = services.make_list(member, today, today).items.first()
    other = make_user("b@example.com", onboarded_at=timezone.now())
    wellness.set_enabled(other, ["nutrition"])
    line, week = ingredients.parse_line("2 eggs"), today - dt.timedelta(days=today.weekday())
    owned = [lambda u: services.record_meal(u, e.pk, "done"), lambda u: wellness.record(u, e.pk, "done"), lambda u: wellness.delete(u, e.pk),
             lambda u: services.delete_meal(u, e.pk, later=True), lambda u: services.correct_meal(u, e.pk, "x"), lambda u: change(u, e, title="x"),
             lambda u: services.save_recipe(u, r, {"title": "x"}), lambda u: services.delete_recipe(u, r), lambda u: add(u, today, recipe=r),
             lambda u: services.set_item(u, item, "bought"), lambda u: services.move_item(u, item, "dry")]
    for write in owned:
        with pytest.raises(ObjectDoesNotExist):
            write(other)
    services.remove_item(other, item)
    wellness.set_enabled(member, [])
    before = [list(m.objects.order_by("pk").values()) for m in (DayEntry, Meal, MealRepeat, Recipe, ShoppingItem, ShoppingList)]
    for write in [*owned, lambda u: services.make_list(u, today, today), lambda u: services.add_item(u, line), services.set_preferences,
                  lambda u: services.copy_week(u, week, week + 7 * DAY), lambda u: services.remove_item(u, item)]:
        with pytest.raises(wellness.ModuleOff):
            write(member)
    services.ensure(member, today + 90 * DAY)  # a page still loading writes nothing, quietly
    assert before == [list(m.objects.order_by("pk").values()) for m in (DayEntry, Meal, MealRepeat, Recipe, ShoppingItem, ShoppingList)]
    wellness.set_enabled(member, ["nutrition"])
    for bad in (lambda: wellness.record(member, e.pk, "eaten"), lambda: services.set_item(member, item, "x"), lambda: services.move_item(member, item, "x")):
        with pytest.raises(ValueError):
            bad()


def test_a_page_that_passed_its_check_is_still_refused_after_turning_off(member, today, client_for):
    e = add(member, today)
    plain = DayEntry.objects.create(user=member, module="nutrition", date=today, title="Oats")
    c = client_for(member)
    wellness.set_enabled(member, [])
    data = {"module": "nutrition", "title": "x", "date": today.isoformat(), "status": "planned"}
    # the view's own check saw the module on; the write has to notice
    with mock.patch("wellness.services.enabled", return_value=["nutrition"]):
        for name, args in (("wellness:add", []), ("wellness:edit", [plain.pk]), ("wellness:delete", [plain.pk]), ("nutrition:delete", [e.pk])):
            assert c.post(reverse(name, args=args), data).status_code == 403
        for name in ("wellness:record", "nutrition:record"):
            assert c.post(reverse(name, args=[e.pk]), {"status": "done"}).status_code == 403
        assert c.post(reverse("nutrition:add"), form(today)).status_code == 403
        assert c.post(reverse("nutrition:edit", args=[e.pk]), form(today, status="planned")).status_code == 403
    assert sorted(DayEntry.objects.values_list("title", "status")) == [("Lentil soup", "planned"), ("Oats", "planned")]


def test_shared_routes_hand_repeating_meals_to_nutrition(member, today, client_for):
    add(member, today, every=1)
    c = client_for(member)
    for day in (today, today + DAY):
        url = reverse("wellness:edit", args=[on(day).pk])
        r = c.post(url, {"title": "x", "date": today.isoformat(), "status": "planned"})
        assert r["Location"] == reverse("nutrition:edit", args=[on(day).pk]) and on(day).title == "Lentil soup"
    c.post(reverse("wellness:record", args=[on(today).pk]), {"status": "done"})
    change(member, on(today + DAY), every=7, later=True)  # the logged day stays, once
    c.post(reverse("wellness:delete", args=[on(today + DAY).pk]))
    services.ensure(member, today + 90 * DAY)
    found = dates(member)
    assert on(today).status == "done" and today + DAY not in found and today + 8 * DAY in found and len(found) == len(set(found))


# ---- planning ----------------------------------------------------------------------------------------------------------------

def test_add_a_meal_and_see_it_on_the_week_today_and_the_day(member, today, client_for):
    c = client_for(member)
    r = recipe(member)
    data = form(today, title="", recipe=r.pk, time="18:30", amount="1.5", unit="servings", adaptation="No chilli for the kids", form_key=str(uuid.uuid4()))
    c.post(reverse("nutrition:add"), data)
    c.post(reverse("nutrition:add"), data)  # sent twice
    e = DayEntry.objects.get()
    assert (e.title, e.module, e.meal.label) == ("Lentil soup", "nutrition", "Dinner")
    for page in (body(c.get(reverse("today"))), body(c.get(reverse("wellness:day", args=[today.isoformat()])))):
        assert "18:30" in page and "Dinner · 1.5 servings" in page and "Simmer for 20 minutes." in page
    assert "Dinner · 1.5 servings" in body(c.get(reverse("nutrition:week")))
    assert "No chilli for the kids" in body(c.get(reverse("nutrition:meal", args=[e.pk])))


@pytest.mark.parametrize("bad", [{"title": ""}, {"date": "1999-01-01"}, {"date": ""}, {"label": "x"}, {"amount": "-1"}, {"cook_for": "101"},
                                 {"every": "3"}, {"time": "99:00"}])
def test_invalid_meals_are_explained_and_not_saved(member, today, client_for, bad):
    page = body(client_for(member).post(reverse("nutrition:add"), {**form(today), **bad}))
    assert "Not saved yet" in page and not DayEntry.objects.exists()


def test_seven_day_rotation_repeats_weekly_without_duplicates(member, today):
    monday = today - dt.timedelta(days=today.weekday()) + 7 * DAY
    for i in range(7):
        add(member, monday + i * DAY, every=7, title=f"Dinner {i}")
    for _ in range(2):
        services.ensure(member, monday + 60 * DAY)
    week = DayEntry.objects.filter(date__gte=monday + 28 * DAY, date__lt=monday + 35 * DAY)
    assert [e.title for e in week] == [f"Dinner {i}" for i in range(7)]
    rows = DayEntry.objects.values_list("date", "title")
    assert len(rows) == len(set(rows))


def test_pages_and_reminders_write_repeating_days_as_time_passes(member, today, client_for):
    add(member, today, every=1)
    far = today + 100 * DAY
    assert far not in dates(member)
    page = body(client_for(member).get(reverse("nutrition:week_of", args=[far.isoformat()])))
    assert page.count("Lentil soup") >= 7
    client_for(member).get(reverse("nutrition:week_of", args=["2099-01-01"]))
    assert max(dates(member)) <= today + 366 * DAY
    # a long break: days that went by unseen are not filled in afterwards
    MealRepeat.objects.update(written_to=today - 10 * DAY)
    DayEntry.objects.all().delete()
    services.ensure(member, today)
    assert min(dates(member)) == today


def test_reminder_counts_a_repeating_meal_written_that_day(member):
    ScheduledSession.objects.filter(user=member).delete()
    wellness.set_reminders(member, ["nutrition"])
    day = member.profile.today() + 200 * DAY
    add(member, member.profile.today(), every=1, title="Private title")
    moment = dt.datetime.combine(day, dt.time(9), tzinfo=member.profile.tz)
    with mock.patch("django.utils.timezone.now", return_value=moment.astimezone(dt.UTC)):
        call_command("send_reminders")
        call_command("send_reminders")
    [m] = mail.outbox
    assert "1 entry planned" in m.body and "Private" not in m.body + m.alternatives[0][0]


def test_repeats_keep_local_days_across_a_clock_change():
    u = make_user(timezone="America/New_York", onboarded_at=timezone.now())
    wellness.set_enabled(u, ["nutrition"])
    with mock.patch("django.utils.timezone.now", return_value=dt.datetime(2027, 3, 13, 4, 0, tzinfo=dt.UTC)):  # still 12 March there
        assert u.profile.today() == dt.date(2027, 3, 12)
        add(u, dt.date(2027, 3, 12), every=1, time=dt.time(2, 30))
        found = DayEntry.objects.filter(date__lte=dt.date(2027, 3, 16))
        assert [(e.date.day, e.time) for e in found] == [(d, dt.time(2, 30)) for d in range(12, 17)]


# ---- changing one day or the future ----------------------------------------------------------------------------------------------

@pytest.fixture
def daily(member, today):
    """A dinner every day since 3 days ago; two days ago was eaten."""
    first = add(member, today - 3 * DAY, every=1)
    for n in (2, 1):
        e = DayEntry.objects.create(user=member, module="nutrition", date=today - n * DAY, title="Lentil soup")
        Meal.objects.create(entry=e, repeat=first.meal.repeat, label="Dinner")
    services.record_meal(member, DayEntry.objects.get(date=today - 2 * DAY).pk, "done")
    return member


def on(day):
    return DayEntry.objects.get(date=day)


def test_change_only_one_day(daily, today):
    change(daily, on(today + DAY), every=1, title="Pizza")
    assert [on(today + n * DAY).title for n in range(3)] == ["Lentil soup", "Pizza", "Lentil soup"]
    assert MealRepeat.objects.get().title == "Lentil soup"


def test_change_this_and_later_keeps_the_past_and_single_changes(daily, today):
    change(daily, on(today + 3 * DAY), every=1, title="Pizza")
    services.delete_meal(daily, on(today + 4 * DAY).pk)
    services.record_meal(daily, on(today + 5 * DAY).pk, "skipped")
    change(daily, on(today + 2 * DAY), every=1, later=True, title="Curry", time=dt.time(19))
    titles = {n: on(today + n * DAY).title for n in (-3, -2, -1, 0, 1, 2, 3, 5, 6)}
    assert titles == {-3: "Lentil soup", -2: "Lentil soup", -1: "Lentil soup", 0: "Lentil soup", 1: "Lentil soup", 2: "Curry", 3: "Pizza",
                      5: "Lentil soup", 6: "Curry"}
    assert today + 4 * DAY not in dates(daily)
    services.ensure(daily, today + 80 * DAY)
    assert (on(today + 80 * DAY).title, on(today + 80 * DAY).time) == ("Curry", dt.time(19))


def test_change_the_rhythm_or_day_from_here_on(daily, today):
    change(daily, on(today + 3 * DAY), every=1, title="Pizza")
    change(daily, on(today + 2 * DAY), every=7, later=True)
    found = [d for d in dates(daily) if d >= today]
    assert found[:5] == [today, today + DAY, today + 2 * DAY, today + 3 * DAY, today + 9 * DAY] and len(found) == len(set(found))
    change(daily, on(today + 9 * DAY), every=7, later=True, date=today + 8 * DAY)
    services.ensure(daily, today + 90 * DAY)
    found = [d for d in dates(daily) if d > today + 3 * DAY]
    assert found[:3] == [today + n * DAY for n in (8, 15, 22)] and len(found) == len(set(found))
    assert on(today - 2 * DAY).status == "done"


def test_stop_repeating_and_delete_later_days(daily, today):
    change(daily, on(today + 2 * DAY), every=0, later=True)
    assert max(dates(daily)) == today + 2 * DAY
    services.ensure(daily, today + 90 * DAY)
    assert max(dates(daily)) == today + 2 * DAY and on(today + 2 * DAY).origin == ""
    services.delete_meal(daily, on(today).pk, later=True)
    services.ensure(daily, today + 90 * DAY)
    assert dates(daily) == [today - 3 * DAY, today - 2 * DAY, today - DAY, today + 2 * DAY]


def test_services_refuse_series_changes_that_reach_the_past(daily, today):
    def state():
        return [list(m.objects.order_by("pk").values()) for m in (DayEntry, Meal, MealRepeat)]
    before = state()
    missed, ahead = on(today - DAY), on(today + 2 * DAY)
    for write in (lambda: change(daily, missed, every=1, later=True, title="Curry"), lambda: change(daily, missed, every=7, later=True),
                  lambda: change(daily, missed, every=0, later=True), lambda: change(daily, missed, every=1, later=True, date=today + DAY),
                  lambda: change(daily, ahead, every=1, later=True, date=today - DAY), lambda: services.delete_meal(daily, missed.pk, later=True),
                  lambda: services.delete_meal(daily, on(today - 2 * DAY).pk, later=True)):
        with pytest.raises(wellness.Refused):
            write()
        assert state() == before
    past = list(DayEntry.objects.filter(date__lt=today).order_by("pk").values())
    change(daily, on(today), every=1, later=True, title="Curry")
    change(daily, on(today + DAY), every=7, later=True, date=today)
    services.delete_meal(daily, on(today + 7 * DAY).pk, later=True)
    assert list(DayEntry.objects.filter(date__lt=today).order_by("pk").values()) == past


def test_scope_and_stale_forms_through_the_pages(daily, today, client_for):
    c = client_for(daily)
    e = on(today + DAY)
    url = reverse("nutrition:edit", args=[e.pk])
    assert "This and later days" in body(c.get(url))
    assert "This and later days" not in body(c.get(reverse("nutrition:edit", args=[on(today - DAY).pk])))  # the past changes one day at a time
    data = form(e.date, title="Curry", every="1", scope="later")
    assert "Choose today or later" in body(c.post(url, {**data, "status": "planned", "date": (today - DAY).isoformat()}))
    services.record_meal(daily, e.pk, "skipped")
    page = body(c.post(url, {**data, "status": "planned"}, follow=True))
    assert "changed in the meantime" in page and on(today + 2 * DAY).title == "Lentil soup"
    c.post(reverse("nutrition:delete", args=[on(today - DAY).pk]), {"scope": "later"})  # a past day never deletes later ones
    assert today in dates(daily) and today - DAY not in dates(daily)


def test_an_entry_from_the_short_form_can_become_a_repeating_meal(member, today, client_for):
    e = DayEntry.objects.create(user=member, module="nutrition", date=today, title="Oats")
    c = client_for(member)
    assert c.get(reverse("nutrition:meal", args=[e.pk])).status_code == 200
    c.post(reverse("nutrition:edit", args=[e.pk]), form(today, title="Oats", label="other", own_label="Second breakfast", every="7", status="planned"))
    assert [x.title for x in DayEntry.objects.filter(date__in=[today, today + 7 * DAY])] == ["Oats", "Oats"]
    assert on(today).meal.label == "Second breakfast"


def test_copy_a_week_twice_adds_it_once(member, today, client_for):
    start = today - dt.timedelta(days=today.weekday())
    add(member, start + 6 * DAY, title="Roast", recipe=recipe(member))
    add(member, start + 6 * DAY, title="Fruit", label="Snack")
    add(member, start + 13 * DAY, title="roast")  # already planned there
    c = client_for(member)
    data = {"start": start.isoformat(), "target": (start + 9 * DAY).isoformat(), "weeks": "2"}
    assert "Copied 3 meals. Left out 1" in body(c.post(reverse("nutrition:copy_week"), data, follow=True))
    assert "Copied 0 meals. Left out 4" in body(c.post(reverse("nutrition:copy_week"), data, follow=True))
    assert DayEntry.objects.get(date=start + 20 * DAY, title="Roast").meal.recipe is not None
    assert "different week" in body(c.post(reverse("nutrition:copy_week"), {**data, "target": start.isoformat()}, follow=True))
    services.copy_week(member, start, start - 7 * DAY)
    assert min(dates(member)) >= min(today, start + 6 * DAY)  # nothing is planned on days that have passed


# ---- what happened ---------------------------------------------------------------------------------------------------------------

def test_eaten_something_else_undo_and_retry(member, today, client_for):
    c = client_for(member)
    e = add(member, today)
    url = reverse("nutrition:record", args=[e.pk])
    c.post(url, {"status": "done", "instead": ""})
    assert on(today).status == "planned"
    c.post(url, {"status": "done", "instead": "Cheese toast"})
    c.post(url, {"status": "done"})  # a second tap keeps the record
    assert on(today).meal.instead == "Cheese toast"
    assert "Had instead: Cheese toast" in body(c.get(reverse("today")))
    c.post(reverse("wellness:record", args=[e.pk]), {"status": "planned"})  # Undo on Today
    c.post(reverse("wellness:record", args=[e.pk]), {"status": "done"})
    assert (on(today).status, on(today).meal.instead) == ("done", "")
    assert c.post(url, {"status": "eaten"}).status_code == 400


def test_nutrition_figures_are_optional_and_only_what_was_typed(member, today, client_for):
    c = client_for(member)
    e = add(member, today)
    services.record_meal(member, e.pk, "done")
    url = reverse("nutrition:edit", args=[e.pk])
    at = on(today).done_at.astimezone(member.profile.tz)
    data = {"status": "done", "done_date": at.date().isoformat(), "done_time": f"{at:%H:%M}", "note": "half", "protein_g": "18.5"}
    assert "Nutrition figures" in body(c.get(url))
    assert c.post(url, data).status_code == 302
    m = on(today).meal
    assert (m.protein_g, m.energy_kcal, on(today).note, on(today).title) == (Decimal("18.5"), None, "half", "Lentil soup")
    assert c.post(url, {**data, "energy_kcal": "-5"}).status_code == 200


@pytest.mark.parametrize("again", ["done", "skipped"])
def test_undo_on_today_forgets_what_was_actually_eaten_but_not_the_plan(member, today, client_for, again):
    c = client_for(member)
    e = add(member, today, recipe=recipe(member), amount=Decimal("1.5"), unit="servings", cook_for=4, adaptation="Mild", note="Planned note")
    shared = reverse("wellness:record", args=[e.pk])
    c.post(shared, {"status": "done"})
    at = on(today).done_at.astimezone(member.profile.tz)
    figures = {"energy_kcal": "520", "protein_g": "18.5", "carbs_g": "60", "fat_g": "9"}
    c.post(reverse("nutrition:edit", args=[e.pk]), {"status": "done", "done_date": at.date().isoformat(), "done_time": f"{at:%H:%M}",
                                                    "note": "Planned note", "instead": "Toast", **figures})

    def exported():
        [e] = json.loads(c.get(reverse("data:export") + "?format=json&include=nutrition").content)["wellness"]["entries"]
        return {**e, **e["meal"]}
    actual = ["instead", *figures]
    assert [exported()[f] for f in actual] == ["Toast", 520, "18.5", "60.0", "9.0"]
    for status in ("planned", again):
        c.post(shared, {"status": status})
        row = exported()
        assert row["status"] == status and [row[f] for f in actual] == ["", None, None, None, None]
        assert (row["amount"], row["unit"], row["cook_for"], row["adaptation"]) == ("1.50", "servings", 4, "Mild")
        assert services.recipe_of(on(today), today)["title"] == "Lentil soup" and on(today).note == "Planned note"


# ---- recipes and history --------------------------------------------------------------------------------------------------------------

def test_history_keeps_the_recipe_that_was_used(member, today, client_for):
    r = recipe(member)
    past, eaten, planned = add(member, today - DAY, recipe=r), add(member, today, recipe=r), add(member, today + DAY, recipe=r)
    services.record_meal(member, eaten.pk, "done")
    c = client_for(member)
    data = {"title": "Bean soup", "servings": 4, "ingredients": "300 g beans", "instructions": "New way."}
    assert c.post(reverse("nutrition:recipe_edit", args=[r.pk]), data).status_code == 302
    for e, old in ((past, True), (eaten, True), (planned, False)):
        page = body(c.get(reverse("nutrition:meal", args=[e.pk])))
        assert ("Simmer for 20 minutes." in page) == old and ("New way." in page) != old
    planned.refresh_from_db()
    assert planned.title == "Bean soup" and on(today).title == "Lentil soup"
    wellness.record(member, eaten.pk, "planned")  # undone today: planned again, so it follows the recipe
    assert services.recipe_of(on(today), today)["title"] == "Bean soup"
    change(member, on(today - DAY), note="late")
    assert services.recipe_of(on(today - DAY), today)["title"] == "Lentil soup"
    c.post(reverse("nutrition:recipe_delete", args=[r.pk]))
    assert services.recipe_of(on(today + DAY), today)["title"] == "Bean soup"
    assert services.recipe_of(on(today - DAY), today)["title"] == "Lentil soup"


def test_a_repeat_keeps_working_after_its_recipe_is_deleted(member, today):
    r = recipe(member)
    add(member, today, every=7, recipe=r)
    services.delete_recipe(member, r)
    services.ensure(member, today + 77 * DAY)
    assert services.recipe_of(on(today + 77 * DAY), today)["instructions"] == "Simmer for 20 minutes."
    change(member, on(today), title="Pizza")
    assert services.recipe_of(on(today), today) is None


def test_choosing_another_recipe_brings_its_name(member, today, client_for):
    e = add(member, today, recipe=recipe(member))
    other = recipe(member, title="Curry")
    c = client_for(member)
    url = reverse("nutrition:edit", args=[e.pk])
    c.post(url, form(today, recipe=other.pk, status="planned"))
    assert on(today).title == "Curry"
    c.post(url, form(today, title="Friday curry", recipe=other.pk, status="planned"))
    assert on(today).title == "Friday curry"


def test_recipe_text_is_escaped_and_limited(member, client_for):
    c = client_for(member)
    data = {"title": "<b>x</b>", "servings": 1, "ingredients": "<script>1</script>", "instructions": "<img src=x>"}
    page = body(c.post(reverse("nutrition:recipe_add"), data, follow=True))
    assert "<script>1" not in page and "<img src=x>" not in page and "&lt;b&gt;x" in page
    assert "Keep it under" in body(c.post(reverse("nutrition:recipe_add"), {**data, "instructions": "x" * 8001}))
    assert c.post(reverse("nutrition:recipe_add"), {**data, "servings": 0}).status_code == 200
    assert Recipe.objects.count() == 1


# ---- food preferences ------------------------------------------------------------------------------------------------------------------

def test_preferences_are_opt_in_warn_and_disappear(member, today, client_for):
    c = client_for(member)
    url = reverse("nutrition:preferences")
    assert 'name="avoid"' not in body(c.get(url))
    c.post(url, {"avoid": "peanuts"})  # not opted in
    assert not FoodPreferences.objects.exists()
    c.post(url, {"action": "start"})
    c.post(url, {"avoid": "Peanuts, celery", "likes": "Vegetarian"})
    r = recipe(member, title="Satay", ingredients="2 tbsp peanut butter")
    e = add(member, today, title="Satay", recipe=r)
    for name, args in (("today", []), ("nutrition:week", []), ("nutrition:meal", [e.pk]), ("nutrition:recipe", [r.pk])):
        assert "Mentions Peanuts, which you avoid" in body(c.get(reverse(name, args=args)))
    page = body(c.get(reverse("nutrition:add")))
    assert "Satay (mentions Peanuts)" in page and "Vegetarian" in page
    c.post(url, {"action": "stop"})
    assert not FoodPreferences.objects.exists() and "Mentions" not in body(c.get(reverse("today")))


# ---- shopping list -----------------------------------------------------------------------------------------------------------------------

def amounts(user):
    return {i.name: ingredients.show(i.amount, i.group) for i in ShoppingItem.objects.filter(list__user=user)}


def test_list_merges_only_what_adds_up_and_scales(member, today):
    a = recipe(member, title="A", servings=2, ingredients="200 g rice\n1 onion\n1 tbsp oil\n1 cup milk\nsalt")
    b = recipe(member, title="B", servings=1, ingredients="1 kg Rice\n2 onions\n1 tsp oil\n100 ml milk\n1 can beans")
    add(member, today, recipe=a, cook_for=3)
    add(member, today + DAY, recipe=b)
    add(member, today + DAY, recipe=b, cook_for=0)  # leftovers
    add(member, today + 2 * DAY, recipe=b)  # outside the range
    skipped = add(member, today, recipe=b)
    services.record_meal(member, skipped.pk, "skipped")
    services.record_meal(member, add(member, today, recipe=b).pk, "done", "Toast")
    services.make_list(member, today, today + DAY)
    found = sorted((i.key, i.group, i.amount) for i in ShoppingItem.objects.all())
    assert found == [("bean", "can", 1), ("milk", "cup", Decimal("1.5")), ("milk", "ml", 100), ("oil", "tsp", Decimal("5.5")),
                     ("onion", "", Decimal("3.5")), ("rice", "g", 1300), ("salt", "none", None)]


def test_updating_keeps_ticks_and_own_items_and_shows_what_is_still_needed(member, today, client_for):
    r = recipe(member)
    c = client_for(member)
    add(member, today, recipe=r)
    url = reverse("nutrition:shopping")
    span = {"start": today.isoformat(), "end": (today + 6 * DAY).isoformat()}
    c.post(url, span)
    c.post(reverse("nutrition:item_add"), {"item": "2 packs napkins"})
    items = {i.key: i for i in ShoppingItem.objects.all()}
    for key, state in (("red lentil", "bought"), ("salt", "have"), ("napkin", "bought")):
        c.post(reverse("nutrition:item", args=[items[key].pk]), {"state": state})
    c.post(url, span)
    states = dict(ShoppingItem.objects.values_list("key", "state"))
    assert states == {"red lentil": "bought", "onion": "need", "salt": "have", "napkin": "bought"}
    extra = add(member, today + DAY, recipe=r)
    assert "Your meals changed" in body(c.get(url))
    c.post(url, span)
    page = body(c.get(url))
    assert "400 g · you have 200 g of it" in page and "Your meals changed" not in page
    states = dict(ShoppingItem.objects.values_list("key", "state"))
    assert states == {"red lentil": "need", "onion": "need", "salt": "have", "napkin": "bought"}
    services.delete_meal(member, extra.pk)
    c.post(url, span)
    assert ShoppingItem.objects.get(key="red lentil").state == "bought"
    DayEntry.objects.all().delete()
    c.post(url, span)
    assert list(ShoppingItem.objects.values_list("key", "state")) == [("napkin", "bought")]


def test_moving_the_range_forward_uses_up_what_was_eaten(member, today):
    r = recipe(member, ingredients="100 g rice")
    first = add(member, today, recipe=r)
    add(member, today + DAY, recipe=r)
    rice = services.make_list(member, today, today + DAY).items.get()
    services.set_item(member, rice, "bought")
    services.record_meal(member, first.pk, "done")
    add(member, today + 2 * DAY, recipe=r)
    rice = services.make_list(member, today + DAY, today + 2 * DAY).items.get()
    assert (rice.state, rice.amount, rice.covered) == ("need", 200, 100)
    services.set_item(member, rice, "bought")
    add(member, today + 9 * DAY, recipe=r)
    rice = services.make_list(member, today + 9 * DAY, today + 9 * DAY).items.get()  # another week starts fresh
    assert (rice.state, rice.covered) == ("need", None)


def test_a_new_list_leaves_out_what_was_already_eaten(member, today):
    r = recipe(member, ingredients="100 g rice")
    early, second = add(member, today, recipe=r), add(member, today, recipe=r)
    add(member, today + DAY, recipe=r)
    services.record_meal(member, early.pk, "done")
    rice = services.make_list(member, today, today + DAY).items.get()
    assert rice.amount == 200
    services.set_item(member, rice, "bought")
    services.record_meal(member, second.pk, "done")  # eaten after shopping: what was bought still adds up
    assert not services.out_of_date(ShoppingList.objects.get())
    rice = services.make_list(member, today, today + DAY).items.get()
    assert (rice.amount, rice.state) == (200, "bought")
    services.record_meal(member, early.pk, "planned")
    assert services.make_list(member, today, today + DAY).items.get().amount == 300


def test_a_moved_item_stays_in_its_category(member, today, client_for):
    recipe(member)
    c = client_for(member)
    c.post(reverse("nutrition:item_add"), {"item": "3 Zorblax"})
    c.post(reverse("nutrition:item_add"), {"item": " "})
    i = ShoppingItem.objects.get()
    c.post(reverse("nutrition:item", args=[i.pk]), {"category": "produce"})
    c.post(reverse("nutrition:item", args=[i.pk]), {"remove": "1"})
    c.post(reverse("nutrition:item_add"), {"item": "1 zorblax"})
    [(code, _label, _items)] = services.shopping_rows(ShoppingList.objects.get())
    assert code == "produce" and ItemCategory.objects.count() == 1
    assert c.post(reverse("nutrition:item", args=[ShoppingItem.objects.get().pk]), {"category": "x"}).status_code == 400


@pytest.mark.parametrize("start, end, why", [(3, 0, "before the first"), (0, 31, "at most 31"), (0, 400, "at most 31")])
def test_bad_ranges_are_explained(member, today, client_for, start, end, why):
    r = client_for(member).post(reverse("nutrition:shopping"), {"start": (today + start * DAY).isoformat(), "end": (today + end * DAY).isoformat()})
    assert why in body(r) and not ShoppingList.objects.exists()


# ---- workouts and the member's own data ----------------------------------------------------------------------------------------------------

def test_planning_meals_never_touches_workouts(member, today):
    before = list(ScheduledSession.objects.values())
    change(member, add(member, today, every=1), every=7, later=True)
    services.copy_week(member, today - dt.timedelta(days=today.weekday()), today + 7 * DAY)
    assert list(ScheduledSession.objects.values()) == before


def test_export_and_delete_while_off(member, today, client_for):
    FoodPreferences.objects.create(user=member, avoid="celery")
    add(member, today, every=7, recipe=recipe(member), amount=Decimal("1.5"), time=dt.time(18))
    services.make_list(member, today, today)
    wellness.set_enabled(member, [])
    c = client_for(member)
    everything = json.loads(c.get(reverse("data:export") + "?format=json&include=wellness").content)["wellness"]
    data = everything["nutrition"]
    assert data["recipes"][0]["title"] == "Lentil soup" and everything["entries"][0]["meal"]["amount"] == "1.50"
    assert data["food_preferences"]["avoid"] == "celery" and len(data["shopping_list"]["items"]) == 3 and data["repeats"][0]["time"] == "18:00:00"
    DayEntry.objects.all().delete()
    assert "Nutrition and meal planning" in body(c.get(reverse("data:home")))  # recipes alone still count
    c.post(reverse("features_delete"), {"modules": ["nutrition"], "confirm": "delete"})
    assert not any(m.objects.exists() for m in (Recipe, MealRepeat, Meal, FoodPreferences, ShoppingList, ShoppingItem, ItemCategory, DayEntry))


def test_deleting_the_account_deletes_it_all(member, today):
    from accounts.views import delete_user
    add(member, today, every=7, recipe=recipe(member))
    services.make_list(member, today, today)
    delete_user(member)
    assert not any(m.objects.exists() for m in (Recipe, MealRepeat, Meal, ShoppingItem))


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("closing", ["off", "delete"])
def test_turning_off_or_deleting_waits_for_a_write_and_wins(closing):
    """A real second connection: the write holds the module's setting until it commits, then the other side goes through."""
    u = make_user(onboarded_at=timezone.now())
    wellness.set_enabled(u, ["nutrition"])
    day, done = u.profile.today(), threading.Event()

    def close():
        try:
            wellness.set_enabled(u, []) if closing == "off" else wellness.delete_entries(u, "nutrition")
        finally:
            connection.close()
            done.set()
    other = threading.Thread(target=close)
    with transaction.atomic():
        add(u, day, every=1)
        other.start()
        assert not done.wait(0.5)
    other.join(10)
    assert done.is_set()
    if closing == "off":
        with pytest.raises(wellness.ModuleOff):
            add(u, day)
        assert DayEntry.objects.filter(date=day).count() == 1
    else:
        assert not DayEntry.objects.exists() and not MealRepeat.objects.exists()
