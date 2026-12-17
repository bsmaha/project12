import json
import re

import pytest
from django.core import mail
from django.core.management import call_command
from django.test import Client
from django.urls import reverse

from accounts import emails
from accounts.models import User
from conftest import due, make_user
from donations.models import Donation
from training import planner
from training.models import ScheduledSession, SetResult


def api(name, *args):
    return reverse(f"api:{name}", args=args)


@pytest.mark.django_db
def test_api_requires_sign_in_and_setup(catalog):
    assert Client().get(api("today")).status_code == 401
    u = make_user("n@example.com")  # verified but not onboarded
    c = Client(); c.force_login(u)
    r = c.get(api("today"))
    assert r.status_code == 403 and r.json()["error"]["code"] == "not_onboarded"


@pytest.mark.django_db
def test_api_reads_are_scoped_to_the_user(planned_user, client_for):
    other = make_user("o@example.com")
    planner.start_plan(other, planned_user.profile.today())
    theirs = ScheduledSession.objects.filter(user=other).first()
    c = client_for(planned_user)
    assert c.get(api("session", theirs.pk)).status_code == 404
    st = SetResult.objects.filter(attempt__session=theirs).first()
    assert c.post(api("log_set", st.pk), json.dumps({"actual": 3, "client_id": "x"}), content_type="application/json").status_code == 404
    ids = {s["id"] for s in c.get(api("sessions")).json()["sessions"]}
    assert ids and not ids & set(ScheduledSession.objects.filter(user=other).values_list("pk", flat=True))
    assert c.get(api("me")).json()["plan_version"] == 1
    assert "email" not in c.get(api("me")).content.decode()
    assert c.get(api("sessions") + "?from=2026-01-01&to=2027-06-01").status_code == 400
    assert c.get(api("sessions") + "?from=nope").status_code == 400


@pytest.mark.django_db
def test_api_log_set_same_rules_as_app(planned_user, client_for):
    c = client_for(planned_user)
    s = due(ScheduledSession.objects.filter(user=planned_user, kind="strength").order_by("date").first())
    st = SetResult.objects.filter(attempt__session=s, attempt__unit="reps").first()
    post = lambda body: c.post(api("log_set", st.pk), json.dumps(body), content_type="application/json")  # noqa: E731
    assert post({"actual": 4}).status_code == 400  # client_id required
    assert post({"actual": 4, "client_id": "a1"}).json() == {"saved": True, "client_id": "a1", "duplicate": False}
    assert post({"actual": 4, "client_id": "a1"}).json()["duplicate"] is True
    r = post({"actual": 2, "client_id": "a2"})
    assert r.status_code == 409 and r.json()["recorded"]["actual"] == 4
    detail = c.get(api("today")).json()["session"]
    assert detail["id"] == s.pk and any(x["actual"] == 4 for e in detail["exercises"] for x in e["sets"])
    planner.pause(planned_user, "pain")
    nxt = SetResult.objects.filter(attempt=st.attempt, status="pending").first()
    assert c.post(api("log_set", nxt.pk), json.dumps({"actual": 4, "client_id": "a3"}),
                  content_type="application/json").status_code == 409


@pytest.mark.django_db
def test_api_import_preview_apply_and_export(planned_user, client_for):
    c = client_for(planned_user)
    export = c.get(api("export")).json()
    assert export["schema_version"] == "project12.export.v1"
    today = planned_user.profile.today()
    doc = {"schema_version": "project12.plan_revision.v1", "base_plan_version": 1,
           "effective_date": (today.replace(day=1) if False else today).isoformat(),
           "template": export["plan_versions"][-1]["template"], "rationale": "API test"}
    import datetime as dt
    doc["effective_date"] = (today + dt.timedelta(days=1)).isoformat()
    bad = c.post(api("imports"), json.dumps({**doc, "schema_version": "x"}), content_type="application/json")
    assert bad.status_code == 422 and bad.json()["errors"]
    r = c.post(api("imports"), json.dumps(doc), content_type="application/json")
    assert r.status_code == 201, r.json()
    token = r.json()["token"]
    assert "changes" in c.get(api("import", token)).json()
    other = client_for(make_user("p@example.com"))
    assert other.post(api("import_apply", token)).status_code in (403, 404)  # never another user's import
    for _ in range(2):
        assert c.post(api("import_apply", token)).json()["applied"] is True
    assert planner.latest_version(planned_user).number == 2
    assert c.post(api("imports"), b"{", content_type="application/json").status_code == 400


@pytest.mark.django_db
def test_reminder_unsubscribe_one_click_and_scanner_safe(planned_user, settings):
    import datetime as dt
    from unittest import mock
    p = planned_user.profile
    p.reminder_enabled = True
    p.save()
    due(ScheduledSession.objects.filter(user=planned_user, kind="strength").order_by("date").first())
    noon = p.local_now().replace(hour=12, minute=0)
    with mock.patch("accounts.models.Profile.local_now", return_value=noon):
        call_command("send_reminders")
    msg = mail.outbox[-1]
    assert msg.extra_headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    link = re.search(r"/account/unsubscribe/\S+/", msg.body).group(0)
    c = Client()
    assert c.get(link).status_code == 200  # a link scanner's GET changes nothing
    p.refresh_from_db()
    assert p.reminder_enabled
    assert c.post(link, {"List-Unsubscribe": "One-Click"}).status_code == 200
    p.refresh_from_db()
    assert not p.reminder_enabled
    assert c.post("/account/unsubscribe/forged/").status_code == 400


@pytest.mark.django_db
def test_delete_account_removes_everything_and_anonymises_donations(planned_user, client_for):
    pk = planned_user.pk
    Donation.objects.create(user=planned_user, amount=5, message="from Sam, love the app")
    c = client_for(planned_user)
    r = c.post(reverse("delete_account"), {"confirm": "on", "password": "a-long-test-password"})
    assert r.status_code == 302
    assert not User.objects.filter(pk=pk).exists()
    assert not ScheduledSession.objects.filter(user_id=pk).exists()
    assert not SetResult.objects.filter(attempt__session__user_id=pk).exists()
    d = Donation.objects.get()
    assert d.user is None and d.message == ""
    assert c.get(reverse("today")).status_code == 302  # signed out


@pytest.mark.django_db
def test_security_headers(planned_user, client_for):
    r = client_for(planned_user).get(reverse("today"))
    csp = r["Content-Security-Policy"]
    assert "script-src 'self'" in csp and "frame-ancestors 'none'" in csp and "unsafe-inline" not in csp.split("script-src")[1].split(";")[0]
    assert r["Cache-Control"] == "no-store, private" and r["X-Frame-Options"] == "DENY"
    assert "Permissions-Policy" in r
