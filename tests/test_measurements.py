"""Body measurements, screening results and their reminders (#28). Synthetic data only."""
import datetime as dt
import json
import re
from decimal import Decimal as D

import pytest
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from conftest import make_user
from health import services as health
from health.models import Device, HealthPreferences, HealthSample
from measurements import catalog, services
from measurements.models import Cadence, CustomMeasure, DisplayUnits, Reading
from training.models import ScheduledSession
from wellness import services as wellness
from wellness.models import DayEntry

pytestmark = pytest.mark.django_db


@pytest.fixture
def member(planned_user):
    wellness.set_enabled(planned_user, ["measurements"])
    return planned_user


@pytest.fixture
def c(member, client_for):
    return client_for(member)


def body(response):
    return response.content.decode()


def day(user, ago=0):
    return user.profile.today() - dt.timedelta(days=ago)


def reading(user, metric="waist", value="90", unit="cm", ago=0, **kw):
    return Reading.objects.create(**{"user": user, "metric": metric, "value": D(value), "unit": unit, "date": day(user, ago), **kw})


def series(code):
    return services.Series(metric=catalog.BY_CODE[code])


def synced(user, kg, ago=0, source="com.scale", rid=None):
    start = timezone.now() - dt.timedelta(days=ago)
    return HealthSample.objects.create(user=user, kind="weight", external_id=rid or f"{source}-{ago}-{kg}", source=source, start=start,
                                       value=round(kg * 1000), local_date=start.astimezone(user.profile.tz).date())


def add(c, group, user, **data):
    units = {"body": {m.code: m.units[0] for m in catalog.METRICS if m.group == "body"}, "blood-pressure": {"blood_pressure": "mmHg"},
             "cholesterol": {m.code: "mmol/L" for m in catalog.METRICS if m.group == "cholesterol"}, "glucose": {"glucose": "mmol/L"},
             "hba1c": {"hba1c": "mmol/mol"}}[group]
    return c.post(reverse("measurements:add", args=[group]) + data.pop("query", ""),
                  {"date": day(user).isoformat(), **{f"{k}_unit": u for k, u in units.items()}, **data})


# ---- entering, comparing, correcting ---------------------------------------------------------------------------------

def test_baseline_and_follow_up_are_compared(member, c):
    add(c, "body", member, weight="84", waist="96.5", date=day(member, 30).isoformat(), time="07:30", source="home scale")
    assert Reading.objects.count() == 2  # what was left empty is not stored
    add(c, "body", member, waist="94")
    page = body(c.get(reverse("measurements:series", args=["waist"])))
    assert "96.5" in page and "−2.5" in page and "Entered by you, home scale" in page and "<polyline" in page
    home = body(c.get(reverse("measurements:home")))
    assert "before: 96.5" in home and "Hips" in home.split("No value yet")[1]


def test_sending_a_form_twice_stores_it_once(member, c):
    for _ in range(2):
        add(c, "body", member, waist="94")
    assert Reading.objects.count() == 1
    add(c, "body", member, waist="94", time="00:00")
    assert Reading.objects.count() == 2


def test_correct_and_delete_a_value(member, c):
    r = reading(member, value="940", note="typo", ago=3)
    url = reverse("measurements:edit", args=[r.pk])
    assert 'value="940"' in body(c.get(url)) and "Correct Waist" in body(c.get(url))
    c.post(url, {"waist": "37", "waist_unit": "in", "date": day(member, 2).isoformat(), "time": "08:05", "note": ""})
    r.refresh_from_db()
    assert (r.value, r.unit, r.date, r.time, r.note) == (37, "in", day(member, 2), dt.time(8, 5), "")
    assert c.get(reverse("measurements:delete", args=[r.pk])).status_code == 405
    c.post(reverse("measurements:delete", args=[r.pk]))
    assert not Reading.objects.exists()


@pytest.mark.parametrize("bad", [
    {"waist": "abc"}, {"waist": "9"}, {"waist": "0"}, {"waist": "-90"}, {"waist": "NaN"}, {"waist": "1e400"}, {"waist": "90.1234"}, {},
    {"waist": "90", "waist_unit": "kg"}, {"waist": "90", "waist_unit": ""}, {"waist": "90", "waist_unit": "in", "weight": "9999"},
    {"waist": "90", "date": ""}, {"waist": "90", "date": "2999-01-01"}, {"waist": "90", "date": "1800-01-01"},
    {"waist": "90", "time": "25:00"}, {"waist": "90", "source": "x" * 81}])
