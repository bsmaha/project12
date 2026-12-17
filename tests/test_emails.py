"""Transactional email: one HTML layout plus the plain-text body, for every message (issue #17)."""
import re

import pytest
from django.core import mail
from django.core.management import call_command
from django.test import Client
from django.urls import reverse

from accounts import emails


def html_of(msg):
    (html, mimetype), = msg.alternatives
    assert mimetype == "text/html"
    return html


def links(text):
    return set(re.findall(r'https?://[^\s"<]+', text))


@pytest.mark.django_db
def test_verification_is_multipart_with_same_link_and_escaped_name(user, settings):
    settings.PUBLIC_BASE_URL = "https://project12.example"
    user.display_name = '<b>Sam</b> & "co"'
    emails.send_verification(user)
    msg = mail.outbox[-1]
    html = html_of(msg)
    verify = re.search(r"https://\S+/account/verify/\S+/", msg.body).group(0)
    assert verify in html  # same token URL in both parts
    assert "works for 3 days" in msg.body and "works for 3 days" in html
    assert "<b>Sam</b>" not in html and "&lt;b&gt;Sam&lt;/b&gt;" in html
    assert 'src="https://project12.example/static/project12/img/email-mark' in html
    assert all(u.startswith("https://project12.example/") for u in links(html))  # absolute, on our site only
    assert "<script" not in html.lower() and "@font-face" not in html


@pytest.mark.django_db
def test_password_reset_link_is_absolute_and_the_same_in_html(user, settings):
    settings.PUBLIC_BASE_URL = "https://project12.example"
    Client().post(reverse("password_reset"), {"email": user.email})
    msg = mail.outbox[-1]
    reset = re.search(r"https://\S+/account/reset/\S+/\S+/", msg.body).group(0)
    assert reset in html_of(msg) and "one hour" in html_of(msg)
    assert msg.subject == "Reset your Project12 password"


@pytest.mark.django_db
@pytest.mark.parametrize("template", ["reminder", "weekly"])
def test_optional_emails_keep_unsubscribe_header_and_visible_links(user, settings, template):
    settings.PUBLIC_BASE_URL = "https://project12.example"
    ctx = {"reminder": dict(title="Strength A", minutes=15),
           "weekly": dict(done=2, partial=1, planned=3, next_planned=3)}[template]
    settings_link = emails.absolute(reverse("settings_reminders"))
    emails.send_optional(template, user, "Subject", link=emails.absolute(reverse("today")),
                         settings_link=settings_link, **ctx)
    msg = mail.outbox[-1]
    unsub = msg.extra_headers["List-Unsubscribe"].strip("<>")
    assert msg.extra_headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    for part in (msg.body, html_of(msg)):
        assert unsub in part and settings_link in part
    assert Client().post(unsub[len(settings.PUBLIC_BASE_URL):], {"List-Unsubscribe": "One-Click"}).status_code == 200
    user.profile.refresh_from_db()
    assert not user.profile.reminder_enabled


def test_email_samples_render_every_message_with_synthetic_links(tmp_path, settings):
    settings.PUBLIC_BASE_URL = "https://project12.example"
    call_command("email_samples", str(tmp_path))
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == sorted(f"{n}.{ext}" for n in ("verify", "password_reset", "reminder", "weekly")
                           for ext in ("html", "txt"))
    assert all("Project12" in p.read_text() and "https://" in p.read_text() for p in tmp_path.glob("*.html"))
