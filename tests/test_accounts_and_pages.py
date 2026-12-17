import re
import time
import hmac
import hashlib

import pytest
from django.core import mail
from django.core.management import call_command
from django.test import Client, override_settings
from django.urls import reverse

from accounts.models import EmailDelivery, User
from donations.stripe_api import verify_signature


@pytest.mark.django_db
def test_signup_verify_onboard_today(catalog):
    c = Client()
    r = c.post(reverse("signup"), {"display_name": "Sam", "email": "Sam@Example.com", "password1": "correct horse battery",
                                     "accept_terms": "on"})
    assert r.status_code == 302
    assert c.get(reverse("today"))["Location"] == reverse("verify_sent")
    link = re.search(r"https?://\S+/verify/\S+/", mail.outbox[0].body).group(0)
    c.get(link[link.index("/account"):])
    assert User.objects.get(email="sam@example.com").email_verified_at
    steps = [{"current_pullups": 0}, {"goal_pullups": 12, "target_mode": "none"}, {"session_minutes": 15},
             {"strength_days": ["mon", "wed", "fri"]}, {"equipment": ["low_bar", "band"]}, {"safety_overhead": "yes"}, {}]
    for i, data in enumerate(steps, start=1):
        r = c.post(reverse("onboarding"), {"step": i, "next": "1", "tz": "Europe/Kyiv", **data})
    assert r["Location"] == reverse("today")
    u = User.objects.get(email="sam@example.com")
    assert u.profile.gentle_start and u.profile.timezone == "Europe/Kyiv"
    assert not u.sessions.filter(attempts__exercise__overhead=True).exists()
    assert c.get(reverse("today")).status_code == 200


@pytest.mark.django_db
def test_onboarding_blocks_back_to_back(user):
    user.profile.onboarded_at = None
    c = Client(); c.force_login(user)
    r = c.post(reverse("onboarding"), {"step": 4, "next": "1", "strength_days": ["sun", "mon", "wed"]})
    assert r.context["step"] == 4 and r.context["back_to_back"]


@pytest.mark.django_db
def test_password_reset_does_not_enumerate(user):
    c = Client()
    r1 = c.post(reverse("password_reset"), {"email": "nobody@example.com"})
    r2 = c.post(reverse("password_reset"), {"email": user.email})
    assert r1["Location"] == r2["Location"] and len(mail.outbox) == 1


@pytest.mark.django_db
def test_all_pages_render(planned_user):
    c = Client()
    for name in ["home", "program", "exercises", "equipment", "privacy", "safety", "terms", "login", "signup", "password_reset"]:
        assert c.get(reverse(name)).status_code == 200, name
    assert c.get(reverse("exercise", args=["low-bar-row"])).status_code == 200
    assert c.get("/health").json() == {"ok": True}
    c.force_login(planned_user)
    for name in ["today", "plan", "progress", "history", "profile", "settings_goal", "settings_equipment",
                 "settings_schedule", "settings_reminders", "delete_account", "data:home", "data:schema"]:
        assert c.get(reverse(name)).status_code == 200, name
    s = planned_user.sessions.order_by("date").first()
    a = s.attempts.first()
    for name, pk in [("workouts:attempt", a.pk), ("workouts:swap", a.pk), ("workouts:recap", s.pk),
                     ("schedule:cant_train", s.pk), ("workouts:edit_attempt", a.pk)]:
        assert c.get(reverse(name, args=[pk])).status_code == 200, name
    r = c.get(reverse("progress"))
    assert b"Cache-Control" not in r.content and r["Cache-Control"] == "no-store, private"


@pytest.mark.django_db
def test_unreviewed_videos_never_reach_pages(user):
    call_command("load_catalog")
    page = Client().get(reverse("exercise", args=["low-bar-row"])).content.decode()
    assert "data-p12-video" not in page and "video not available yet" in page


@pytest.mark.django_db
def test_reminders_once_per_day(planned_user):
    p = planned_user.profile
    p.reminder_enabled = True
    p.reminder_time = "05:00"
    p.save()
    from training.models import ScheduledSession
    s, _ = ScheduledSession.objects.get_or_create(user=planned_user, date=p.today(), defaults=dict(
        plan_version=planner_version(planned_user), kind="mobility", title="Mobility", week=1, day_number=1, seq=99))
    s.status, s.started_at = "planned", None
    s.save()
    with override_settings():
        call_command("send_reminders")
        call_command("send_reminders")
    hour = p.local_now().time()
    expected = 0 if hour.hour < 5 or (hour.hour, hour.minute) >= (21, 30) else 1
    assert EmailDelivery.objects.filter(kind="reminder").count() == expected
    assert len([m for m in mail.outbox if "session" in m.subject]) == expected


def planner_version(u):
    from training import planner
    return planner.latest_version(u)


def test_stripe_signature():
    payload, secret, ts = b'{"a":1}', "whsec_test", int(time.time())
    sig = hmac.new(secret.encode(), f"{ts}.".encode() + payload, hashlib.sha256).hexdigest()
    assert verify_signature(payload, f"t={ts},v1={sig}", secret)
    assert not verify_signature(payload, f"t={ts},v1={sig}", "")
    assert not verify_signature(payload + b" ", f"t={ts},v1={sig}", secret)
    assert not verify_signature(payload, f"t={ts - 900},v1={sig}", secret)