def test_invalid_values_units_and_dates_store_nothing(member, c, bad):
    r = add(c, "body", member, **bad)
    assert r.status_code == 200 and 'role="alert"' in body(r)
    assert not Reading.objects.exists()


def test_unknown_forms_and_series_are_not_found(member, c):
    assert c.get(reverse("measurements:add", args=["mood"])).status_code == 404
    assert c.get(reverse("measurements:series", args=["mood"])).status_code == 404


# ---- units -------------------------------------------------------------------------------------------------------------

def test_switching_units_never_changes_what_was_entered(member, c):
    r = reading(member, "weight", "181.7", "lb")
    assert "181.7" in body(c.get(reverse("measurements:series", args=["weight"])))  # shown in the unit last entered
    c.post(reverse("measurements:units"), {"metric": "weight", "unit": "kg"})
    page = body(c.get(reverse("measurements:series", args=["weight"])))
    assert "82.4" in page and "recorded as 181.7 lb" in page
    before = (r.value, r.unit, r.updated_at)
    r.refresh_from_db()
    assert (r.value, r.unit, r.updated_at) == before
    for bad in ({"metric": "weight", "unit": "cm"}, {"metric": "nope", "unit": "kg"}, {}):
        assert c.post(reverse("measurements:units"), bad).status_code == 400
    assert DisplayUnits.objects.get().units == {"mass": "kg"}


@pytest.mark.parametrize("metric,value,unit,to,shown", [
    ("weight", "80", "kg", "lb", "176.4"), ("waist", "36", "in", "cm", "91.4"), ("cholesterol_ldl", "3.4", "mmol/L", "mg/dL", "131"),
    ("cholesterol_total", "200", "mg/dL", "mmol/L", "5.17"), ("triglycerides", "150", "mg/dL", "mmol/L", "1.69"),
    ("glucose", "5.5", "mmol/L", "mg/dL", "99"), ("hba1c", "48", "mmol/mol", "%", "6.5"), ("hba1c", "6.5", "%", "mmol/mol", "48"),
    ("weight", "80.125", "kg", "kg", "80.125")])
def test_conversions(metric, value, unit, to, shown):
    assert catalog.text(catalog.convert(catalog.BY_CODE[metric], D(value), unit, to)) == shown


def test_change_matches_the_numbers_on_the_page(member):
    reading(member, "weight", "180", "lb", ago=5)
    reading(member, "weight", "178.5", "lb")
    points, _ = services.timeline(member, series("weight"), "kg")
    assert [p["text"] for p in points] == ["81.6", "81"] and services.change(*points) == "−0.6"


# ---- screening results ---------------------------------------------------------------------------------------------------

def test_a_partial_cholesterol_panel_keeps_absent_values_absent(member, c):
    add(c, "cholesterol", member, cholesterol_total="5.2", cholesterol_hdl="1.3", cholesterol_total_range="< 5.0 <b>", fasting="yes")
    assert set(Reading.objects.values_list("metric", "fasting", "reported_range")) == {
        ("cholesterol_total", "yes", "< 5.0 <b>"), ("cholesterol_hdl", "yes", "")}
    page = body(c.get(reverse("measurements:series", args=["cholesterol_total"])))
    assert "Range on the report: &lt; 5.0 &lt;b&gt;" in page and "Fasting" in page
    home = body(c.get(reverse("measurements:home")))
    assert "LDL cholesterol" in home.split("No value yet")[1]
    assert "No value yet." in body(c.get(reverse("measurements:series", args=["cholesterol_ldl"])))


def test_blood_pressure_is_one_pair_and_a_missing_half_is_a_dash(member, c):
    add(c, "blood-pressure", member, blood_pressure="128", blood_pressure_2="82", date=day(member, 9).isoformat())
    add(c, "blood-pressure", member, blood_pressure="124")
    page = body(c.get(reverse("measurements:series", args=["blood_pressure"])))
    assert "128/82" in page and "124/–" in page and "−4/–" in page and "Systolic" in page and "Diastolic" in page
    for bad in ({"blood_pressure_2": "80"}, {"blood_pressure": "80", "blood_pressure_2": "120"}):
        assert "p12-error" in body(add(c, "blood-pressure", member, **bad))
    assert Reading.objects.count() == 2


