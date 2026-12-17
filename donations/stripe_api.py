"""Minimal Stripe Checkout client over HTTPS, ported from FleetLeaks' fl_donate_create_session / fl_donate_webhook.

No Stripe SDK: one form-encoded POST and an HMAC check. Unlike the original, an unset webhook secret refuses
every event, and the signature timestamp must be within the tolerance window (replay protection).
"""
import hashlib
import hmac
import time

import requests
from django.conf import settings

API = "https://api.stripe.com/v1/checkout/sessions"
TOLERANCE_S = 300


class StripeError(Exception):
    pass


def form_body(data, prefix=""):
    """Nested dict/list -> Stripe's bracketed form keys (fl_donate_build_stripe_body)."""
    out = {}
    items = data.items() if isinstance(data, dict) else enumerate(data)
    for k, v in items:
        key = f"{prefix}[{k}]" if prefix else str(k)
        if isinstance(v, (dict, list)):
            out.update(form_body(v, key))
        elif isinstance(v, bool):
            out[key] = "true" if v else "false"
        else:
            out[key] = v
    return out


def create_checkout(donation, success_url, cancel_url):
    price = {"currency": donation.currency.lower(), "unit_amount": donation.amount * 100,
             "product_data": {"name": "Project12 monthly support" if donation.is_recurring else "Project12 support"}}
    if donation.is_recurring:
        price["recurring"] = {"interval": "month"}
    args = {"mode": "subscription" if donation.is_recurring else "payment", "success_url": success_url,
            "cancel_url": cancel_url, "line_items": [{"price_data": price, "quantity": 1}],
            "metadata": {"donation_id": donation.pk}}
    try:
        # One Stripe session per donation row, even if this call is retried after a timeout.
        r = requests.post(API, data=form_body(args), auth=(settings.STRIPE_SECRET_KEY, ""), timeout=20,
                          headers={"Idempotency-Key": f"project12-donation-{donation.pk}"})
        body = r.json()
    except (requests.RequestException, ValueError) as e:
        raise StripeError("Payment service unavailable") from e
    if "error" in body or "url" not in body:
        raise StripeError(body.get("error", {}).get("message", "Payment error"))
    return body["id"], body["url"]


def verify_signature(payload: bytes, header: str, secret: str, now=None) -> bool:
    if not secret or not header:
        return False
    parts = {}
    for item in header.split(","):
        k, _, v = item.partition("=")
        parts.setdefault(k.strip(), []).append(v.strip())
    try:
        ts = int(parts.get("t", [""])[0])
    except ValueError:
        return False
    if abs((now or time.time()) - ts) > TOLERANCE_S:
        return False
    expected = hmac.new(secret.encode(), f"{ts}.".encode() + payload, hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(expected, sig) for sig in parts.get("v1", []))


def matches(donation, session):
    """The Checkout session Stripe reports is the one this donation asked for: same id, amount, currency and mode."""
    mode = "subscription" if donation.is_recurring else "payment"
    return (session.get("id") == donation.stripe_session_id and session.get("mode") == mode
            and session.get("amount_total") == donation.amount * 100
            and str(session.get("currency", "")).lower() == donation.currency.lower())
