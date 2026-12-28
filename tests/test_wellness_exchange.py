"""Export and import of the optional features (#27): round trips, what an import may touch, and what is refused. Synthetic data only."""
import copy
import datetime as dt
import json
from decimal import Decimal
from unittest import mock

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from conftest import make_user
from measurements import services as measurements
from measurements.models import Cadence, CustomMeasure, DisplayUnits, Reading
from nutrition import services as nutrition
from nutrition.models import Meal, MealRepeat, Recipe
from supplements import services as supplements
from supplements.models import Dose, Supplement
from training import planner
from training.exchange import build_export
from training.models import ImportAudit, ScheduledSession
from wellness import exchange, services
from wellness.models import DayEntry, ModuleSetting
from wellness.modules import CODES

pytestmark = pytest.mark.django_db
DAY = dt.timedelta(days=1)
MODULES = {"nutrition", "supplements", "measurements"}
SOUP = {"title": "Lentil soup", "servings": 4, "minutes": 35, "ingredients": "300 g red lentils\n2 carrots", "instructions": "Simmer."}
PILL = {"name": "Sample D", "form": "capsule", "strength": Decimal("25"), "strength_unit": "mcg", "quantity": Decimal("2"), "instructions": "With food",
        "notes": "Blue box", "repeat": "daily", "weekdays": [], "every": None, "end_date": None, "slots": ["08:00", "dinner"], "stock": Decimal("60")}


def member(email="full@example.com", on=CODES):
    u = make_user(email, onboarded_at=timezone.now())
    planner.start_plan(u, u.profile.today())
    services.set_enabled(u, on)
    return u


@pytest.fixture
def today(catalog):
    """Noon, so that nothing here depends on the time of day the tests run."""
    noon = timezone.now().replace(hour=12, minute=0, second=0, microsecond=0)
    with mock.patch("django.utils.timezone.now", return_value=noon):
        yield noon.date()


@pytest.fixture
def full(today):
    """A member with something of every kind, recorded and planned."""
    u = member()
    soup = nutrition.save_recipe(u, None, SOUP)
    gone = nutrition.save_recipe(u, None, {**SOUP, "title": "Old stew"})
    base = {"time": dt.time(18, 30), "note": "", "label": "Dinner", "unit": "servings", "amount": Decimal("1.5"), "cook_for": 4, "adaptation": "Mild"}
    nutrition.add_meal(u, {**base, "title": "Lentil soup", "date": today, "recipe": soup}, every=7)
    stew = nutrition.add_meal(u, {**base, "title": "Old stew", "date": today - 3 * DAY, "recipe": gone, "note": "Good"})
    nutrition.record_meal(u, stew.pk, "done", instead="Toast")
    nutrition.delete_recipe(u, gone)
    services.add(u, "nutrition", title="Apple", date=today + DAY)
    services.add(u, "nutrition", title="Forgotten", date=today - 5 * DAY)
    nutrition.set_preferences(u)
    nutrition.set_preferences(u, avoid="celery", likes="soups")
    pill = supplements.create(u, "7b0c8c0e-0000-4000-8000-000000000001", {**PILL, "start_date": today - 9 * DAY})
    services.record(u, DayEntry.objects.get(dose__supplement=pill, date=today, dose__slot="08:00").pk, "done")
    waist = {"metric": "waist", "custom": None, "value": Decimal("91.5"), "value2": None, "unit": "cm", "reported_range": "", "fasting": ""}
    common = {"date": today - DAY, "time": dt.time(7), "source": "tape", "note": ""}
    measurements.save_new(u, [waist], common)
    grip = measurements.add_custom(u, "Grip", "kg", False)
    measurements.save_new(u, [{**waist, "metric": "", "custom": grip, "value": Decimal("40"), "unit": "kg"}], common)
    measurements.save_new(u, [{**waist, "metric": "blood_pressure", "value": Decimal("121"), "value2": Decimal("79"), "unit": "mmHg", "reported_range": "< 130"}], common)
    measurements.save_new(u, [{**waist, "metric": "glucose", "value": Decimal("5.5"), "unit": "mmol/L", "fasting": "no"}], common)
    measurements.save_cadence(u, Cadence(title="Tape day", group="body", every=2, unit="weeks", start=today - 14 * DAY))
    services.record(u, DayEntry.objects.get(module="measurements", date=today).pk, "skipped")
    measurements.set_display_unit(u, "length", "in")
    services.add(u, "photos", title="Front", date=today)
    return u


