"""Pairing, device tokens and the import of Health Connect samples. All writes are atomic and scoped to one user.

Imported data is read-only reference for the user. It never changes a plan, an adjustment or a training load: no
module outside this app reads it except export and account deletion."""
import datetime as dt
import hashlib
import re
import secrets
from collections import Counter, defaultdict

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .models import Device, HealthSample, PairingCode

SCHEMA = "project12.health.v1"
MAX_BATCH = 500
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I
CODE_LENGTH = 8
CODE_MINUTES = 10
TOKEN_PREFIX = "p12d_"
MAX_AGE_DAYS = 400
RECORD_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
PACKAGE = re.compile(r"^[A-Za-z0-9._]{1,255}$")
TYPES = {"sleep_session": "sleep", "resting_heart_rate": "resting_hr"}


class Invalid(Exception):
    pass


def _hash(secret):
    return hashlib.sha256(secret.encode()).hexdigest()


def _normal_code(code):
    return re.sub(r"[\s-]", "", (code or "")).upper()


# ---- pairing ---------------------------------------------------------------------------------------------------------

@transaction.atomic
def new_pairing_code(user):
    """Returns the code to show once. Any earlier unused code of this user stops working."""
    PairingCode.objects.filter(user=user, used_at__isnull=True).delete()
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
    PairingCode.objects.create(user=user, code_hash=_hash(code),
                               expires_at=timezone.now() + dt.timedelta(minutes=CODE_MINUTES))
    return f"{code[:4]}-{code[4:]}"


@transaction.atomic
def pair(code, name):
    """Exchange a valid unused code for a device token (shown once). Raises Invalid."""
    pc = (PairingCode.objects.select_for_update().select_related("user")
          .filter(code_hash=_hash(_normal_code(code)), used_at__isnull=True, expires_at__gt=timezone.now()).first())
    if pc is None or not pc.user.is_active:
        raise Invalid("That code is wrong or has expired. Make a new one on the website.")
    pc.used_at = timezone.now()
    pc.save(update_fields=["used_at"])
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    device = Device.objects.create(user=pc.user, name=(name or "Android phone").strip()[:60] or "Android phone",
                                   token_hash=_hash(token))
    return device, token


def device_for_token(token):
    if not token or not token.startswith(TOKEN_PREFIX):
        return None
    d = (Device.objects.select_related("user").filter(token_hash=_hash(token), revoked_at__isnull=True,
                                                     user__is_active=True).first())
    if d is not None and (d.last_seen_at is None or timezone.now() - d.last_seen_at > dt.timedelta(minutes=5)):
        Device.objects.filter(pk=d.pk).update(last_seen_at=timezone.now())
    return d


def revoke(device):
    Device.objects.filter(pk=device.pk, revoked_at__isnull=True).update(revoked_at=timezone.now())


# ---- import ----------------------------------------------------------------------------------------------------------

def _when(value, field):
    t = parse_datetime(value) if isinstance(value, str) else None
    if t is None or t.tzinfo is None:
        raise Invalid(f"{field} must be an ISO 8601 time with a UTC offset")
    now = timezone.now()
    if t > now + dt.timedelta(days=1) or t < now - dt.timedelta(days=MAX_AGE_DAYS):
        raise Invalid(f"{field} is outside the accepted range")
    return t


