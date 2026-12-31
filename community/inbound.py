"""Answers by email (docs/COMMUNITY.md, "Answering by email"). Resend receives them and calls `webhook`.

Two things have to be right, and neither is enough alone. The address says which member and which topic: it's secret, was sent to that member only, and
stops with their choice, their access, another account address, or after a time. And the email must really come from that member's own account address: the sender is
compared, and the receiving server must have found that the sender's domain vouches for it (`vouched`). Everything else is thrown away, unread and
without an answer to whoever sent it. What passes goes through services.reply, with the same rules as the page."""
import base64
import binascii
import hashlib
import hmac
import json
import logging
import re
import time
import uuid
from email.utils import getaddresses, parseaddr

import requests
from django.conf import settings
from django.db import IntegrityError, transaction
from django.http import Http404, HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from accounts import emails, terms
from core.ratelimit import rate_limited

from . import by_mail, kinds, services
from .models import Received

log = logging.getLogger("project12.community")
API = "https://api.resend.com/emails/receiving/"
TOLERANCE_S = 300
MOST_BYTES = 5 * 1024 * 1024  # of one email as Resend gives it. Attachments aren't in there
KEY = re.compile(r"reply-([0-9a-f]{40})")
NUMBER = re.compile(r"[A-Za-z0-9-]{8,64}")


class Later(Exception):
    """It couldn't be looked at now. Resend sends it again."""


class Drop(Exception):
    """Not an answer we take. The message is for the log and names nobody."""


def signed(body, headers, now=None):
    """Whether Resend sent this: HMAC-SHA256 over number, time and the exact bytes (the Svix scheme)."""
    number, at, given = (headers.get(f"svix-{x}", "") for x in ("id", "timestamp", "signature"))
    if not (number and given and re.fullmatch(r"[0-9]{1,12}", at)) or abs((now or time.time()) - int(at)) > TOLERANCE_S:
        return False
    try:
        secret = base64.b64decode(settings.P12_REPLY_WEBHOOK_SECRET.removeprefix("whsec_"), validate=True)
    except (binascii.Error, ValueError):
        secret = b""
    if len(secret) < 16:
        log.error("P12_REPLY_WEBHOOK_SECRET isn't a signing secret of Resend")
        return False
    right = base64.b64encode(hmac.new(secret, f"{number}.{at}.".encode() + body, hashlib.sha256).digest())
    return any(hmac.compare_digest(right, s[3:].encode()) for s in given.split() if s.startswith("v1,"))


@csrf_exempt  # the signature is the credential
@require_POST
def webhook(request):
    if not by_mail.is_on():
        raise Http404
    body = request.body
    if not signed(body, request.headers):
        return HttpResponse(status=401)
    try:
        event = json.loads(body)
        data = event["data"] if event["type"] == "email.received" else None
        if data is not None:
            take(data)
    except (ValueError, KeyError, TypeError, AttributeError):
        log.warning("community mail: a notice that can't be read")
    except Drop as e:
        log.info("community mail: %s", e)
    except Later as e:
        log.warning("community mail: %s", e)
        return HttpResponse(status=503)
    return HttpResponse(status=200)  # the same whatever became of it


def _listed(value):
    return [v for v in (value if isinstance(value, list) else [value]) if isinstance(v, str)]


def key_in(data):
    """The one address of ours that it was sent to."""
    found = set()
    for _, address in getaddresses([a for field in ("to", "cc", "bcc", "received_for") for a in _listed(data.get(field))]):
        name, _, domain = address.strip().lower().rpartition("@")
        if domain == settings.P12_REPLY_DOMAIN and (m := KEY.fullmatch(name)):
            found.add(m[1])
    if len(found) != 1:
        raise Drop("not one address of ours")
    return found.pop()


def fetch(number):
    """The email itself. The notice doesn't have what was written."""
    try:
        with requests.get(API + number, headers={"Authorization": f"Bearer {settings.P12_REPLY_API_KEY}", "User-Agent": "Project12"}, timeout=(5, 10), allow_redirects=False, stream=True) as r:
            if r.status_code != 200:
                raise Later(f"Resend answered {r.status_code}")
            raw = b""
            for part in r.iter_content(65536):
                raw += part
                if len(raw) > MOST_BYTES:
                    raise Drop("too big")
    except requests.RequestException as e:
        raise Later(f"Resend can't be reached: {type(e).__name__}") from e
    try:
        found = json.loads(raw)
    except ValueError as e:
        raise Later("Resend's answer can't be read") from e
    if not isinstance(found, dict):
        raise Later("Resend's answer can't be read")
    return found


def headers_of(message):
    """{name: [values]}, whichever way they are written."""
    given, out = message.get("headers"), {}
    pairs = given.items() if isinstance(given, dict) else [(h.get("name"), h.get("value")) for h in given if isinstance(h, dict)] if isinstance(given, list) else ()
    for name, value in pairs:
        if isinstance(name, str):
            out.setdefault(name.strip().lower(), []).extend(_listed(value))
    return out


def vouched(checked):
    """What Resend's own server found, never what the email says of itself. DMARC "pass" is enough. "gray" is what a domain without a policy gets, or
    with p=none, as gmail.com and outlook.com have: then the domain's own signature must be right. Resend says DKIM "pass" only when the domain that signed
    is the sender's. SPF alone never counts, because it can be right for another domain."""
    if not isinstance(checked, dict):
        return False
    return checked.get("dmarc") == "pass" or checked.get("dmarc") == "gray" and checked.get("dkim") == "pass"