def exported(u, parts=MODULES):
    return json.loads(json.dumps(build_export(u, set(parts))))


def comparable(data):
    """An export without ids and times of export, so two accounts can be compared."""
    w = copy.deepcopy(data["wellness"])
    for e in w["entries"]:
        e["origin"] = e["status"] == "planned" and e["origin"] != "manual"  # what is recorded no longer belongs to a schedule
        for k, ids in (("meal", ("recipe", "repeat")), ("supplement", ("product",))):
            for i in ids if k in e else ():
                e[k][i] = e[k][i] is not None
    for row in w["nutrition"]["recipes"] + w["nutrition"]["repeats"] + w["supplements"]:
        row.pop("id")
    for row in w["nutrition"]["repeats"]:
        row["recipe"] = row["recipe"] is not None
    w.pop("modules")
    w["entries"].sort(key=lambda e: json.dumps(e, sort_keys=True))
    return w


def upload(c, doc):
    raw = doc if isinstance(doc, bytes) else json.dumps(doc).encode()
    return c.post(reverse("data:import_upload"), {"file": SimpleUploadedFile("file.json", raw, content_type="application/json")})


def apply(c, location, sections=("nutrition", "supplements", "measurements")):
    page = c.get(location)
    assert page.status_code == 200
    return c.post(location + "apply/", {"sections": list(sections), "digest": page.context["result"].digest})


def revision(**kw):
    return {"schema_version": exchange.SCHEMA, **kw}


def entry(title="Baked potatoes", module="nutrition", **kw):
    return {"module": module, "title": title, "status": "planned", **kw}


def state(u):
    """Everything stored for the optional features and workouts, to show that nothing changed."""
    models = (DayEntry, Meal, Recipe, MealRepeat, Supplement, Dose, Reading, CustomMeasure, Cadence, DisplayUnits, ModuleSetting, ScheduledSession)
    return [list(m.objects.order_by("pk").values()) for m in models]


# ---- export ---------------------------------------------------------------------------------------------------------------

def test_each_part_is_exported_alone_and_none_by_default(full, client_for):
    c = client_for(full)
    page = c.get(reverse("data:home")).content.decode()
    for part in (*MODULES, "photos"):
        assert f'value="{part}" ' in page and f'value="{part}" checked' not in page
    url = reverse("data:export") + "?format=json&include="
    assert "wellness" not in c.get(url + "profile").json()
    words = {"nutrition": "Lentil soup", "supplements": "Sample D", "measurements": "Tape day", "photos": "Front"}
    for part, word in words.items():
        r = c.get(url + part).json()
        text = json.dumps(r["wellness"])
        assert word in text and not any(w in text for p, w in words.items() if p != part)
        assert {e["module"] for e in r["wellness"]["entries"]} <= {part} and [m["module"] for m in r["wellness"]["modules"]] == [part]
    everything = json.dumps(c.get(url + "wellness").json())  # the one switch these parts replaced still works
    assert all(w in everything for w in words.values())


def test_a_member_who_uses_nothing_sees_no_new_choices(planned_user, client_for):
    page = client_for(planned_user).get(reverse("data:home")).content.decode()
    assert "Import a plan revision" in page and "optional features" not in page.lower() and "Supplements" not in page


# ---- round trip --------------------------------------------------------------------------------------------------------------

def test_an_export_restores_into_another_account(full, today, client_for):
    data = exported(full)
    other = member("other@example.com")
    c = client_for(other)
    r = upload(c, data)
    assert r.status_code == 302 and not DayEntry.objects.filter(user=other).exists()  # nothing before the approval
    apply(c, r["Location"])
    ours, theirs = comparable(data), comparable(exported(other))
    passed = [e for e in ours["entries"] if e["title"] == "Forgotten"]
    assert len(passed) == 1  # a planned day that passed is left out; so is the rest of a day of a schedule it writes itself
    ours["entries"].remove(passed[0])
    for w in (ours, theirs):  # a schedule in a file is planned from today, and from tomorrow once today is partly recorded
        w["entries"] = [e for e in w["entries"] if e["status"] != "planned" or e["date"] > today.isoformat()]
        w["nutrition"].pop("shopping_list")
    assert theirs == ours
    dose = Dose.objects.get(entry__user=other, entry__status="done")
    assert dose.supplement.user == other and dose.taken == 2 and supplements.stock_left(dose.supplement)["value"] == 58
    assert not DayEntry.objects.filter(user=other, date=today, module="supplements", status="planned").exists()
    assert DayEntry.objects.filter(user=other, module="measurements", date=today).count() == 1
    assert Meal.objects.get(entry__user=other, instead="Toast").kept_recipe["title"] == "Old stew"