def test_custom_measures_keep_their_unit_and_stay_apart(member, c):
    new = reverse("measurements:custom_new")
    assert "p12-error" in body(c.post(new, {"name": "Neck", "unit": ""}))
    r = c.post(new, {"name": "Neck", "unit": "cm"})
    neck = CustomMeasure.objects.get()
    assert r["Location"] == reverse("measurements:custom_add", args=[neck.pk])
    c.post(new, {"name": "neck", "unit": "cm"})  # the same one again
    c.post(new, {"name": "Neck", "unit": "in"})  # another unit is another measure
    c.post(new, {"name": "Bone density", "unit": "T-score", "screening": "yes"})
    assert CustomMeasure.objects.count() == 3
    c.post(r["Location"], {f"custom_{neck.pk}": "39", f"custom_{neck.pk}_unit": "cm", "date": day(member).isoformat()})
    assert "p12-error" in body(c.post(r["Location"], {f"custom_{neck.pk}": "39", f"custom_{neck.pk}_unit": "in", "date": day(member).isoformat()}))
    assert f"custom_{neck.pk}" in body(c.get(reverse("measurements:add", args=["body"])))
    bone = CustomMeasure.objects.get(screening=True)
    c.post(reverse("measurements:custom_add", args=[bone.pk]),
           {f"custom_{bone.pk}": "-1.2", f"custom_{bone.pk}_unit": "T-score", "date": day(member).isoformat()})
    assert "−1.2" in body(c.get(reverse("measurements:custom_series", args=[bone.pk])))
    c.post(reverse("measurements:custom_remove", args=[bone.pk]))  # refused while it has values
    c.post(reverse("measurements:custom_rename", args=[neck.pk]), {"name": "Collar"})
    assert set(CustomMeasure.objects.values_list("name", flat=True)) == {"Collar", "Neck", "Bone density"}
    Reading.objects.filter(custom=bone).delete()
    c.post(reverse("measurements:custom_remove", args=[bone.pk]))
    assert not CustomMeasure.objects.filter(pk=bone.pk).exists()


# ---- weight from Health Connect ---------------------------------------------------------------------------------------------

def test_synced_weight_is_listed_beside_manual_weight_once(member, c):
    phone = Device.objects.create(user=member, name="Phone", token_hash="x")
    HealthPreferences.objects.create(user=member, read=["weight"])
    item = {"type": "weight", "id": "rec-1", "source": "com.scale", "time": (timezone.now() - dt.timedelta(minutes=1)).isoformat(), "kg": 82.4}
    for _ in range(2):  # the same record synced twice
        health.ingest(phone, {"schema": health.SCHEMA, "samples": [item]})
    reading(member, "weight", "83", "kg")
    page = body(c.get(reverse("measurements:series", args=["weight"])))
    assert page.count("Health Connect, com.scale</small>") == 1 and "Entered by you</small>" in page
    points, hidden = services.timeline(member, series("weight"), "kg")
    assert sorted(p["text"] for p in points) == ["82.4", "83"] and hidden == 0
    assert Reading.objects.count() == 1 and HealthSample.objects.count() == 1


def test_two_apps_on_one_day_count_once_and_other_days_are_kept(member):
    for ago in (0, 1, 2):
        synced(member, 82 + ago, ago)
    synced(member, 82, 0, "com.copy")
    synced(member, 90, 9, "com.copy")
    points, hidden = services.timeline(member, series("weight"), "kg")
    assert [(p["text"], p["source"][-5:]) for p in points] == [
        ("90", ".copy"), ("84", "scale"), ("83", "scale"), ("82", "scale")] and hidden == 1


def test_nothing_new_is_shared_and_training_is_unchanged(member, c):
    from coach.context import build
    before = list(ScheduledSession.objects.filter(user=member).values())
    reading(member, "weight", "123.456", "kg", note="zebra note")
    reading(member, "glucose", "7.77", "mmol/L")
    assert list(ScheduledSession.objects.filter(user=member).values()) == before
    shared = str(build(member, include_notes=True, include_health=True)) + str(health.summary_for_ai(member, ["weight"])) \
        + str(health.export_rows(member)) + body(c.get(reverse("data:export") + "?format=json&include=health&include=notes&include=profile"))
    assert not any(x in shared for x in ("123.4", "7.77", "zebra"))


# ---- chart ---------------------------------------------------------------------------------------------------------------------

