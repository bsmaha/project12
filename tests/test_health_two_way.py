"""Two-way Health Connect (issue #20): per-category choices, the new read types with units and de-duplication, the
workouts the phone writes to Health Connect (stable ids, versions, deletions), AI summaries and isolation.
Synthetic data only; no device or Health Connect here."""
import datetime as dt
import json
from zoneinfo import ZoneInfo

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from coach import context
from conftest import make_user
from health import services
from health.models import HealthPreferences, HealthSample, WorkoutExport
from tests.test_health import paired, rhr, send, sleep
from training.models import ScheduledSession, SetResult


@pytest.fixture(autouse=True)
def _fresh_rate_limits():
    from django.core.cache import cache
    cache.clear()


def auth(token):
    return {"HTTP_AUTHORIZATION": f"Bearer {token}"}


def set_prefs(token, **body):
    return Client().post(reverse("api:health_preferences"), json.dumps(body), content_type="application/json", **auth(token))


def outbox(token):
    r = Client().get(reverse("api:health_workouts"), **auth(token))
    assert r.status_code == 200, r.content
    return r.json()


def ago(days=0, hours=0):
    return (timezone.now().replace(microsecond=0) - dt.timedelta(days=days, hours=hours)).isoformat()


def hrv(rid="hrv-1", ms=48.25, days=1, source="com.example.tracker"):
    return {"type": "hrv_rmssd", "id": rid, "source": source, "time": ago(days), "rmssd_ms": ms}


def weight(rid="w-1", kg=84.25, days=1, source="com.sec.android.app.shealth"):
    return {"type": "weight", "id": rid, "source": source, "time": ago(days), "kg": kg}


def workout(rid="ex-1", minutes=32, days=1, kind=56, source="com.example.tracker", shift=0, at_noon=False):
    """A workout that ended `days` ago, `shift` minutes later. `at_noon` counts from 12:00 UTC of that day instead of
    the current time, so that workouts a few hours apart fall on one date whenever the test runs."""
    end = timezone.now().replace(microsecond=0) - dt.timedelta(days=days)
    if at_noon:
        end = end.replace(hour=12, minute=0, second=0)
    end += dt.timedelta(minutes=shift)
    return {"type": "exercise_session", "id": rid, "source": source, "exercise_type": kind,
            "start": (end - dt.timedelta(minutes=minutes)).isoformat(), "end": end.isoformat()}


def day(user, days=1):
    return (user.profile.today() - dt.timedelta(days=days)).isoformat()


def do_workout(user, kind="strength", sets=2, minutes=25, days=1):
    """A session actually done: started, sets logged over `minutes`, finished. Returns (session, start, last set)."""
    s = ScheduledSession.objects.filter(user=user, kind=kind, status="planned").order_by("date").first()
    start = timezone.now().replace(microsecond=0) - dt.timedelta(days=days, minutes=minutes + 30)
    last = start + dt.timedelta(minutes=minutes)
    rows = list(SetResult.objects.filter(attempt__session=s).order_by("attempt_id", "number"))[:sets]
    assert rows, "the planned session has sets"
    for i, r in enumerate(rows):
        r.actual, r.status = r.target, "completed"
        r.logged_at = start + (last - start) * (i + 1) / len(rows)
        r.save()
    s.started_at, s.finished_at, s.status = start, last + dt.timedelta(hours=3), "completed"  # closed much later
    s.note = "private note text"
    s.save()
    return s, start, last


# ---- choices -------------------------------------------------------------------------------------------------------

@pytest.mark.django_db
def test_new_categories_start_off_and_follow_the_members_choice(planned_user):
    token = paired(planned_user)
    r = send(token, [sleep(), hrv(), weight()]).json()
    assert r["created"] == 1 and [x["index"] for x in r["rejected"]] == [1, 2]  # only sleep and resting HR start on
    assert "switched off" in r["rejected"][0]["reason"]
    prefs = set_prefs(token, read=["sleep", "resting_hr", "hrv", "weight"], write_workouts=True).json()
    assert prefs["read"] == ["sleep", "resting_hr", "hrv", "weight"] and prefs["write_workouts"]
    assert send(token, [hrv(), weight()]).json()["created"] == 2
    # A phone can never widen what an AI sees, and unknown categories are refused rather than ignored.
    assert set_prefs(token, ai=["weight"]).status_code == 422
    assert set_prefs(token, read=["sleep", "blood_glucose"]).status_code == 422
    assert HealthPreferences.of(planned_user).ai == ["sleep", "resting_hr"]
    # Turning a category off stops new data but keeps what was already copied.
    set_prefs(token, read=["sleep"])
    assert send(token, [weight(rid="w-2")]).json()["rejected"]
    assert HealthSample.objects.filter(kind="weight").count() == 1