def test_importing_your_own_export_or_the_same_file_twice_adds_nothing(full, client_for):
    c, before = client_for(full), None
    location = upload(c, exported(full))["Location"]
    before = state(full)
    page = c.get(location)
    assert not any(s.rows for s in page.context["result"].sections) and not page.context["can_apply"]
    apply(c, location)
    assert state(full) == before

    other = member("other@example.com")
    c = client_for(other)
    location = upload(c, exported(full))["Location"]
    apply(c, location)
    before = state(other)
    c.post(location + "apply/", {"sections": list(MODULES), "digest": "x"})  # a second tap on Import
    assert state(other) == before
    again = upload(c, exported(full))["Location"]
    assert not any(s.rows for s in c.get(again).context["result"].sections)
    apply(c, again)
    assert state(other) == before


def test_the_published_example_is_valid(today, client_for, client):
    u = member()
    c = client_for(u)
    doc = client.get(reverse("data:optional_schema")).json()
    assert doc["schema_version"] == exchange.SCHEMA and doc["example"]["wellness"]
    apply(c, upload(c, exchange.example(today))["Location"])
    assert MealRepeat.objects.get().recipe.title == "Lentil soup" and Supplement.objects.get().slots == ["breakfast"]
    assert Cadence.objects.exists() and DayEntry.objects.filter(title="Baked potatoes and salad").exists()


# ---- what an import may touch ----------------------------------------------------------------------------------------------------

def test_what_is_recorded_always_wins(full, today, client_for):
    c = client_for(full)
    stew = DayEntry.objects.get(title="Old stew")
    doc = revision(wellness={"entries": [entry("Old stew", date=stew.date.isoformat(), time="18:30", status="skipped")]})
    before = state(full)
    location = upload(c, doc)["Location"]
    assert "recorded differently" in c.get(location).content.decode()
    apply(c, location)
    assert state(full) == before


def test_replacing_planned_meals_leaves_recorded_and_past_ones(full, today, client_for):
    c = client_for(full)
    eaten = services.add(full, "nutrition", title="Porridge", date=today)
    services.record(full, eaten.pk, "done")
    workouts = list(ScheduledSession.objects.values())
    days = {"from": today.isoformat(), "to": (today + 6 * DAY).isoformat()}
    doc = revision(replace_planned_meals=days, wellness={"entries": [entry(date=today.isoformat()), entry("Apple", date=(today + DAY).isoformat())]})
    location = upload(c, doc)["Location"]
    [s] = c.get(location).context["result"].sections
    assert [(r["kind"], r["what"].split(": ")[1]) for r in s.rows] == [("added", "Baked potatoes"), ("removed", "Lentil soup")]
    apply(c, location)
    week = DayEntry.objects.filter(user=full, module="nutrition", date__range=(today, today + 6 * DAY)).order_by("date", "title")
    assert [(e.title, e.status) for e in week] == [("Baked potatoes", "planned"), ("Porridge", "done"), ("Apple", "planned")]
    assert DayEntry.objects.filter(user=full, title="Lentil soup", date=today + 7 * DAY).exists()  # the repeat goes on after those days
    assert DayEntry.objects.get(title="Old stew").status == "done" and list(ScheduledSession.objects.values()) == workouts


def test_an_existing_supplement_only_changes_its_times(full, today, client_for):
    c = client_for(full)
    row = exported(full)["wellness"]["supplements"][0]
    for change in ({"quantity": "3"}, {"times": ["08:00", "12:00", "dinner"]}, {"strength": "50"}, {"repeat": "interval", "every_days": 2}):
        location = upload(c, revision(wellness={"supplements": [{**row, **change}]}))["Location"]
        page = c.get(location)
        assert "stays as it is" in page.content.decode() and not page.context["can_apply"]
    recorded = list(Dose.objects.exclude(entry__status="planned").values())
    location = upload(c, revision(wellness={"supplements": [{**row, "times": ["breakfast", "dinner"]}]}))["Location"]
    [s] = c.get(location).context["result"].sections
    assert s.rows == [{"kind": "changed", "what": "Sample D", "before": "08:00, With dinner", "after": "With breakfast, With dinner",
                       "more": [("Strength", "25 mcg per capsule"), ("Amount", "2 capsules"), ("Directions", "With food"), ("Notes", "Blue box")]}]
    apply(c, location)
    x = Supplement.objects.get()
    assert x.slots == ["breakfast", "dinner"] and x.quantity == 2 and x.notes == "Blue box" and x.stock == 60
    assert list(Dose.objects.exclude(entry__status="planned").values()) == recorded
    assert set(Dose.objects.filter(entry__date=today + DAY).values_list("slot", flat=True)) == {"breakfast", "dinner"}
    # an older export is a copy to restore from, not a wish to change the schedule back
    location = upload(c, {**exported(full), "wellness": {"supplements": [row]}})["Location"]
    assert not c.get(location).context["can_apply"]


