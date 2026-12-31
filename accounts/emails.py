"""Transactional email: plain text plus an HTML alternative from one layout (templates/project12/email/base.html).
No tracking pixels, no webfonts, no health details. The logo is the only remote image."""
from urllib.parse import urlsplit

from django.conf import settings
from django.core import signing
from django.core.mail import EmailMultiAlternatives
from django.templatetags.static import static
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


def layout_context():
    """What the HTML layout needs besides the message itself: absolute links, since email has no base URL."""
    return {"site_url": absolute("/"), "site_host": urlsplit(settings.PUBLIC_BASE_URL).netloc or settings.PUBLIC_BASE_URL,
            "logo_url": absolute(static("project12/img/email-mark.png"))}


def build(template, user, subject, headers=None, reply_to=None, **context):
    ctx = {"user": user, "subject": subject, **layout_context(), **context}
    msg = EmailMultiAlternatives(subject, render_to_string(f"project12/email/{template}.txt", ctx),
                                 settings.DEFAULT_FROM_EMAIL, [user.email], headers=headers, reply_to=reply_to)
    msg.attach_alternative(render_to_string(f"project12/email/{template}.html", ctx), "text/html")
    return msg


def send(template, user, subject, **context):
    return build(template, user, subject, **context).send()


def send_verification(user):
    link = absolute(reverse("verify_email", args=[verify_token(user)]))
    return send("verify", user, "Confirm your email for Project12", link=link)


def send_optional(template, user, subject, headers=None, **context):
    """Opt-in email (reminders, weekly summary): carries a one-click unsubscribe link and RFC 8058 headers."""
    unsub = absolute(reverse("unsubscribe", args=[unsubscribe_token(user)]))
    headers = {**(headers or {}), "List-Unsubscribe": f"<{unsub}>", "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"}
    return build(template, user, subject, headers=headers, unsubscribe_link=unsub, **context).send()