@pytest.mark.django_db
def test_website_choices_save_all_three_kinds(planned_user, client_for):
    web = client_for(planned_user)
    web.post(reverse("health:preferences"), {"read_sleep": "1", "read_steps": "1", "write_workouts": "1", "ai_steps": "1"})
    p = services.preferences_dict(planned_user)
    assert p == {"read": ["sleep", "steps"], "write_workouts": True, "ai": ["steps"]}
    assert web.get(reverse("health:overview")).status_code == 200


# ---- reading -------------------------------------------------------------------------------------------------------

@pytest.mark.django_db
def test_units_are_kept_and_daily_totals_update_in_place(planned_user):
    token = paired(planned_user)
    set_prefs(token, read=HealthPreferences.READ)
    d = day(planned_user)
    first = send(token, [hrv(), weight(), {"type": "daily_steps", "date": d, "count": 4100, "origins": ["a.b", "c.d"]},
                         {"type": "daily_heart_rate", "date": d, "avg": 71, "min": 52, "max": 148, "origins": ["a.b"]}]).json()
    assert first["created"] == 4 and not first["rejected"]
    # Later in the day Health Connect's total grew: the same day's row is updated, never added to.
    again = send(token, [{"type": "daily_steps", "date": d, "count": 9120, "origins": ["a.b"]}]).json()
    assert (again["created"], again["updated"]) == (0, 1)
    assert HealthSample.objects.get(kind="steps").value == 9120
    assert HealthSample.objects.get(kind="hrv").detail["rmssd_ms"] == 48.25  # exact, not rounded away
    assert HealthSample.objects.get(kind="weight").value == 84250  # grams
    row = services.nightly(planned_user)[0][1]
    assert row["hrv_ms"] == pytest.approx(48.25, abs=0.06) and row["weight_kg"] == pytest.approx(84.25, abs=0.06)
    assert row["steps"] == 9120 and row["heart_rate"] == {"avg": 71, "min": 52, "max": 148}
    bad = send(token, [{"type": "daily_heart_rate", "date": d, "avg": 40, "min": 52, "max": 148},
                       {**hrv(rid="h9"), "rmssd_ms": 0}, {**weight(rid="w9"), "kg": "84"},
                       {"type": "daily_steps", "date": "2026-13-01", "count": 5}]).json()
    assert len(bad["rejected"]) == 4


@pytest.mark.django_db
def test_own_workouts_are_never_imported_back_and_duplicates_are_shown_once(planned_user):
    token = paired(planned_user)
    set_prefs(token, read=["exercise"])
    ours = workout(rid="p12", source=services.COMPANION_PACKAGE, at_noon=True)
    r = send(token, [ours, workout(rid="a", at_noon=True),
                     workout(rid="b", source="com.sec.android.app.shealth", shift=2, at_noon=True),
                     workout(rid="c", kind=79, minutes=20, shift=-180, at_noon=True)]).json()
    assert r["created"] == 3 and "not imported back" in r["rejected"][0]["reason"]
    w = services.nightly(planned_user)[0][1]["workouts"]
    # The run recorded by the tracker and by Samsung Health is one run; the walk three hours earlier is another.
    assert sorted((x["type"], x["minutes"]) for x in w) == [("Running", 32), ("Walking", 20)]


def span(rid, start, minutes=32, source="com.example.tracker", kind=56):
    return {"type": "exercise_session", "id": rid, "source": source, "exercise_type": kind,
            "start": start.isoformat(), "end": (start + dt.timedelta(minutes=minutes)).isoformat()}


@pytest.mark.django_db
@pytest.mark.parametrize("tz", ["UTC", "Pacific/Auckland", "America/Los_Angeles"])
@pytest.mark.parametrize("night", [2, 13, 14])  # 13 days ago is the oldest day shown: midnight inside and at its edges
def test_one_workout_recorded_either_side_of_midnight_is_shown_once(planned_user, tz, night):
    planned_user.profile.timezone = tz
    planned_user.profile.save(update_fields=["timezone"])
    token = paired(planned_user)
    set_prefs(token, read=["exercise"])
    day = planned_user.profile.today() - dt.timedelta(days=night)
    before = dt.datetime.combine(day, dt.time(23, 59), tzinfo=ZoneInfo(tz))
    after = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(0, 1), tzinfo=ZoneInfo(tz))
    walks = [span(f"walk-{h}", after + dt.timedelta(hours=h), minutes=20, kind=79) for h in (2, 4)]
    r = send(token, [span("a", before), span("b", after, source="com.sec.android.app.shealth"), *walks]).json()
    assert r["created"] == 4
    # The tracker recorded more workouts, so its copy of the run is the one kept, on the date it started.
    shown = [(n["date"], w["type"]) for n in services.nightly(planned_user)[0] for w in n["workouts"]]
    run = [(day, "Running")] if night < 14 else []
    assert sorted(shown) == sorted(run + [(day + dt.timedelta(days=1), "Walking")] * 2)
    ai = services.summary_for_ai(planned_user, ["exercise"])["days"]
    assert sum(len(d["workouts"]) for d in ai) == len(shown)