def test_chart_places_points_by_date_and_leaves_gaps_out(member):
    from measurements.charts import trend
    for ago, v in ((100, "90"), (90, "92"), (0, "88")):
        reading(member, value=v, ago=ago)
    points, _ = services.timeline(member, series("waist"), "cm")
    chart = trend(points, "cm")
    x = [d["x"] for d in chart["lines"][0]["dots"]]
    y = [d["y"] for d in chart["lines"][0]["dots"]]
    assert len(x) == 3 and x[1] - x[0] == pytest.approx((x[2] - x[0]) / 10, abs=0.2)
    assert y[1] < y[0] < y[2]  # higher value, higher on the chart
    assert [g["v"] for g in chart["grid"]] == ["88", "92"]
    assert trend(points[:1], "cm") is None and trend([], "cm") is None
    same = trend([points[0], points[0]], "cm")  # same moment and value: still drawable
    assert len(same["grid"]) == 1


def test_periods_and_old_values(member, c):
    url = reverse("measurements:series", args=["waist"])
    reading(member, value="101", ago=800)
    assert "101" in body(c.get(url))  # nothing recent: everything is shown
    reading(member, value="95", ago=200)
    reading(member, value="91", ago=5)
    def listed(q):
        return re.findall(r'<strong class="p12-mono">([\d.]+)</strong>', body(c.get(url + q)))
    assert (listed(""), listed("?range=90"), listed("?range=all"), listed("?range=x")) == (["91", "95"], ["91"], ["91", "95", "101"], ["91", "95"])


# ---- off, and other people's data ----------------------------------------------------------------------------------------------

def all_urls(r, custom, cad, e):
    u = [reverse(f"measurements:{n}") for n in ("home", "custom_new", "units", "cadence_new")]
    u += [reverse("measurements:add", args=["body"]), reverse("measurements:series", args=["waist"])]
    own = [reverse(f"measurements:{n}", args=[pk]) for n, pk in (
        ("edit", r.pk), ("delete", r.pk), ("custom_series", custom.pk), ("custom_add", custom.pk), ("custom_rename", custom.pk),
        ("custom_remove", custom.pk), ("cadence", cad.pk), ("cadence_delete", cad.pk), ("add_for_entry", e.pk))]
    return u, own


@pytest.fixture
def filled(member):
    cad = Cadence(user=member, title="Tape day", group="body", every=1, unit="weeks", start=day(member))
    services.save_cadence(cad.user, cad)
    custom = CustomMeasure.objects.create(user=member, name="Neck", unit="cm")
    return reading(member), custom, cad, DayEntry.objects.first()


def test_off_means_gone_and_every_direct_url_is_refused(member, c, filled):
    assert reverse("measurements:home") in body(c.get(reverse("progress")))
    wellness.set_enabled(member, [])
    assert "easurements" not in body(c.get(reverse("progress"))) and "Tape day" not in body(c.get(reverse("today")))
    general, own = all_urls(*filled)
    data = {"waist": "80", "waist_unit": "cm", "date": day(member).isoformat(), "name": "X", "unit": "cm"}
    counts = [m.objects.count() for m in (Reading, CustomMeasure, Cadence, DayEntry)]
    for url in general + own:
        assert c.post(url, data).status_code == 403, url
        assert c.get(url).status_code in (403, 405), url
    assert counts == [m.objects.count() for m in (Reading, CustomMeasure, Cadence, DayEntry)]
    wellness.set_enabled(member, ["measurements"])
    assert "90" in body(c.get(reverse("measurements:series", args=["waist"])))  # kept while off


def test_progress_is_the_same_page_with_the_module_off(planned_user, client_for):
    c = client_for(planned_user)
    clean = lambda r: re.sub(r'csrfmiddlewaretoken" value="[^"]+', "", body(r))  # noqa: E731
    before = clean(c.get(reverse("progress")))
    reading(planned_user)
    assert clean(c.get(reverse("progress"))) == before


def test_another_account_sees_and_changes_nothing(member, filled, client_for):
    other = make_user("b@example.com", onboarded_at=timezone.now())
    wellness.set_enabled(other, ["measurements"])
    c2 = client_for(other)
    _general, own = all_urls(*filled)
    data = {"waist": "80", "waist_unit": "cm", "date": day(member).isoformat(), "name": "X"}
    for url in own:
        assert c2.post(url, data).status_code == 404, url
        assert c2.get(url).status_code in (404, 405), url
    e = DayEntry.objects.filter(user=member).first()
    add(c2, "body", other, waist="80", query=f"?entry={e.pk}")  # someone else's reminder is ignored
    e.refresh_from_db()
    assert e.status == "planned" and Reading.objects.filter(user=other).count() == 1
    page = body(c2.get(reverse("measurements:home")))
    assert "Neck" not in page and "Tape day" not in page and "80" in page


# ---- reminders ------------------------------------------------------------------------------------------------------------------

