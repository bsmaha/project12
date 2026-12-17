"""Regressions for the owner's review of PR #3: verification, signup bootstrap, proxy host, Stripe webhook."""
import hashlib
import hmac
import json
import time
from unittest import mock

import pytest
from django.core import signing
from django.core.management import CommandError, call_command
from django.test import Client, override_settings
from django.urls import reverse

from accounts import emails
from accounts.models import User
from conftest import make_user
from donations.models import Donation


def unverified(email="new@example.com"):
    from accounts.models import Profile
    u = User.objects.create_user(email, "a-long-test-password", display_name="New")
    Profile.objects.create(user=u)
    return u


def path(token):
    return reverse("verify_email", args=[token])


# ---- one-time email verification --------------------------------------------------------------------------------------

@pytest.mark.django_db
def test_verify_link_confirms_once_and_never_signs_in():
    u = unverified()
    token = emails.verify_token(u)
    c = Client()
    r = c.get(path(token))
    assert r["Location"] == reverse("login")
    assert "_auth_user_id" not in c.session  # an anonymous visitor is not logged in by the link
    u.refresh_from_db()
    assert u.email_verified_at
    again = Client().get(path(token))  # reuse: dead
    assert again.status_code == 400 and "_auth_user_id" not in again.client.session


@pytest.mark.django_db
def test_verify_link_for_another_account_is_refused():
    a, b = make_user("a@example.com"), unverified("b@example.com")
    c = Client()
    c.force_login(a)
    assert c.get(path(emails.verify_token(b))).status_code == 400
    b.refresh_from_db()
    assert b.email_verified_at is None
    assert int(c.session["_auth_user_id"]) == a.pk  # still the same account


@pytest.mark.django_db
def test_verify_link_expires():
    u = unverified()
    token = emails.verify_token(u)
    with mock.patch("accounts.emails.signing.loads", side_effect=signing.SignatureExpired("old")):
        assert Client().get(path(token)).status_code == 400
    u.refresh_from_db()
    assert u.email_verified_at is None


# ---- signup closed, owner bootstrap ------------------------------------------------------------------------------------

@pytest.mark.django_db
@override_settings(PROJECT12_SIGNUP_OPEN=False)
def test_closed_signup_refuses_and_create_owner_works():
    r = Client().post(reverse("signup"), {"display_name": "X", "email": "x@example.com", "password1": "correct horse battery"})
    assert r.status_code == 403 and not User.objects.filter(email="x@example.com").exists()
    with mock.patch("getpass.getpass", side_effect=["correct horse battery", "correct horse battery"]):
        call_command("create_owner", "--email", "Owner@Example.com", "--name", "Owner", "--staff")
    u = User.objects.get(email="owner@example.com")
    assert u.email_verified_at and u.is_staff and u.check_password("correct horse battery") and u.profile
    with mock.patch("getpass.getpass", side_effect=["x", "x"]), pytest.raises(CommandError):
        call_command("create_owner", "--email", "owner@example.com")  # never overwrites


def test_signup_closed_by_default_in_production(monkeypatch):
    import importlib
    import config.settings as s
    monkeypatch.setenv("P12_SECRET_KEY", "x" * 50)
    monkeypatch.setenv("P12_TESTING", "0")
    monkeypatch.delenv("P12_SIGNUP_OPEN", raising=False)
    monkeypatch.setattr("sys.argv", ["gunicorn"])
    try:
        assert importlib.reload(s).PROJECT12_SIGNUP_OPEN is False
    finally:
        monkeypatch.undo()
        importlib.reload(s)


# ---- proxy headers ------------------------------------------------------------------------------------------------------

@pytest.mark.django_db
@override_settings(ALLOWED_HOSTS=["project12.example.com"], USE_X_FORWARDED_HOST=True)
def test_spoofed_forwarded_host_is_rejected():
    c = Client()
    assert c.get("/health", HTTP_HOST="127.0.0.1:8412", HTTP_X_FORWARDED_HOST="project12.example.com").status_code == 200
    assert c.get("/health", HTTP_HOST="127.0.0.1:8412", HTTP_X_FORWARDED_HOST="evil.example").status_code == 400


# ---- Stripe webhook --------------------------------------------------------------------------------------------------

SECRET = "whsec_test"


def send(event):
    body = json.dumps(event).encode()
    ts = int(time.time())
    sig = hmac.new(SECRET.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    return Client().post(reverse("stripe_webhook"), body, content_type="application/json", HTTP_STRIPE_SIGNATURE=f"t={ts},v1={sig}")


def session_obj(d, **over):
    return {"id": d.stripe_session_id, "mode": "payment", "amount_total": d.amount * 100, "currency": "usd",
            "payment_status": "paid", "metadata": {"donation_id": str(d.pk)}, "payment_intent": "pi_1", **over}


@pytest.mark.django_db
@override_settings(STRIPE_WEBHOOK_SECRET=SECRET, STRIPE_SECRET_KEY="sk_test_x")
@pytest.mark.parametrize("over", [{"payment_status": "unpaid"}, {"amount_total": 100}, {"currency": "eur"},
                                  {"mode": "subscription"}, {"id": "cs_other"}])
def test_webhook_marks_paid_only_when_paid_and_matching(over):
    d = Donation.objects.create(amount=5, stripe_session_id="cs_1")
    send({"type": "checkout.session.completed", "data": {"object": session_obj(d, **over)}})
    d.refresh_from_db()
    assert d.status == "pending"


@pytest.mark.django_db
@override_settings(STRIPE_WEBHOOK_SECRET=SECRET, STRIPE_SECRET_KEY="sk_test_x")
def test_webhook_delayed_payment_then_success_and_retry_is_idempotent():
    d = Donation.objects.create(amount=5, stripe_session_id="cs_1")
    send({"type": "checkout.session.completed", "data": {"object": session_obj(d, payment_status="unpaid")}})
    d.refresh_from_db()
    assert d.status == "pending"
    for _ in range(2):
        assert send({"type": "checkout.session.async_payment_succeeded", "data": {"object": session_obj(d)}}).status_code == 200
    d.refresh_from_db()
    assert d.status == "completed"
    send({"type": "checkout.session.async_payment_failed", "data": {"object": session_obj(d)}})
    d.refresh_from_db()
    assert d.status == "completed"  # a recorded payment is never overwritten


@pytest.mark.django_db
@override_settings(STRIPE_WEBHOOK_SECRET=SECRET, STRIPE_SECRET_KEY="sk_test_x")
def test_checkout_creation_is_reused_on_double_submit():
    u = make_user("donor@example.com")
    c = Client()
    c.force_login(u)
    with mock.patch("donations.stripe_api.requests.post") as post:
        post.return_value.json.return_value = {"id": "cs_9", "url": "https://checkout.stripe.com/c/pay/cs_9"}
        for _ in range(2):
            r = c.post(reverse("donations:give"), {"amount": "5"})
            assert r["Location"] == "https://checkout.stripe.com/c/pay/cs_9"
    assert post.call_count == 1
    assert post.call_args.kwargs["headers"]["Idempotency-Key"].startswith("project12-donation-")
    assert Donation.objects.filter(user=u).count() == 1