def test_a_feature_that_is_off_is_not_imported_or_turned_on(full, client_for):
    other = member("other@example.com", on=["nutrition"])
    c = client_for(other)
    location = upload(c, exported(full))["Location"]
    assert "This feature is off" in c.get(location).content.decode()
    apply(c, location)
    assert services.enabled(other) == ["nutrition"] and Recipe.objects.filter(user=other).exists()
    assert not Supplement.objects.filter(user=other).exists() and not Reading.objects.filter(user=other).exists()


def test_only_the_ticked_parts_are_imported(full, client_for):
    other = member("other@example.com")
    c = client_for(other)
    location = upload(c, exported(full))["Location"]
    c.post(location + "apply/", {"digest": c.get(location).context["result"].digest})  # nothing ticked
    assert ImportAudit.objects.get().status == "previewed"
    apply(c, location, ["measurements"])
    assert Reading.objects.filter(user=other).count() == 4 and not Recipe.objects.filter(user=other).exists()
    audit = ImportAudit.objects.get()
    assert audit.status == "applied" and audit.payload == {} and audit.summary["measurements"]["added"] >= 5 and list(audit.summary) == ["measurements"]
    assert "Body measurements and health screenings: " in c.get(reverse("data:home")).content.decode()


def test_something_that_changed_after_the_preview_is_shown_again_first(full, client_for):
    other = member("other@example.com")
    c = client_for(other)
    location = upload(c, exported(full))["Location"]
    digest = c.get(location).context["result"].digest
    nutrition.save_recipe(other, None, SOUP)
    before = state(other)
    r = c.post(location + "apply/", {"sections": ["nutrition"], "digest": digest}, follow=True)
    assert "Something changed since this preview" in r.content.decode() and state(other) == before


def test_a_failure_halfway_writes_nothing(full, client_for):
    other = member("other@example.com")
    c = client_for(other)
    location = upload(c, exported(full))["Location"]
    before = state(other)
    c.raise_request_exception = False
    with mock.patch.object(measurements, "restore_readings", side_effect=RuntimeError):
        assert apply(c, location).status_code == 500
    assert state(other) == before and ImportAudit.objects.get().status == "previewed"


def test_ids_in_a_file_never_reach_another_members_rows(full, today, client_for):
    other = member("other@example.com")
    c = client_for(other)
    theirs = Recipe.objects.get(user=full)
    r = upload(c, revision(wellness={"entries": [entry(date=today.isoformat(), meal={"recipe": theirs.pk})]}))
    assert "isn&#x27;t in this file" in r.content.decode()
    location = upload(c, exported(full))["Location"]
    assert client_for(full).post(location + "apply/", {"sections": ["nutrition"]}).status_code == 404
    assert client_for(full).get(location).status_code == 404
    apply(c, location)
    assert not Meal.objects.filter(entry__user=other, recipe__user=full).exists()
    assert not Dose.objects.filter(entry__user=other, supplement__user=full).exists()


# ---- equipment and goals ------------------------------------------------------------------------------------------------------------

def test_equipment_and_goals_go_through_the_settings_preview(planned_user, client_for):
    c, versions = client_for(planned_user), planner.latest_version(planned_user).number
    services.set_enabled(planned_user, ["strength"])
    gear = {"unit": "kg", "bench": True, "pairs": [], "singles": [8, 12.5], "kettlebells": []}
    doc = revision(equipment=["low_bar"], goals={"pullups": 9}, full_body={"weights": gear})
    r = apply(c, upload(c, doc)["Location"], ["settings"])
    assert r["Location"] == reverse("settings_review")
    planned_user.profile.refresh_from_db()
    assert planned_user.profile.goal_pullups == 12 and planner.latest_version(planned_user).number == versions
    assert c.get(r["Location"]).status_code == 200
    c.post(reverse("settings_review_decide"), {"decision": "apply"})
    planned_user.profile.refresh_from_db()
    p = planned_user.profile
    assert (p.goal_pullups, p.equipment, p.strength_gear) == (9, ["low_bar"], gear) and p.training_focus == "pullups"