def cadence(user, **kw):
    cad = Cadence(**{"user": user, "title": "Waist", "group": "body", "every": 2, "unit": "weeks", "start": day(user), **kw})
    services.save_cadence(cad.user, cad)
    return cad


def test_a_repeat_fills_the_shared_calendar_and_moves_no_workout(member, c):
    before = list(ScheduledSession.objects.filter(user=member).values())
    c.post(reverse("measurements:cadence_new"), {"title": "Tape day", "group": "body", "every": "2", "unit": "weeks",
                                                 "start": day(member).isoformat(), "time": "07:30"})
    dates = list(DayEntry.objects.values_list("date", flat=True))
    assert dates == [day(member, -14 * i) for i in range(9)]
    assert "Tape day" in body(c.get(reverse("today"))) and "1 entry" in body(c.get(reverse("plan")))
    assert "next" in body(c.get(reverse("measurements:home")))
    assert list(ScheduledSession.objects.filter(user=member).values()) == before


@pytest.mark.parametrize("bad", [{"every": "0"}, {"every": "x"}, {"unit": "hours"}, {"group": "mood"}, {"title": ""}, {"start": "2999-01-01"}])
def test_invalid_repeats_are_refused(member, c, bad):
    r = c.post(reverse("measurements:cadence_new"), {"title": "T", "group": "body", "every": "2", "unit": "weeks",
                                                     "start": day(member).isoformat(), **bad})
    assert "p12-error" in body(r) and not Cadence.objects.exists()


def test_months_count_from_the_start_date():
    cad = Cadence(every=1, unit="months", start=dt.date(2027, 1, 31))
    assert services.occurrences(cad, dt.date(2027, 2, 1), dt.date(2027, 4, 30)) == [dt.date(2027, 2, 28), dt.date(2027, 3, 31), dt.date(2027, 4, 30)]
    cad = Cadence(every=12, unit="months", start=dt.date(2028, 2, 29))
    assert services.next_date(cad, dt.date(2028, 3, 1)) == dt.date(2029, 2, 28)


def test_changing_or_stopping_a_repeat_keeps_history(member, c):
    cad = cadence(member, start=day(member, 14), every=1)
    DayEntry.objects.create(user=member, module="measurements", date=day(member, 7), title="Waist", origin=f"cadence:{cad.pk}:{day(member, 7)}")
    first = DayEntry.objects.get(date=day(member))
    wellness.record(member, first.pk, "done")
    c.post(reverse("measurements:cadence", args=[cad.pk]), {"title": "Tape", "group": "body", "every": "2", "unit": "weeks",
                                                            "start": day(member, 14).isoformat()})
    assert list(DayEntry.objects.filter(date__lte=day(member)).values_list("title", "status")) == [("Waist", "planned"), ("Waist", "done")]
    assert set(DayEntry.objects.filter(date__gt=day(member)).values_list("title", flat=True)) == {"Tape"}
    assert DayEntry.objects.filter(date=day(member, -7)).count() == 0
    c.post(reverse("measurements:cadence_delete", args=[cad.pk]))
    assert DayEntry.objects.count() == 2 and not Cadence.objects.exists()


def test_cron_tops_up_without_repeating_or_reviving(member):
    cad = cadence(member, every=1)
    n = DayEntry.objects.count()
    DayEntry.objects.get(date=day(member, -7)).delete()
    call_command("send_reminders")
    assert DayEntry.objects.count() == n - 1
    last = day(member, -30)
    DayEntry.objects.filter(date__gt=last).delete()
    Cadence.objects.update(generated_to=last)
    call_command("send_reminders", dry_run=True)
    assert DayEntry.objects.filter(date__gt=last).count() == 0
    wellness.set_enabled(member, [])
    call_command("send_reminders")
    assert DayEntry.objects.filter(date__gt=last).count() == 0
    wellness.set_enabled(member, ["measurements"])
    call_command("send_reminders")
    call_command("send_reminders")
    assert DayEntry.objects.count() == n - 1 and not DayEntry.objects.filter(date=day(member, -7)).exists()
    cad.refresh_from_db()
    assert cad.generated_to == day(member, -services.AHEAD_DAYS)


