"""Transactional email. Plain text only: no tracking pixels, no remote images, no health details."""
from django.conf import settings
from django.core import signing
from django.core.mail import EmailMessage, send_mail
from django.template.loader import render_to_string
from django.urls import reverse

VERIFY_SALT = "p12-verify-email"
VERIFY_MAX_AGE = 3 * 24 * 3600


def verify_token(user):
    return signing.dumps({"u": user.pk, "e": user.email}, salt=VERIFY_SALT)


def read_verify_token(token):
    """Returns (user_pk, email) or None for a bad or expired token."""
    try:
        data = signing.loads(token, salt=VERIFY_SALT, max_age=VERIFY_MAX_AGE)
        return int(data["u"]), str(data["e"])
    except (signing.BadSignature, KeyError, TypeError, ValueError):
        return None


UNSUB_SALT = "p12-unsubscribe"


def unsubscribe_token(user):
    return signing.dumps({"u": user.pk}, salt=UNSUB_SALT)


def read_unsubscribe_token(token):
    try:
        return int(signing.loads(token, salt=UNSUB_SALT)["u"])
    except (signing.BadSignature, KeyError, TypeError, ValueError):
        return None


def absolute(path):
    return settings.PUBLIC_BASE_URL + path


def send(template, user, subject, **context):
    body = render_to_string(f"project12/email/{template}.txt", {"user": user, **context})
    return send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [user.email])


def send_verification(user):
    link = absolute(reverse("verify_email", args=[verify_token(user)]))
    return send("verify", user, "Confirm your email for Project12", link=link)


def send_optional(template, user, subject, **context):
    """Opt-in email (reminders, weekly summary): carries a one-click unsubscribe link and RFC 8058 headers."""
    unsub = absolute(reverse("unsubscribe", args=[unsubscribe_token(user)]))
    body = render_to_string(f"project12/email/{template}.txt", {"user": user, "unsubscribe_link": unsub, **context})
    msg = EmailMessage(subject, body, settings.DEFAULT_FROM_EMAIL, [user.email],
                       headers={"List-Unsubscribe": f"<{unsub}>", "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"})
    return msg.send()
