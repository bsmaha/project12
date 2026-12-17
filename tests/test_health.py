"""Android companion endpoints: pairing, device tokens, sample import with deduplication, isolation, disconnect,
delete, export, and the rule that imported data never changes training. Synthetic data only."""
import datetime as dt
import json

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from conftest import make_user
from health import services
from health.models import Device, HealthSample, PairingCode


@pytest.fixture(autouse=True)
def _fresh_rate_limits():
    from django.core.cache import cache
    cache.clear()


def paired(user, name="Pixel test"):
    code = services.new_pairing_code(user)
    r = Client().post(reverse("api:device_pair"), json.dumps({"code": code, "name": name}), content_type="application/json")
    assert r.status_code == 201, r.content
    return r.json()["token"]


def send(token, samples, schema=services.SCHEMA):
    return Client().post(reverse("api:health_samples"), json.dumps({"schema": schema, "samples": samples}),
                         content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {token}")


def iso(t):
    return t.isoformat()


def sleep(rid="hc-sleep-1", hours=7, ago_days=1, source="com.example.tracker"):
    end = timezone.now().replace(microsecond=0) - dt.timedelta(days=ago_days)
    return {"type": "sleep_session", "id": rid, "source": source, "start": iso(end - dt.timedelta(hours=hours)), "end": iso(end)}


def rhr(rid="hc-rhr-1", bpm=54, ago_days=1, source="com.example.tracker"):
    return {"type": "resting_heart_rate", "id": rid, "source": source,
            "time": iso(timezone.now().replace(microsecond=0) - dt.timedelta(days=ago_days)), "bpm": bpm}


@pytest.mark.django_db
def test_pairing_code_works_once_and_expires(planned_user):
    code = services.new_pairing_code(planned_user)
    services.pair(code, "Phone")
    with pytest.raises(services.Invalid):
        services.pair(code, "Second phone")  # one use
    code = services.new_pairing_code(planned_user)
    PairingCode.objects.filter(used_at__isnull=True).update(expires_at=timezone.now() - dt.timedelta(seconds=1))
    with pytest.raises(services.Invalid):
        services.pair(code, "Late phone")
    assert not PairingCode.objects.filter(code_hash=code).exists()  # stored hashed, never as typed


@pytest.mark.django_db
def test_token_reaches_health_endpoints_only(planned_user):
    token = paired(planned_user)
    assert Device.objects.get().token_hash != token
    c = Client()
    assert c.get(reverse("api:health_status"), HTTP_AUTHORIZATION=f"Bearer {token}").status_code == 200
    assert c.get(reverse("api:health_status")).status_code == 401
    assert c.get(reverse("api:health_status"), HTTP_AUTHORIZATION="Bearer p12d_wrong").status_code == 401
    # The device token is not a sign-in: the rest of the API and the app stay closed to it.
    assert c.get(reverse("api:me"), HTTP_AUTHORIZATION=f"Bearer {token}").status_code == 401
    assert c.get(reverse("today"), HTTP_AUTHORIZATION=f"Bearer {token}").status_code == 302


@pytest.mark.django_db
def test_import_is_idempotent_and_deduplicates_by_record_id(planned_user):
    token = paired(planned_user)
    batch = [sleep(), rhr(), rhr()]  # the same record twice in one batch counts once
    first = send(token, batch).json()
    assert (first["created"], first["updated"], first["rejected"]) == (2, 0, [])
    again = send(token, batch).json()
    assert (again["created"], again["updated"], again["unchanged"]) == (0, 0, 3)
    assert HealthSample.objects.count() == 2
    edited = send(token, [rhr(bpm=57)]).json()  # Health Connect revised the record: updated, not duplicated
    assert edited["updated"] == 1 and HealthSample.objects.get(kind="resting_hr").value == 57


@pytest.mark.django_db
def test_invalid_samples_are_reported_and_valid_ones_kept(planned_user):
    token = paired(planned_user)
    bad = [rhr(rid="r2", bpm=400), {**sleep(rid="s2"), "end": sleep()["start"]}, {"type": "steps", "id": "x", "source": "a.b"},
           {**rhr(rid="r3"), "time": "2026-12-01T07:00:00"}]  # no UTC offset
    r = send(token, [sleep()] + bad).json()
    assert r["created"] == 1 and [x["index"] for x in r["rejected"]] == [1, 2, 3, 4]
    assert send(token, [], schema="other").status_code == 422


@pytest.mark.django_db
def test_accounts_are_isolated(planned_user, catalog):
    other = make_user("b@example.com")
    t1, t2 = paired(planned_user), paired(other)
    send(t1, [sleep(rid="same-id")])
    send(t2, [sleep(rid="same-id", hours=5)])
    assert HealthSample.objects.filter(user=planned_user).get().value == 7 * 60
    assert HealthSample.objects.filter(user=other).get().value == 5 * 60
    assert Client().get(reverse("api:health_status"), HTTP_AUTHORIZATION=f"Bearer {t2}").json()["counts"]["sleep"] == 1


@pytest.mark.django_db
def test_disconnect_stops_the_token_and_delete_removes_data(planned_user, client_for):
    token = paired(planned_user)
    send(token, [sleep(), rhr()])
    web = client_for(planned_user)
    device = Device.objects.get()
    web.post(reverse("health:disconnect", args=[device.pk]))
    assert send(token, [rhr(rid="later")]).status_code == 401
    assert HealthSample.objects.count() == 2  # disconnecting keeps what was sent until the user deletes it
    web.post(reverse("health:delete"))  # without confirmation: nothing happens
    assert HealthSample.objects.count() == 2
    web.post(reverse("health:delete"), {"confirm": "delete"})
    assert HealthSample.objects.count() == 0
    # A device can also disconnect itself.
    t2 = paired(planned_user)
    Client().post(reverse("api:device_disconnect"), HTTP_AUTHORIZATION=f"Bearer {t2}")
    assert send(t2, [rhr()]).status_code == 401


@pytest.mark.django_db
def test_other_users_device_cannot_be_disconnected(planned_user, client_for, catalog):
    other = make_user("b@example.com")
    paired(other)
    r = client_for(planned_user).post(reverse("health:disconnect", args=[Device.objects.get(user=other).pk]))
    assert r.status_code == 404 and Device.objects.get(user=other).revoked_at is None


@pytest.mark.django_db
def test_nightly_view_uses_one_source_and_never_invents_zero(planned_user, client_for):
    token = paired(planned_user)
    send(token, [sleep(rid="a1"), sleep(rid="a2", ago_days=2), sleep(rid="b1", hours=9, source="com.other.app"), rhr()])
    nights, preferred = services.nightly(planned_user)
    assert preferred["sleep"] == "com.example.tracker"
    yesterday = nights[1]
    assert yesterday["sleep_minutes"] == 7 * 60 and yesterday["other_sources"] == ["com.other.app"]  # not 16 h
    assert nights[5]["sleep_minutes"] is None and nights[5]["resting_hr"] is None  # nothing recorded: blank
    assert client_for(planned_user).get(reverse("health:overview")).status_code == 200


@pytest.mark.django_db
def test_export_includes_health_and_deleting_the_account_removes_it(planned_user, client_for):
    token = paired(planned_user)
    send(token, [sleep(), rhr()])
    web = client_for(planned_user)
    data = json.loads(web.get(reverse("data:export"), {"format": "json", "include": ["health"]}).content)
    assert {s["type"] for s in data["health"]["samples"]} == {"sleep_session", "resting_heart_rate"}
    from accounts.views import delete_user
    delete_user(planned_user)
    assert not HealthSample.objects.exists() and not Device.objects.exists()


@pytest.mark.django_db
def test_imported_data_never_changes_training(planned_user):
    from training.models import PlanVersion, ScheduledSession
    before = (PlanVersion.objects.filter(user=planned_user).count(),
              list(ScheduledSession.objects.filter(user=planned_user).values_list("pk", "date", "status", "minutes")))
    token = paired(planned_user)
    send(token, [sleep(rid=f"s{i}", hours=3, ago_days=i) for i in range(1, 8)] + [rhr(rid="r", bpm=95)])
    after = (PlanVersion.objects.filter(user=planned_user).count(),
             list(ScheduledSession.objects.filter(user=planned_user).values_list("pk", "date", "status", "minutes")))
    assert before == after


@pytest.mark.django_db
def test_accepts_the_companions_time_format(planned_user):
    """android/core writes ISO_OFFSET_DATE_TIME: seconds, and "Z" for UTC (CoreTest pins the same format)."""
    token = paired(planned_user)
    t = (timezone.now() - dt.timedelta(hours=3)).replace(microsecond=0)
    sample = {"type": "resting_heart_rate", "id": "kt-1", "source": "com.example.tracker", "bpm": 52,
              "time": t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
              "last_modified": t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    sleep_kt = {"type": "sleep_session", "id": "kt-2", "source": "com.example.tracker",
                "start": (t - dt.timedelta(hours=8)).astimezone(dt.timezone(dt.timedelta(hours=2))).isoformat(),
                "end": t.astimezone(dt.timezone(dt.timedelta(hours=2))).isoformat()}
    assert send(token, [sample, sleep_kt]).json()["created"] == 2


@pytest.mark.django_db
def test_recovery_needs_a_phone_not_ai_and_lines_up_14_days(planned_user, client_for, settings):
    from tests.test_adjust import finish
    settings.PROJECT12_COACH_ENABLED = False
    c = client_for(planned_user)
    assert c.get(reverse("health:insights")).context["connected"] is False
    assert reverse("health:insights") not in [x["url"] for x in c.get(reverse("progress")).context["ai_links"]]
    token = paired(planned_user)
    send(token, [sleep(rid="r1", hours=7), rhr(rid="r2", bpm=52)])
    from training.models import ScheduledSession
    s = ScheduledSession.objects.filter(user=planned_user, kind="strength").order_by("date").first()
    finish(s, days_ago=1, short=True)
    r = c.get(reverse("health:insights"))
    assert r.context["connected"] is True and len(r.context["days"]) == 14
    assert [ch["title"] for ch in r.context["charts"]][:2] and r.context["coach_url"] is None  # no coach: no AI row
    yesterday = r.context["days"][-2]
    assert yesterday["sleep_text"] != "–" and yesterday["hr_text"] != "–" and yesterday["training_text"] not in ("", "–")
    assert reverse("health:insights") in [x["url"] for x in c.get(reverse("progress")).context["ai_links"]]
    # another member sees only their own empty state
    other = make_user("b@example.com", onboarded_at=planned_user.profile.onboarded_at)
    assert client_for(other).get(reverse("health:insights")).context["connected"] is False