@pytest.mark.django_db
def test_ai_sees_only_chosen_daily_summaries(planned_user):
    token = paired(planned_user)
    set_prefs(token, read=HealthPreferences.READ)
    send(token, [sleep(), rhr(), weight(), hrv()])
    s = services.summary_for_ai(planned_user, ["sleep", "hrv"])
    blob = json.dumps(s, default=str)
    assert s["categories"] == ["sleep", "hrv"] and "weight" not in blob and "resting_hr" not in s["days"][0]
    assert "hrv-1" not in blob and "com.sec" not in blob  # no record ids; no source of a category not shared
    ctx, _ = context.build(planned_user, include_health=True)
    assert set(ctx["recovery"]["categories"]) == {"sleep", "resting_hr"}  # the default AI choice
    assert "weight_kg" not in json.dumps(ctx["recovery"])


@pytest.mark.django_db
def test_export_keeps_type_unit_and_detail(planned_user, client_for):
    token = paired(planned_user)
    set_prefs(token, read=["weight", "hrv"])
    send(token, [weight(), hrv()])
    rows = {r["type"]: r for r in services.export_rows(planned_user)}
    assert rows["weight"]["unit"] == "g" and rows["weight"]["value"] == 84250
    assert rows["hrv_rmssd"]["unit"] == "ms" and rows["hrv_rmssd"]["detail"] == {"rmssd_ms": 48.25}


# ---- writing -------------------------------------------------------------------------------------------------------

@pytest.mark.django_db
def test_workouts_out_are_actual_sessions_only_with_real_times(planned_user):
    token = paired(planned_user)
    assert outbox(token) == {"schema": "project12.workouts.v1", "enabled": False, "workouts": [], "ids": []}
    set_prefs(token, write_workouts=True)
    assert outbox(token)["workouts"] == []  # planned sessions are never written
    s, start, last = do_workout(planned_user)
    skipped = ScheduledSession.objects.filter(user=planned_user, status="planned").exclude(pk=s.pk).first()
    skipped.status = "skipped"
    skipped.save()
    (w,) = outbox(token)["workouts"]
    assert w["start"] == start.astimezone(planned_user.profile.tz).isoformat()
    assert w["end"] == last.astimezone(planned_user.profile.tz).isoformat()  # last set, not the later close
    assert w["exercise_type"] == "calisthenics" and w["title"] == f"Project12 · {s.title}" and not w["deleted"]
    assert w["client_record_id"].startswith("p12w-") and w["version"] == 1
    assert "private note text" not in json.dumps(w) and "difficulty" not in w


@pytest.mark.django_db
def test_workout_ids_are_stable_and_versions_rise_on_change_and_delete(planned_user):
    token = paired(planned_user)
    set_prefs(token, write_workouts=True)
    s, _, _ = do_workout(planned_user)
    first = outbox(token)["workouts"][0]
    assert outbox(token)["workouts"][0] == first  # nothing changed: same id, same version
    s.title = "Strength B"
    s.save()
    changed = outbox(token)["workouts"][0]
    assert changed["client_record_id"] == first["client_record_id"] and changed["version"] == first["version"] + 1
    s.delete()
    gone = outbox(token)["workouts"][0]
    assert gone == {"client_record_id": first["client_record_id"], "version": first["version"] + 2, "deleted": True}
    assert outbox(token)["workouts"][0] == gone  # a deletion is reported, not bumped again
    assert WorkoutExport.objects.count() == 1


@pytest.mark.django_db
def test_a_stop_with_nothing_done_is_not_a_workout(planned_user):
    token = paired(planned_user)
    set_prefs(token, write_workouts=True)
    s = ScheduledSession.objects.filter(user=planned_user, kind="strength", status="planned").first()
    s.started_at = timezone.now() - dt.timedelta(hours=1)
    s.status, s.finished_at = "partial", timezone.now()
    s.save()
    SetResult.objects.filter(attempt__session=s).update(status="stopped", logged_at=timezone.now())
    assert outbox(token)["workouts"] == []