def comes_from(message, headers, user):
    """Whether it's from this account's address, and its domain vouches for that. Anything unclear is a no."""
    if not vouched(message.get("authentication")):
        return False
    for given in (_listed(message.get("from")), headers.get("from", [])):
        people = getaddresses(given)
        if len(given) != 1 or len(people) != 1 or people[0][1].strip().lower() != user.email.strip().lower():
            return False
    return True


def automatic(headers):
    """Written by a program: an "out of office", a mailing list, a delivery report."""
    first = lambda name: (headers.get(name) or [""])[0].strip().lower()  # noqa: E731
    return (first("auto-submitted") not in ("", "no") or first("precedence") in ("bulk", "junk", "list", "auto_reply") or first("return-path") == "<>"
            or any(headers.get(n) for n in ("list-id", "x-autoreply", "x-autorespond", "x-auto-reply")) or first("content-type").startswith("multipart/report"))


ENDS = re.compile(r"^\s*(?:>|--\s*$|_{10,}\s*$|-{3,}.*(?:original|forwarded).*-{3,}|(?:sent from (?:my|outlook|mail|yahoo|proton|the)|get outlook for)\b)", re.I)
HEAD = re.compile(r"^\s*(?:from|von|de|da|van|od)\s*:.*@", re.I)
BEFORE = re.compile(r"project12|\d{4}|\d{1,2}:\d\d", re.I)


def words(text):
    """Only what was written now. The email that was answered has other people's words, and must never be posted: it's cut at the first sign of it.
    Too much cut is better than too much posted."""
    ours = (parseaddr(settings.DEFAULT_FROM_EMAIL)[1].lower(), settings.P12_REPLY_DOMAIN)
    lines, end = (text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\u00a0", " ").replace("\u200b", "").split("\n"), None
    for i, line in enumerate(lines):
        low = " ".join(line.lower().split())
        if ENDS.match(line) or HEAD.match(line) or by_mail.MARK.lower() in low or any(o and o in low for o in ours):
            end = i
            break
    if end is not None:
        lines = lines[:end]
        # "On Wed, 31 Dec 2026 at 10:00, Project12" can stand right above it, in one line or two, or end with a colon above an empty line
        near = bool(lines and lines[-1].strip())
        while lines and not lines[-1].strip():
            lines.pop()
        for _ in range(2):
            if lines and BEFORE.search(lines[-1]) and (near or lines[-1].rstrip().endswith(":")):
                lines.pop()
                near = True
    return "\n".join(x.rstrip() for x in lines).strip()


def take(data):
    number = data.get("email_id")
    if not isinstance(number, str) or not NUMBER.fullmatch(number):
        raise Drop("no number")
    row = by_mail.found(key_in(data))
    if row is None:
        raise Drop("an address that isn't valid any more, or never was")
    if Received.objects.filter(key_hash=by_mail.hashed(number)).exists():
        raise Drop("had already")
    if rate_limited("community-mail", row.member_id, 40, 3600):  # before asking Resend for it
        raise Drop("too many for one member")
    message = fetch(number)
    headers = headers_of(message)
    if automatic(headers):
        raise Drop("written by a program")
    try:
        with transaction.atomic():
            # Fetching takes a while. Who it is, and whether they still may, counts from here on: nothing read before is used
            held = by_mail.answered(row)
            if held is None:
                raise Drop("not valid any more, or the member can't come in")
            member, topic = held
            if not comes_from(message, headers, member.user):
                raise Drop("not proven to be from the member")
            for name in {number, (headers.get("message-id") or [number])[0]}:  # the same email can come twice under two numbers
                Received.objects.create(key_hash=by_mail.hashed(name if name == number else f"{member.pk}:{name}"))
            why = _post(member, topic, message)
    except IntegrityError as e:
        raise Drop("had already") from e
    if why:
        refused(member, topic, why)


def _post(member, topic, message):
    """Why it wasn't posted, in words for its author, or ""."""
    try:
        if not terms.accepted(member.user):
            raise services.Refused("Project12 has new terms. Open the app and accept them first.")
        text = words(message.get("text") if isinstance(message.get("text"), str) else "")
        if not text:
            raise services.Refused("We found no text in it. Perhaps it had only a picture, or the text stood below the old email. Write above the old text, and try again.")
        services.reply(member.user, member.space, topic.uid, text, uuid.uuid4(), by_mail=True)
    except services.Limited:
        return "Open the topic. It shows whether you can post there right now."
    except services.Refused as e:
        return str(e)
    except services.NoEntry:
        log.info("community mail: the topic isn't there for the member any more")
    return ""


def refused(member, topic, why):
    """Only to somebody who is proven to have sent it, and seldom."""
    user = member.user
    if rate_limited("community-mail-back", member.pk, 3, 24 * 3600):
        return
    kind, subject = kinds.of(member.space), "Your answer wasn't posted"
    facts = {"why": why, "headers": by_mail.QUIET, "link": kind.address(member.space, "topic", user, topic.uid), "settings_link": kind.address(member.space, "settings", user)}
    try:
        if not kind.letter(user, member.space, "refused", **facts):
            emails.send_optional("community_refused", user, subject, **facts)
    except Exception:  # noqa: BLE001 - the answer is dealt with; only this note is lost
        log.exception("community mail: the note about an answer that wasn't posted couldn't be sent")