def test_adding_values_from_a_reminder_completes_only_that_one(member, c):
    cadence(member, group="blood-pressure", title="Blood pressure", every=1)
    e = DayEntry.objects.first()
    assert "Add values" in body(c.get(reverse("today")))
    r = c.get(reverse("measurements:add_for_entry", args=[e.pk]))
    assert r["Location"] == reverse("measurements:add", args=["blood-pressure"]) + f"?entry={e.pk}"
    assert "Saving also marks" in body(c.get(r["Location"]))
    add(c, "blood-pressure", member, blood_pressure="20000", query=f"?entry={e.pk}")
    e.refresh_from_db()
    assert e.status == "planned"
    add(c, "blood-pressure", member, blood_pressure="120", blood_pressure_2="80", query=f"?entry={e.pk}")
    assert list(DayEntry.objects.filter(status="done").values_list("pk", flat=True)) == [e.pk]
    later = DayEntry.objects.filter(status="planned").first()
    for q in (f"?entry={later.pk}", "?entry=x", "?entry=" + "9" * 40, "?entry=²"):  # a later day, or nonsense
        assert add(c, "blood-pressure", member, blood_pressure="121", query=q).status_code == 302
    assert DayEntry.objects.filter(status="done").count() == 1


# ---- the member's own data --------------------------------------------------------------------------------------------------------

def test_export_and_delete_work_while_off(member, c, filled):
    reading(member, "blood_pressure", "128", "mmHg", fasting="", reported_range="90–130")
    reading(member, "glucose", "5.50", "mmol/L", fasting="no", ago=1)
    synced(member, 82)
    wellness.set_enabled(member, [])
    export = reverse("data:export") + "?format=json&include="
    assert '"128"' not in c.get(export + "profile").content.decode()  # in quotes: a time can hold 128 in its microseconds
    data = json.loads(c.get(export + "wellness").content)["wellness"]["measurements"]
    rows = {r["name"]: r for r in data["readings"]}
    assert rows["Blood pressure"]["value"] == "128" and rows["Blood pressure"]["diastolic"] is None
    assert (rows["Glucose"]["value"], rows["Glucose"]["fasting"], rows["Waist"]["fasting"]) == ("5.5", False, None)
    assert data["reminders"][0]["title"] == "Tape day"
    assert "Body measurements and health screenings" in body(c.get(reverse("data:home")))
    c.post(reverse("features_delete"), {"modules": ["measurements"], "confirm": "delete"})
    for m in (Reading, CustomMeasure, Cadence, DisplayUnits, DayEntry):
        assert not m.objects.exists()
    assert HealthSample.objects.count() == 1  # managed under Health Connect


def test_deleting_the_account_deletes_everything(member, filled):
    from accounts.views import delete_user
    delete_user(member)
    for m in (Reading, CustomMeasure, Cadence, DayEntry):
        assert not m.objects.exists()


# ---- MA's safeguards: the services themselves refuse, and nothing recorded is lost or doubled --------------------------------------

def values(metric="waist", value="80", unit="cm", custom=None):
    return [{"metric": metric, "custom": custom, "value": D(value), "value2": None, "unit": unit, "reported_range": "", "fasting": ""}]


def when(user):
    return {"date": day(user), "time": None, "source": "", "note": ""}


def writes(user, r, custom, cad, e):
    """Every service write, called without a view."""
    return {
        "save_new": lambda: services.save_new(user, values(), when(user)),
        "save_custom": lambda: services.save_new(user, values("", unit="cm", custom=custom), when(user)),
        "update_reading": lambda: services.update_reading(user, r.pk, {**values()[0], **when(user)}),
        "delete_reading": lambda: services.delete_reading(user, r.pk),
        "add_custom": lambda: services.add_custom(user, "Wrist", "cm", False),
        "rename_custom": lambda: services.rename_custom(user, custom.pk, "X"),
        "remove_custom": lambda: services.remove_custom(user, custom.pk),
        "save_cadence": lambda: services.save_cadence(user, Cadence.objects.get(pk=cad.pk)),
        "delete_cadence": lambda: services.delete_cadence(user, cad.pk),
        "extend": lambda: services.extend(user, cad.pk, day(user)),
        "set_display_unit": lambda: services.set_display_unit(user, "length", "in"),
        "record": lambda: wellness.record(user, e.pk, "done"),
        "delete_entry": lambda: wellness.delete(user, e.pk)}


def snapshot():
    return [list(m.objects.order_by("pk").values()) for m in (Reading, CustomMeasure, Cadence, DisplayUnits, DayEntry)]


def test_services_refuse_while_off(member, filled):
    wellness.set_enabled(member, [])
    before = snapshot()
    for name, write in writes(member, *filled).items():
        with pytest.raises(wellness.ModuleOff):
            write()
        assert snapshot() == before, name