@pytest.mark.django_db
def test_workouts_and_ids_are_per_account(planned_user, catalog):
    from training import planner
    other = make_user("b@example.com")
    other.profile.strength_days = "mon,wed,fri"
    other.profile.save()
    planner.start_plan(other, timezone.now().date() - dt.timedelta(days=timezone.now().date().weekday()))
    t1, t2 = paired(planned_user), paired(other)
    for t in (t1, t2):
        set_prefs(t, write_workouts=True)
    do_workout(planned_user)
    assert len(outbox(t1)["workouts"]) == 1 and outbox(t2)["workouts"] == []
    do_workout(other)
    ids1 = {w["client_record_id"] for w in outbox(t1)["workouts"]}
    ids2 = {w["client_record_id"] for w in outbox(t2)["workouts"]}
    assert len(ids2) == 1 and not ids1 & ids2
    assert set(outbox(t1)["ids"]) == ids1 and set(outbox(t2)["ids"]) == ids2
    a1 = Client().get(reverse("api:health_status"), **auth(t1)).json()["account"]["id"]
    a2 = Client().get(reverse("api:health_status"), **auth(t2)).json()["account"]["id"]
    assert a1 != a2 and str(planned_user.pk) != a1


@pytest.mark.django_db
def test_health_data_never_changes_training(planned_user):
    token = paired(planned_user)
    set_prefs(token, read=HealthPreferences.READ, write_workouts=True)
    before = list(ScheduledSession.objects.filter(user=planned_user).values_list("pk", "status", "minutes", "plan_version"))
    send(token, [sleep(hours=3), rhr(bpm=95), hrv(ms=12), weight(kg=120), workout()])
    outbox(token)
    after = list(ScheduledSession.objects.filter(user=planned_user).values_list("pk", "status", "minutes", "plan_version"))
    assert before == after


@pytest.mark.django_db
def test_removal_ids_are_listed_even_when_writing_is_off(planned_user):
    token = paired(planned_user)
    set_prefs(token, write_workouts=True)
    do_workout(planned_user)
    ids = outbox(token)["ids"]
    set_prefs(token, write_workouts=False)
    off = outbox(token)
    assert off["enabled"] is False and off["workouts"] == [] and off["ids"] == ids and len(ids) == 1


@pytest.mark.django_db
def test_another_apps_copy_of_a_project12_workout_is_not_counted_again(planned_user):
    token = paired(planned_user)
    set_prefs(token, read=["exercise"], write_workouts=True)
    s, start, last = do_workout(planned_user)
    outbox(token)  # issued: the phone writes it to Health Connect
    copy = {"type": "exercise_session", "id": "sh-copy", "source": "com.sec.android.app.shealth", "exercise_type": 13,
            "start": (start + dt.timedelta(minutes=1)).isoformat(), "end": last.isoformat()}
    walk = workout(rid="walk", kind=79, minutes=20, days=1, shift=-600)
    assert send(token, [copy, walk]).json()["created"] == 2
    rows = {r["date"]: r for r in services.nightly(planned_user)[0]}
    shown = [w["type"] for r in rows.values() for w in r["workouts"]]
    assert shown == ["Walking"]  # the Samsung Health copy of the Project12 session is not another workout


@pytest.mark.django_db
def test_a_workout_that_ages_out_of_the_window_stays_written(planned_user):
    token = paired(planned_user)
    set_prefs(token, write_workouts=True)
    s, _, _ = do_workout(planned_user)
    (first,) = outbox(token)["workouts"]
    ScheduledSession.objects.filter(pk=s.pk).update(date=s.date - dt.timedelta(days=services.WRITE_WINDOW_DAYS + 30))
    (later,) = outbox(token)["workouts"]
    assert later == first  # still a workout: not deleted on the phone, not even re-versioned
    s.delete()
    (gone,) = outbox(token)["workouts"]
    assert gone == {"client_record_id": first["client_record_id"], "version": first["version"] + 1, "deleted": True}


@pytest.mark.django_db(transaction=True)
def test_two_first_fetches_at_once_issue_one_id_per_workout(planned_user):
    import threading

    from django.db import connection
    token = paired(planned_user)
    set_prefs(token, write_workouts=True)
    do_workout(planned_user)
    do_workout(planned_user, days=2)
    start, answers = threading.Barrier(2), []

    def fetch():
        try:
            start.wait()
            answers.append(outbox(token))
        finally:
            connection.close()
    threads = [threading.Thread(target=fetch) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(answers) == 2 and answers[0] == answers[1]
    assert WorkoutExport.objects.filter(user=planned_user).count() == 2
    assert {w["version"] for w in answers[0]["workouts"]} == {1}