def _clean(item, tz):
    if not isinstance(item, dict):
        raise Invalid("each sample must be an object")
    kind = TYPES.get(item.get("type"))
    if kind is None:
        raise Invalid("type must be sleep_session or resting_heart_rate")
    rid, source = item.get("id"), item.get("source")
    if not isinstance(rid, str) or not RECORD_ID.match(rid):
        raise Invalid("id must be the Health Connect record id")
    if not isinstance(source, str) or not PACKAGE.match(source):
        raise Invalid("source must be the data origin package name")
    modified = _when(item["last_modified"], "last_modified") if item.get("last_modified") else None
    if kind == "sleep":
        start, end = _when(item.get("start"), "start"), _when(item.get("end"), "end")
        if not dt.timedelta(minutes=1) <= end - start <= dt.timedelta(hours=24):
            raise Invalid("a sleep session must last between 1 minute and 24 hours")
        value = int((end - start).total_seconds() // 60)
        local_date = end.astimezone(tz).date()
    else:
        start, end = _when(item.get("time"), "time"), None
        bpm = item.get("bpm")
        if not isinstance(bpm, int) or isinstance(bpm, bool) or not 25 <= bpm <= 250:
            raise Invalid("bpm must be a whole number from 25 to 250")
        value = bpm
        local_date = start.astimezone(tz).date()
    return {"kind": kind, "external_id": rid, "source": source, "start": start, "end": end, "value": value,
            "local_date": local_date, "last_modified": modified}


def ingest(device, payload):
    """Upsert a batch. Idempotent: the same batch twice changes nothing. Invalid items are reported, not stored;
    valid ones are stored in one transaction. Returns a summary dict. Raises Invalid for an unusable batch."""
    if not isinstance(payload, dict) or payload.get("schema") != SCHEMA:
        raise Invalid(f'schema must be "{SCHEMA}"')
    items = payload.get("samples")
    if not isinstance(items, list) or len(items) > MAX_BATCH:
        raise Invalid(f"samples must be a list of at most {MAX_BATCH}")
    user = device.user
    tz = user.profile.tz
    rejected, clean = [], {}
    for i, item in enumerate(items):
        try:
            c = _clean(item, tz)
        except (Invalid, KeyError, TypeError, ValueError) as e:
            rejected.append({"index": i, "reason": str(e) if isinstance(e, Invalid) else "malformed sample"})
            continue
        clean[(c["kind"], c["external_id"])] = c  # a record repeated inside one batch counts once (last wins)
    counts = Counter()
    with transaction.atomic():
        d = Device.objects.select_for_update().get(pk=device.pk)
        if d.revoked_at is not None:
            raise Invalid("This device was disconnected.")
        existing = {(s.kind, s.external_id): s for s in HealthSample.objects.select_for_update().filter(
            user=user, external_id__in=[k[1] for k in clean])}
        for key, c in clean.items():
            s = existing.get(key)
            if s is None:
                HealthSample.objects.create(user=user, device=d, **c)
                counts["created"] += 1
                continue
            same = all(getattr(s, f) == c[f] for f in ("source", "start", "end", "value", "local_date"))
            stale = c["last_modified"] and s.last_modified and c["last_modified"] < s.last_modified
            if same or stale:
                counts["unchanged"] += 1
                continue
            for f, v in c.items():
                setattr(s, f, v)
            s.device = d
            s.save()
            counts["updated"] += 1
        d.last_sync_at = timezone.now()
        d.save(update_fields=["last_sync_at"])
    return {"received": len(items), "created": counts["created"], "updated": counts["updated"],
            "unchanged": counts["unchanged"] + (len(items) - len(rejected) - len(clean)), "rejected": rejected}


@transaction.atomic
def delete_all(user):
    """Delete every imported sample. Paired devices stay paired unless the user also disconnects them."""
    return HealthSample.objects.filter(user=user).delete()[0]


# ---- reading ---------------------------------------------------------------------------------------------------------

def nightly(user, days=14):
    """One row per local date, newest first: sleep minutes and resting heart rate, each from ONE source (the source
    with the most records of that kind in the window), so two apps reporting the same night are never added up.
    A date with no record shows nothing: missing data is never treated as zero."""
    today = user.profile.today()
    since = today - dt.timedelta(days=days - 1)
    rows = list(HealthSample.objects.filter(user=user, local_date__gte=since).order_by("start"))
    preferred = {}
    for kind in ("sleep", "resting_hr"):
        c = Counter(s.source for s in rows if s.kind == kind)
        preferred[kind] = c.most_common(1)[0][0] if c else None
    by_date = defaultdict(dict)
    for s in rows:
        if s.source != preferred[s.kind]:
            by_date[s.local_date].setdefault("other_sources", set()).add(s.source)
            continue
        if s.kind == "sleep":
            by_date[s.local_date]["sleep_minutes"] = by_date[s.local_date].get("sleep_minutes", 0) + s.value
        else:
            by_date[s.local_date]["resting_hr"] = s.value  # the latest reading of the day
    out = []
    for i in range(days):
        d = today - dt.timedelta(days=i)
        r = by_date.get(d, {})
        m = r.get("sleep_minutes")
        out.append({"date": d, "sleep_minutes": m, "sleep_text": f"{m // 60} h {m % 60:02d} min" if m is not None else "",
                    "resting_hr": r.get("resting_hr"),
                    "other_sources": sorted(r.get("other_sources", ()))})
    return out, preferred


def export_rows(user):
    return [{"type": "sleep_session" if s.kind == "sleep" else "resting_heart_rate", "id": s.external_id,
             "source": s.source, "start": s.start.isoformat(), "end": s.end.isoformat() if s.end else None,
             "value": s.value, "unit": "minutes" if s.kind == "sleep" else "bpm", "local_date": s.local_date.isoformat(),
             "device": s.device.name if s.device else None}
            for s in HealthSample.objects.filter(user=user).select_related("device").order_by("start")]