def test_services_refuse_someone_elses_rows(member, filled):
    other = make_user("b@example.com", onboarded_at=timezone.now())
    wellness.set_enabled(other, ["measurements"])
    before = snapshot()
    for name, write in writes(other, *filled).items():
        if name not in ("save_new", "add_custom", "set_display_unit"):  # these name no existing row
            with pytest.raises((Reading.DoesNotExist, CustomMeasure.DoesNotExist, Cadence.DoesNotExist, DayEntry.DoesNotExist)):
                write()
            assert snapshot() == before, name
    e = filled[3]
    services.save_new(other, values(), when(other), e.pk)
    e.refresh_from_db()
    assert e.status == "planned" and Reading.objects.get(user=other).entry is None


def test_an_unknown_status_is_refused_by_the_service(member, filled):
    with pytest.raises(ValueError):
        wellness.record(member, filled[3].pk, "eaten")


def test_a_lost_race_answers_403_or_404_not_500(member, c, monkeypatch):
    r = reading(member)
    url, data = reverse("measurements:edit", args=[r.pk]), {"waist": "80", "waist_unit": "cm", "date": day(member).isoformat()}
    real = services.update_reading
    monkeypatch.setattr(services, "update_reading", lambda *a: (wellness.set_enabled(member, []), real(*a)))
    assert c.post(url, data).status_code == 403
    wellness.set_enabled(member, ["measurements"])
    monkeypatch.setattr(services, "update_reading", lambda *a: (Reading.objects.all().delete(), real(*a)))
    assert c.post(url, data).status_code == 404


def test_undo_keeps_values_and_adding_again_never_doubles_them(member, c):
    cad = cadence(member, every=1)
    e = DayEntry.objects.get(date=day(member))
    add(c, "body", member, waist="80", query=f"?entry={e.pk}")
    c.post(reverse("wellness:record", args=[e.pk]), {"status": "planned"})
    assert Reading.objects.get().entry_id == e.pk
    page = body(c.get(reverse("measurements:add", args=["body"]) + f"?entry={e.pk}"))
    assert "Already recorded" in page and "80 cm" in page and 'name="waist"' not in page and 'name="weight"' in page
    with pytest.raises(wellness.Refused):  # a form opened before the first save
        services.save_new(member, values(value="79"), when(member), e.pk)
    c.post(reverse("measurements:cadence", args=[cad.pk]), {"title": "New", "group": "body", "every": "1", "unit": "weeks", "start": day(member).isoformat()})
    assert DayEntry.objects.filter(date=day(member)).get().pk == e.pk  # kept with its value, not replaced
    add(c, "body", member, weight="81", query=f"?entry={e.pk}")
    e.refresh_from_db()
    assert e.status == "done" and set(e.readings.values_list("metric", flat=True)) == {"waist", "weight"}


def test_a_fully_answered_reminder_can_just_be_marked_done(member, c):
    cadence(member, group="blood-pressure", every=1)
    e = DayEntry.objects.get(date=day(member))
    add(c, "blood-pressure", member, blood_pressure="120", query=f"?entry={e.pk}")
    wellness.record(member, e.pk, "planned")
    page = body(c.get(reverse("measurements:add", args=["blood-pressure"]) + f"?entry={e.pk}"))
    assert "Mark as done" in page and "120/–" in page and 'name="blood_pressure"' not in page


def test_deleting_a_reminder_keeps_its_values_and_it_stays_deleted(member, c):
    cad = cadence(member, every=1)
    e = DayEntry.objects.get(date=day(member))
    add(c, "body", member, waist="80", query=f"?entry={e.pk}")
    c.post(reverse("wellness:delete", args=[e.pk]))
    c.post(reverse("wellness:delete", args=[DayEntry.objects.get(date=day(member, -7)).pk]))
    assert Reading.objects.get().entry is None
    c.post(reverse("measurements:cadence", args=[cad.pk]), {"title": "New", "group": "body", "every": "1", "unit": "weeks", "start": day(member).isoformat()})
    assert list(DayEntry.objects.values_list("date", flat=True)[:1]) == [day(member, -14)]