def test_an_exports_equipment_and_goals_are_offered_but_not_ticked(full, client_for):
    data = exported(full, {"profile", "measurements"})
    other = member("other@example.com")
    other.profile.goal_pullups = 5
    other.profile.save()
    page = client_for(other).get(upload(client_for(other), data)["Location"])
    assert [(s.code, s.chosen) for s in page.context["result"].sections] == [("measurements", True), ("settings", False)]


# ---- refused files --------------------------------------------------------------------------------------------------------------------

def one(**kw):
    return revision(wellness=kw)


PRODUCT = {"name": "Sample", "form": "tablet", "quantity": 1, "repeat": "daily", "start_date": "2027-01-04", "times": ["08:00"]}
READING = {"metric": "waist", "value": "90", "unit": "cm", "date": "2026-01-04"}


@pytest.mark.parametrize("doc, why", [
    (one(entries=[entry(date="2026-01-04", status="done")]), "done_at is needed"),
    (one(entries=[entry(date="2026-01-04", status="done", done_at="2099-01-04T08:00:00+00:00")]), "before it happens"),
    (one(entries=[entry(date="2099-01-04")]), "too far away"),
    (one(entries=[entry(date="soon")]), "Enter a valid date"),
    (one(entries=[entry(date="2026-01-04", time="25:00")]), "Enter a valid time"),
    (one(entries=[entry(date="2026-01-04", module="photos2")]), "module must be"),
    (one(entries=[entry(date="2026-01-04", user=1)]), "unknown fields: user"),
    (one(entries=[entry("x" * 81, date="2026-01-04")]), "at most 80 characters"),
    (one(entries=[entry("<img src=x>", date="2026-01-04")]), "HTML"),
    (one(entries={"a": 1}), "list of objects"),
    (one(entries=[entry(["x"], date="2026-01-04")]), "must be text or a number"),
    (one(entries=[entry(date="2026-01-04")] * 5001), "At most 5000"),
    (one(nutrition={"recipes": [{"title": "Soup", "servings": 0}]}), "greater than or equal to 1"),
    (one(nutrition={"recipes": [{"id": 1, "title": "Soup", "servings": 1}] * 2}), "used once"),
    (one(nutrition={"repeats": [{"title": "Soup", "start": "2027-01-04", "every": 3}]}), "repeats 1.every"),
    (one(nutrition=[1]), "must be an object"),
    (one(supplements=[{**PRODUCT, "quantity": 0}]), "above zero"),
    (one(supplements=[{**PRODUCT, "strength": 5}]), "both the strength and its unit"),
    (one(supplements=[{**PRODUCT, "times": ["8"]}]), "clock times"),
    (one(supplements=[{**PRODUCT, "times": [{}]}]), "clock times"),
    (one(supplements=[{**PRODUCT, "form": "bucket"}]), "supplements 1.form"),
    (one(measurements={"readings": [{**READING, "unit": "kg"}]}), "readings 1.unit"),
    (one(measurements={"readings": [{**READING, "value": "9000"}]}), "Enter a number from"),
    (one(measurements={"readings": [{**READING, "metric": "mood"}]}), "unknown metric"),
    (one(measurements={"readings": [{**READING, "diastolic": 3}]}), "only blood pressure"),
    (one(measurements={"readings": [{**READING, "date": "2099-01-04"}]}), "today or an earlier day"),
    (one(measurements={"reminders": [{"title": "x", "group": "body", "every": 0, "unit": "weeks", "start": "2027-01-04"}]}), "1 or more"),
    (one(measurements={"display_units": {"length": "miles"}}), "doesn&#x27;t use"),
    (revision(equipment=["sword"]), "use only"),
    (revision(goals={"pullups": 1000}), "from 1 to 99"),
    (revision(full_body={"weights": {"unit": "stone"}}), "kg or lb"),
    (revision(replace_planned_meals={"from": "2020-01-01", "to": "2020-01-02"}), "from today on"),
    (revision(wellness={"nutrition": {}}, extra=1), "unknown fields: extra"),
    (revision(), "nothing in this file"),
    ({"schema_version": exchange.EXPORT_SCHEMA, "sessions": []}, "Tick the optional features"),
    (b'{"schema_version": "project12.wellness.v1", "goals": {"pullups": NaN}}', "valid JSON"),
    (b'{"schema_version": "project12.wellness.v1", "goals": {"pullups": 1e999}}', "valid JSON"),
    (b'{"schema_version": "project12.wellness.v1", "rationale": "a\\u0000b"}', "can&#x27;t be saved"),
    (b"[" * 100000, "valid JSON"),
    (b"[" * 200 + b"]" * 200, "nested too deeply"),
    (b"\xff\xfe", "valid JSON"),
    (b" " * (2 * 1024 * 1024 + 1), "larger than 2 MB"),
])
def test_a_bad_file_is_explained_and_nothing_is_kept(catalog, client_for, doc, why):
    u = member()
    before = state(u)
    r = upload(client_for(u), doc)
    assert r.status_code == 400 and why in r.content.decode(), r.context["upload_errors"]
    assert state(u) == before and not ImportAudit.objects.exists()