@pytest.mark.django_db(transaction=True)
def test_turning_off_waits_for_a_write_and_same_forms_at_once_store_once():
    import threading
    from django.db import close_old_connections, connection, transaction
    u = make_user(onboarded_at=timezone.now())
    wellness.set_enabled(u, ["measurements"])
    results = []

    def run(fn):
        def go():
            close_old_connections()
            try:
                fn()
                results.append("ok")
            except Exception as e:  # noqa: BLE001
                results.append(type(e).__name__)
            finally:
                connection.close()
        t = threading.Thread(target=go)
        t.start()
        return t
    both = [run(lambda: services.save_new(u, values(), when(u))) for _ in range(2)]
    for t in both:
        t.join(10)
    assert results == ["ok", "ok"] and Reading.objects.count() == 1
    with transaction.atomic():
        wellness.require_on(u, "measurements")
        off = run(lambda: wellness.set_enabled(u, []))
        off.join(0.5)
        assert off.is_alive()  # waits for the write that is under way
    off.join(10)
    assert wellness.enabled(u) == []
    late = run(lambda: services.save_new(u, values(value="70"), when(u)))
    late.join(10)
    assert results[-1] == "ModuleOff" and Reading.objects.count() == 1


# ---- identical values (MA's review of PR 35) ----------------------------------------------------------------------------------------

def test_correcting_into_an_exact_copy_is_refused_and_loses_nothing(member, c):
    first = reading(member, value="80", source="home", note="a")
    second = reading(member, value="81", source="home", note="a")
    before = snapshot()
    url = reverse("measurements:edit", args=[second.pk])
    same = {"waist": "80", "waist_unit": "cm", "date": day(member).isoformat(), "source": "home", "note": "a"}
    page = body(c.post(url, same))
    assert "already have exactly this value" in page and 'value="80"' in page
    assert snapshot() == before
    assert add(c, "body", member, **same).status_code == 302  # the resubmission finds the first one
    assert snapshot() == before
    assert c.post(url, {**same, "time": "00:00"}).status_code == 302  # told apart by a time
    assert Reading.objects.count() == 2
    assert c.post(reverse("measurements:edit", args=[first.pk]), same).status_code == 302  # saving it unchanged is fine


def test_copies_that_already_exist_never_break_a_resubmission(member, c):
    a, b = reading(member, value="80"), reading(member, value="80")
    e = cadence(member, every=1) and DayEntry.objects.get(date=day(member))
    data = {"waist": "80", "waist_unit": "cm", "date": day(member).isoformat()}
    assert add(c, "body", member, **data).status_code == 302
    assert c.post(reverse("measurements:edit", args=[b.pk]), data).status_code == 302  # unchanged
    assert add(c, "body", member, **data, query=f"?entry={e.pk}").status_code == 302
    assert list(Reading.objects.order_by("pk").values_list("pk", "entry")) == [(a.pk, e.pk), (b.pk, None)]


def test_a_reminder_links_the_identical_value_already_saved(member, c):
    r = reading(member, value="80", source="home")
    was = Reading.objects.values(*services.AS_ENTERED, "created_at", "updated_at").get()
    cadence(member, every=1)
    e = DayEntry.objects.get(date=day(member))
    query = f"?entry={e.pk}"
    for _ in range(2):  # and a retry
        assert add(c, "body", member, waist="80", source="home", query=query).status_code == 302
    e.refresh_from_db()
    assert e.status == "done" and Reading.objects.get().entry_id == e.pk
    assert Reading.objects.values(*services.AS_ENTERED, "created_at", "updated_at").get() == was
    c.post(reverse("wellness:record", args=[e.pk]), {"status": "planned"})
    page = body(c.get(reverse("measurements:add", args=["body"]) + query))
    assert "Already recorded" in page and reverse("measurements:edit", args=[r.pk]) in page and 'name="waist"' not in page
    add(c, "body", member, weight="81", query=query)
    e.refresh_from_db()
    assert e.status == "done" and Reading.objects.count() == 2


def test_a_value_that_answers_another_reminder_is_refused_not_moved(member, c):
    cadence(member, every=1, title="Morning")
    cadence(member, every=1, title="Evening")
    one, two = (DayEntry.objects.get(date=day(member), title=t) for t in ("Morning", "Evening"))
    add(c, "body", member, waist="80", query=f"?entry={one.pk}")
    before = snapshot()
    for _ in range(2):
        page = body(add(c, "body", member, waist="80", weight="81", query=f"?entry={two.pk}"))
        assert "already saved for “Morning”" in page and 'value="81"' in page
        assert snapshot() == before  # not half saved either
    wellness.record(member, one.pk, "planned")  # an undone reminder still owns its value
    assert "already saved for" in body(add(c, "body", member, waist="80", query=f"?entry={two.pk}"))
    add(c, "body", member, waist="80", note="after dinner", query=f"?entry={two.pk}")
    assert set(Reading.objects.values_list("entry", flat=True)) == {one.pk, two.pk}