def test_another_supplement_than_the_limit_allows_is_refused(today, client_for):
    u = member()
    rows = [{**PRODUCT, "name": f"Sample {i}", "start_date": today.isoformat()} for i in range(50)]
    c = client_for(u)
    apply(c, upload(c, one(supplements=rows))["Location"])
    assert "at most 50" in upload(c, one(supplements=[{**rows[0], "name": "One more"}])).content.decode() and Supplement.objects.count() == 50


# ---- what is kept of a file ---------------------------------------------------------------------------------------------------------------

def test_a_file_nobody_imports_is_deleted(full, client_for):
    c = client_for(full)
    upload(c, exported(full))
    upload(c, exported(full))
    assert ImportAudit.objects.count() == 1  # only the last one waits
    assert "profile" not in ImportAudit.objects.get().payload
    call_command("send_reminders")
    assert ImportAudit.objects.exists()
    ImportAudit.objects.update(created_at=timezone.now() - 2 * DAY)
    call_command("send_reminders")
    assert not ImportAudit.objects.exists()
    upload(c, exported(full))
    c.post(reverse("features_delete"), {"modules": ["supplements"], "confirm": "delete"})
    assert not ImportAudit.objects.exists()


def test_plan_revision_routes_never_take_these_files(full, client_for):
    c = client_for(full)
    token = upload(c, exported(full))["Location"].rstrip("/").split("/")[-1]
    assert c.get(reverse("data:import_preview", args=[token])).status_code == 404
    assert c.post(reverse("data:import_apply", args=[token])).status_code == 404
    assert c.get(reverse("api:import", args=[token])).status_code == 404
    assert c.post(reverse("api:import_apply", args=[token])).status_code == 404


# ---- the preview reads only, hides nothing, and is what gets written (MA's review of PR 43) -------------------------------------------------

def everything():
    from django.apps import apps
    return {m._meta.label: list(m.objects.order_by("pk").values()) for m in apps.get_models() if m._meta.app_label not in ("sessions", "contenttypes", "auth")}


def test_a_preview_writes_nothing_and_shows_repeats_that_are_not_written_yet(full, today, client_for):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    MealRepeat.objects.update(written_to=today)  # as if nobody opened the app for weeks
    DayEntry.objects.filter(title="Lentil soup", date__gt=today).delete()
    c, days = client_for(full), {"from": (today + DAY).isoformat(), "to": (today + 21 * DAY).isoformat()}
    doc = revision(replace_planned_meals=days, wellness={"entries": [entry("Lentil soup", date=(today + 14 * DAY).isoformat(), time="18:30")]})
    before = everything()
    location = upload(c, doc)["Location"]
    with CaptureQueriesContext(connection) as q:
        page = c.get(location)
    assert not [x["sql"] for x in q if x["sql"].startswith(("INSERT", "UPDATE", "DELETE"))]
    after = everything()
    after.pop("training.ImportAudit"), before.pop("training.ImportAudit")
    assert after == before
    rows = page.context["result"].sections[0].rows
    assert [(r["kind"], r["what"]) for r in rows] == [
        ("removed", f"{exchange._day(today + DAY)}: Apple"), *(("removed", f"{exchange._day(today + n * DAY)}, 18:30: Lentil soup") for n in (7, 21))]
    nutrition.ensure(full, today + 21 * DAY)  # opening another page writes those days: still the same plan
    r = c.post(location + "apply/", {"sections": ["nutrition"], "digest": page.context["result"].digest})
    assert ImportAudit.objects.get().status == "applied", r.content
    left = DayEntry.objects.filter(module="nutrition", date__gt=today, date__lte=today + 35 * DAY).order_by("date")
    assert [(e.title, (e.date - today).days) for e in left] == [("Lentil soup", 14), ("Lentil soup", 28), ("Lentil soup", 35)]
    nutrition.ensure(full, today + 60 * DAY)
    assert DayEntry.objects.filter(title="Lentil soup", date__range=(today + DAY, today + 21 * DAY)).count() == 1  # and they stay gone


def test_every_value_in_a_file_is_on_the_preview(full, client_for):
    other = member("other@example.com")
    data = exported(full)
    page = client_for(other).get(upload(client_for(other), data)["Location"]).content.decode()
    from html import unescape
    page = unescape(page)
    seen = []

    def walk(value, key=""):
        if isinstance(value, dict):
            for k, v in value.items():
                walk(v, k)
        elif isinstance(value, list):
            for v in value:
                walk(v, key)
        elif isinstance(value, str) and key in ("title", "note", "notes", "instructions", "ingredients", "label", "adaptation", "unit", "source", "reported_range", "name",
                                                "avoid", "likes", "instead") and value not in ("manual", ""):
            seen.append((key, value))
    w = data["wellness"]
    walk([w["entries"], w["nutrition"]["recipes"], w["nutrition"]["repeats"], w["nutrition"]["food_preferences"], w["supplements"], w["measurements"]["readings"]])
    assert len(seen) > 40 and {x[1] for x in seen if x[1] not in page} == {"Forgotten"}  # a day that passed, which is not imported
    for shown in ("25 mcg per capsule", "2 capsules", "With food", "Blue box", "Left in stock: 60", "Simmer.", "300 g red lentils", "Your portion: 1.5", "Mild", "Ate instead: Toast"):
        assert shown in page, shown


def test_rows_past_the_first_ones_are_on_the_page_too(full, today, client_for):
    c = client_for(full)
    doc = one(entries=[entry(f"Meal number {i}", date=(today + i % 300 * DAY).isoformat()) for i in range(exchange.SHOWN_ROWS + 9)])
    page = c.get(upload(c, doc)["Location"]).content.decode()
    assert "Show the other 9" in page and all(f"Meal number {i}<" in page for i in range(exchange.SHOWN_ROWS + 9))


@pytest.mark.parametrize("case", ["same words, another meal", "directions", "a day later"])
def test_a_late_change_that_looks_the_same_is_still_refused(full, today, client_for, case):
    c, row = client_for(full), exported(full)["wellness"]["supplements"][0]
    doc = revision(replace_planned_meals={"from": today.isoformat(), "to": (today + DAY).isoformat()},
                   wellness={"supplements": [{**row, "times": ["breakfast", "dinner"]}]})
    location = upload(c, doc)["Location"]
    result = c.get(location).context["result"]
    now = timezone.now()
    if case == "same words, another meal":
        DayEntry.objects.get(title="Apple").delete()
        services.add(full, "nutrition", title="Apple", date=today + DAY)
        assert exchange.check(full, ImportAudit.objects.get().payload).sections[0].rows == result.sections[0].rows
    elif case == "directions":
        s = Supplement.objects.get()
        supplements.change(full, s.pk, {**{f: getattr(s, f) for f in supplements.SCHEDULE_FIELDS}, "notes": "Red box", "stock": supplements.KEEP})
    else:
        now += DAY
    before = state(full)
    with mock.patch("django.utils.timezone.now", return_value=now):
        r = c.post(location + "apply/", {"sections": ["nutrition", "supplements"], "digest": result.digest}, follow=True)
    assert "Something changed since this preview" in r.content.decode() and state(full) == before and ImportAudit.objects.get().status == "previewed"


# ---- one supplement is one schedule ------------------------------------------------------------------------------------------------------------------

def product(**kw):
    return {**PRODUCT, "strength": "25", "strength_unit": "mcg", **kw}


def test_a_product_listed_twice_is_refused(today, client_for):
    u = member()
    c = client_for(u)
    for rows in ([product(), product()], [product(), product(name="sample ", times=["dinner"])], [product(), product(name="SAMPLE", quantity=2)]):
        r = upload(c, one(supplements=[{**r, "start_date": today.isoformat()} for r in rows]))
        assert r.status_code == 400 and "more than once with this strength" in r.content.decode()
    assert not Supplement.objects.exists() and not ImportAudit.objects.exists()


def test_two_strengths_are_two_products_and_a_repeat_import_adds_no_dose(today, client_for):
    u = member()
    c = client_for(u)
    start = today.isoformat()
    doc = one(supplements=[product(id="a", start_date=start), product(id="b", strength="50", start_date=start)],
              entries=[entry("Sample", "supplements", date=(today + n * DAY).isoformat(), time="08:00") for n in (0, 1, 1, 300)])  # its own schedule plans these
    location = upload(c, doc)["Location"]
    assert "a schedule already plans the same" in c.get(location).content.decode()
    apply(c, location)
    assert sorted(Supplement.objects.values_list("strength", flat=True)) == [25, 50]
    before = state(u)
    per_day = DayEntry.objects.filter(date=today + DAY).count()
    assert per_day == 2 and not DayEntry.objects.filter(date__gt=today + 100 * DAY).exists()
    for again in (doc, exported(u)):
        location = upload(c, again)["Location"]
        assert not c.get(location).context["can_apply"]
        apply(c, location)
    assert state(u) == before


def test_another_strength_is_never_merged(full, today, client_for):
    c = client_for(full)
    row = {**exported(full)["wellness"]["supplements"][0], "strength": "50"}
    taken = entry("Sample D", "supplements", date=(today - 20 * DAY).isoformat(), time="08:00", status="done", done_at=f"{today - 20 * DAY}T08:00:00+00:00",
                  supplement={"product": row["id"], "timing": "08:00", "form": "capsule", "strength": "50", "strength_unit": "mcg", "planned_quantity": "1", "taken_quantity": "1"})
    location = upload(c, one(supplements=[row], entries=[taken]))["Location"]
    assert "in another strength" in c.get(location).content.decode()
    apply(c, location)
    dose = Dose.objects.get(entry__date=today - 20 * DAY)
    assert Supplement.objects.count() == 1 and dose.supplement is None and dose.strength == 50


def test_one_that_is_tracked_twice_is_left_alone_and_still_round_trips(full, today, client_for):
    first = Supplement.objects.get()
    data = {f: getattr(first, f) for f in supplements.SCHEDULE_FIELDS}
    supplements.create(full, "7b0c8c0e-0000-4000-8000-000000000003", {**data, "slots": ["bedtime"], "notes": "", "stock": None})
    c, before = client_for(full), state(full)
    rows = exported(full)["wellness"]["supplements"]
    location = upload(c, exported(full))["Location"]
    assert not c.get(location).context["can_apply"]
    location = upload(c, one(supplements=[{**rows[0], "times": ["lunch"]}]))["Location"]
    page = c.get(location)
    assert "more than once, so the file" in page.content.decode() and not page.context["can_apply"]
    assert state(full) == before


def test_the_limit_counts_every_product(full, client_for, monkeypatch):
    first = Supplement.objects.get()
    for n in range(3, 6):  # the same name four times
        supplements.create(full, f"7b0c8c0e-0000-4000-8000-00000000000{n}", {**{f: getattr(first, f) for f in supplements.SCHEDULE_FIELDS}, "notes": "", "stock": None})
    monkeypatch.setattr(supplements, "MAX_SUPPLEMENTS", 5)
    c = client_for(full)
    assert upload(c, one(supplements=[product(name="New")])).status_code == 302
    r = upload(c, one(supplements=[product(name="New"), product(name="Newer")]))
    assert "at most 5, and has 4" in r.content.decode()


def test_recipes_repeats_and_reminders_listed_twice_are_added_once(today, client_for):
    u = member()
    repeat = {"title": "Lentil soup", "start": today.isoformat(), "every": 7, "time": "18:30"}
    tape = {"title": "Tape day", "group": "body", "every": 2, "unit": "weeks", "start": today.isoformat()}
    doc = one(nutrition={"recipes": [{**SOUP, "id": 1}, {**SOUP, "id": 2}], "repeats": [{**repeat, "recipe": 1}, {**repeat, "recipe": 2}]},
              measurements={"reminders": [tape, tape]})
    apply(client_for(u), upload(client_for(u), doc)["Location"])
    assert (Recipe.objects.count(), MealRepeat.objects.count(), Cadence.objects.count()) == (1, 1, 1)
    assert DayEntry.objects.filter(date=today).count() == 2
