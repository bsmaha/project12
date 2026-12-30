"""Pairing, device tokens and the import of Health Connect samples. All writes are atomic and scoped to one user.

Imported data is read-only reference for the user. It never changes a plan, an adjustment or a training load: no
module outside this app reads it except export, account deletion and the AI context the member opted into.
Outgoing: workouts() lists the member's own Project12 workouts for the phone to write to Health Connect."""
import datetime as dt
import hashlib
import re
import secrets
from collections import Counter, defaultdict

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .models import UNITS, Device, HealthPreferences, HealthSample, PairingCode, WorkoutExport

SCHEMA = "project12.health.v1"
MAX_BATCH = 500
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I
CODE_LENGTH = 8
CODE_MINUTES = 10
TOKEN_PREFIX = "p12d_"
MAX_AGE_DAYS = 400
RECORD_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
PACKAGE = re.compile(r"^[A-Za-z0-9._]{1,255}$")
TYPES = {"sleep_session": "sleep", "resting_heart_rate": "resting_hr", "hrv_rmssd": "hrv", "weight": "weight",
         "daily_steps": "steps", "daily_heart_rate": "heart_rate", "exercise_session": "exercise"}
COMPANION_PACKAGE = "com.project12.companion"  # records it wrote itself are never imported back
DAILY_SOURCE = "health_connect"  # daily totals are Health Connect's own aggregate across apps
# Health Connect ExerciseSessionRecord.EXERCISE_TYPE_* values we name; anything else is shown as "Workout".
EXERCISE_TYPES = {0: "Workout", 2: "Badminton", 4: "Baseball", 5: "Basketball", 8: "Biking", 9: "Stationary biking",
                  10: "Boot camp", 11: "Boxing", 13: "Calisthenics", 14: "Cricket", 16: "Dancing", 25: "Elliptical",
                  26: "Exercise class", 27: "Fencing", 28: "Football", 29: "Australian football", 31: "Frisbee",
                  32: "Golf", 33: "Guided breathing", 34: "Gymnastics", 35: "Handball", 36: "HIIT", 37: "Hiking",
                  38: "Ice hockey", 39: "Ice skating", 44: "Martial arts", 46: "Paddling", 47: "Paragliding",
                  48: "Pilates", 50: "Racquetball", 51: "Rock climbing", 52: "Roller hockey", 53: "Rowing",
                  54: "Rowing machine", 55: "Rugby", 56: "Running", 57: "Treadmill running", 58: "Sailing",
                  59: "Scuba diving", 60: "Skating", 61: "Skiing", 62: "Snowboarding", 63: "Snowshoeing",
                  64: "Soccer", 65: "Softball", 66: "Squash", 68: "Stair climbing", 69: "Stair climbing machine",
                  70: "Strength training", 71: "Stretching", 72: "Surfing", 73: "Open water swimming",
                  74: "Pool swimming", 75: "Table tennis", 76: "Tennis", 78: "Volleyball", 79: "Walking",
                  80: "Water polo", 81: "Weightlifting", 82: "Wheelchair", 83: "Yoga"}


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


def _int(item, field, lo, hi):
    v = item.get(field)
    if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
        raise Invalid(f"{field} must be a whole number from {lo} to {hi}")
    return v


def _num(item, field, lo, hi):
    v = item.get(field)
    if not isinstance(v, (int, float)) or isinstance(v, bool) or not lo <= v <= hi:
        raise Invalid(f"{field} must be a number from {lo} to {hi}")
    return float(v)


def _day(item, tz):
    try:
        d = dt.date.fromisoformat(item.get("date") or "")
    except (TypeError, ValueError) as e:
        raise Invalid("date must be YYYY-MM-DD") from e
    today = timezone.now().astimezone(tz).date()
    if not today - dt.timedelta(days=MAX_AGE_DAYS) <= d <= today + dt.timedelta(days=1):
        raise Invalid("date is outside the accepted range")
    return d


def _origins(item):
    o = item.get("origins", [])
    if not isinstance(o, list) or len(o) > 20 or not all(isinstance(p, str) and PACKAGE.match(p) for p in o):
        raise Invalid("origins must be a list of package names")
    return sorted(set(o))


def _clean(item, tz):
    if not isinstance(item, dict):
        raise Invalid("each sample must be an object")
    kind = TYPES.get(item.get("type"))
    if kind is None:
        raise Invalid("type must be one of " + ", ".join(sorted(TYPES)))
    detail = {}
    if kind in ("steps", "heart_rate"):
        # One row per local day, Health Connect's own aggregate (it removes overlaps between apps), updated in place.
        local_date = _day(item, tz)
        rid, source, modified = f"daily-{kind}-{local_date.isoformat()}", DAILY_SOURCE, None
        start = dt.datetime.combine(local_date, dt.time(), tzinfo=tz)
        end = start + dt.timedelta(days=1)
        detail["origins"] = _origins(item)
        if kind == "steps":
            value = _int(item, "count", 0, 200_000)
        else:
            value = _int(item, "avg", 25, 250)
            detail.update(min=_int(item, "min", 20, 250), max=_int(item, "max", 25, 260))
            if not detail["min"] <= value <= detail["max"]:
                raise Invalid("heart rate must satisfy min <= avg <= max")
        return {"kind": kind, "external_id": rid, "source": source, "start": start, "end": end, "value": value,
                "detail": detail, "local_date": local_date, "last_modified": modified}
    rid, source = item.get("id"), item.get("source")
    if not isinstance(rid, str) or not RECORD_ID.match(rid):
        raise Invalid("id must be the Health Connect record id")
    if not isinstance(source, str) or not PACKAGE.match(source):
        raise Invalid("source must be the data origin package name")
    if source == COMPANION_PACKAGE:
        raise Invalid("records written by Project12 itself are not imported back")
    modified = _when(item["last_modified"], "last_modified") if item.get("last_modified") else None
    if kind in ("sleep", "exercise"):
        start, end = _when(item.get("start"), "start"), _when(item.get("end"), "end")
        if not dt.timedelta(minutes=1) <= end - start <= dt.timedelta(hours=24):
            raise Invalid("a session must last between 1 minute and 24 hours")
        value = int((end - start).total_seconds() // 60)
        local_date = (end if kind == "sleep" else start).astimezone(tz).date()
        if kind == "exercise":
            detail["exercise_type"] = _int(item, "exercise_type", 0, 1000)
    else:
        start, end = _when(item.get("time"), "time"), None
        local_date = start.astimezone(tz).date()
        if kind == "resting_hr":
            value = _int(item, "bpm", 25, 250)
        elif kind == "hrv":
            ms = _num(item, "rmssd_ms", 1, 200)  # Health Connect's own accepted RMSSD range
            value, detail["rmssd_ms"] = round(ms), round(ms, 2)
        else:  # weight
            value = round(_num(item, "kg", 20, 400) * 1000)
    return {"kind": kind, "external_id": rid, "source": source, "start": start, "end": end, "value": value,
            "detail": detail, "local_date": local_date, "last_modified": modified}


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
    allowed = set(HealthPreferences.of(user).read)
    rejected, clean = [], {}
    for i, item in enumerate(items):
        try:
            c = _clean(item, tz)
            if c["kind"] not in allowed:
                raise Invalid(f"{c['kind']} is switched off in Project12")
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
            same = all(getattr(s, f) == c[f] for f in ("source", "start", "end", "value", "detail", "local_date"))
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


# ---- reading ---------------------------------------------------------------------------------------------------------

SINGLE_SOURCE = ("sleep", "resting_hr", "hrv", "weight")


def _overlaps(a, b):
    """More than half of the shorter of two spans (anything with .start and .end) is shared."""
    return min(a.end, b.end) - max(a.start, b.start) > min(a.end - a.start, b.end - b.start) / 2


def _kept_workouts(rows, preferred_source, own=()):
    """Other workouts, one per real activity: when two apps recorded the same workout (overlapping by more than half
    of the shorter one), only the copy from the app with the most workouts is kept. Different workouts all count.
    A copy of a workout Project12 itself wrote to Health Connect (`own` spans; another app such as Samsung Health
    may re-save it under its own name) is dropped: it is already in Project12 as training."""
    kept = []
    for s in sorted(rows, key=lambda r: (r.source != preferred_source, r.start)):
        if not any(_overlaps(s, k) for k in kept) and not any(_overlaps(s, o) for o in own):
            kept.append(s)
    return sorted(kept, key=lambda r: r.start)


def _own_workout_spans(user, since):
    """Real spans of the workouts Project12 wrote to Health Connect (exports not deleted), from `since` on."""
    from types import SimpleNamespace
    spans = []
    for e in WorkoutExport.objects.filter(user=user, deleted=False, session__date__gte=since - dt.timedelta(days=1)
                                          ).select_related("session"):
        span = _actual_span(e.session)
        if span:
            spans.append(SimpleNamespace(start=span[0], end=span[1]))
    return spans


def exercise_label(code):
    return EXERCISE_TYPES.get(code, "Workout")


def nightly(user, days=14):
    """One row per local date, newest first. Sleep, resting heart rate, HRV and weight each come from ONE source
    (the one with the most records of that kind in the window), so two apps reporting the same thing are never added
    up. Steps and daily heart rate are Health Connect's own de-duplicated daily aggregate. A date with no record shows
    nothing: missing data is never treated as zero."""
    today = user.profile.today()
    since = today - dt.timedelta(days=days - 1)
    # One day more than is shown: a workout's other copy may have started just before midnight.
    found = list(HealthSample.objects.filter(user=user, local_date__gte=since - dt.timedelta(days=1)).order_by("start"))
    rows = [s for s in found if s.local_date >= since]
    own = _own_workout_spans(user, since)
    preferred = {}
    for kind in SINGLE_SOURCE + ("exercise",):
        c = Counter(s.source for s in rows if s.kind == kind)
        preferred[kind] = c.most_common(1)[0][0] if c else None
    # Copies are compared across dates, before the days are split: two apps can start one workout either side of midnight.
    kept = {w.pk for w in _kept_workouts([s for s in found if s.kind == "exercise"], preferred["exercise"], own)}
    by_date = defaultdict(lambda: defaultdict(list))
    for s in rows:
        if s.kind == "exercise" and s.pk not in kept:
            continue
        if s.kind in SINGLE_SOURCE and s.source != preferred[s.kind]:
            by_date[s.local_date]["other_sources"].append(s.source)
            continue
        by_date[s.local_date][s.kind].append(s)
    out = []
    for i in range(days):
        d = today - dt.timedelta(days=i)
        r = by_date.get(d, {})
        sleep = r.get("sleep")
        m = sum(x.value for x in sleep) if sleep else None
        rhr, hrv, weight = r.get("resting_hr"), r.get("hrv"), r.get("weight")
        steps, hr = r.get("steps"), r.get("heart_rate")
        workouts = r.get("exercise", [])
        out.append({
            "date": d, "sleep_minutes": m, "sleep_text": f"{m // 60} h {m % 60:02d} min" if m is not None else "",
            "resting_hr": rhr[-1].value if rhr else None,  # the latest reading of the day
            "hrv_ms": round(sum(x.detail.get("rmssd_ms", x.value) for x in hrv) / len(hrv), 1) if hrv else None,
            "weight_kg": round(weight[-1].value / 1000, 1) if weight else None,
            "steps": steps[-1].value if steps else None,
            "heart_rate": ({"avg": hr[-1].value, "min": hr[-1].detail.get("min"), "max": hr[-1].detail.get("max")}
                           if hr else None),
            "workouts": [{"type": exercise_label(w.detail.get("exercise_type")), "minutes": w.value,
                          "start": w.start, "source": w.source} for w in workouts],
            "other_sources": sorted(set(r.get("other_sources", ())))})
    return out, preferred


def summary_for_ai(user, kinds, days=14):
    """What an AI may see: daily summaries of the kinds the member allowed, never record ids or raw readings."""
    nights, preferred = nightly(user, days=days)
    fields = {"sleep": ["sleep_minutes"], "resting_hr": ["resting_hr"], "hrv": ["hrv_ms"], "weight": ["weight_kg"],
              "steps": ["steps"], "heart_rate": ["heart_rate"], "exercise": ["workouts"]}
    keep = [f for k in HealthPreferences.READ if k in kinds for f in fields[k]]
    rows = []
    for n in nights:
        row = {"date": n["date"].isoformat()}
        for f in keep:
            v = n[f]
            row[f] = [{"type": w["type"], "minutes": w["minutes"]} for w in v] if f == "workouts" else v
        rows.append(row)
    units = {"sleep_minutes": "minutes", "resting_hr": "beats per minute", "hrv_ms": "milliseconds (RMSSD)",
             "weight_kg": "kilograms", "steps": "steps per day", "heart_rate": "beats per minute (daily avg/min/max)",
             "workouts": "workouts recorded by other apps, minutes each"}
    return {"categories": [k for k in HealthPreferences.READ if k in kinds],
            "sources": {k: v for k, v in preferred.items() if k in kinds},
            "units": {f: units[f] for f in keep}, "days": rows}


# ---- preferences -----------------------------------------------------------------------------------------------------

def preferences_dict(user):
    p = HealthPreferences.of(user)
    return {"read": [k for k in HealthPreferences.READ if k in p.read], "write_workouts": p.write_workouts,
            "ai": [k for k in HealthPreferences.READ if k in p.ai]}


@transaction.atomic
def set_preferences(user, read=None, write_workouts=None, ai=None):
    """Change what is exchanged. Turning a category off stops new data; what was already imported stays until the
    member deletes it. Unknown names are refused rather than ignored."""
    p = HealthPreferences.objects.select_for_update().get(pk=HealthPreferences.of(user).pk)
    shared = set(p.ai)
    for name, value in (("read", read), ("ai", ai)):
        if value is None:
            continue
        if not isinstance(value, list) or not set(value) <= set(HealthPreferences.READ):
            raise Invalid(f"{name} must be a list of: " + ", ".join(HealthPreferences.READ))
        setattr(p, name, [k for k in HealthPreferences.READ if k in value])
    if write_workouts is not None:
        if not isinstance(write_workouts, bool):
            raise Invalid("write_workouts must be true or false")
        p.write_workouts = write_workouts
    p.save()
    if shared - set(p.ai):
        from coach.hooks import health_narrowed
        health_narrowed(user)
    return preferences_dict(user)


# ---- workouts out ----------------------------------------------------------------------------------------------------

WRITE_WINDOW_DAYS = 400
WORKOUT_TYPES = {"strength": "calisthenics", "mobility": "stretching"}


def _actual_span(session):
    """Real start and end: started_at to the last set actually done (completed or partial). Never the time a session
    was closed later, never a stop that logged nothing. None when no exercise was done."""
    from training.models import SetResult
    last = (SetResult.objects.filter(attempt__session=session, status__in=["completed", "partial"])
            .order_by("-logged_at").values_list("logged_at", flat=True).first())
    if session.started_at is None or last is None or last <= session.started_at:
        return None
    return session.started_at, last


def _payload(session, tz):
    span = _actual_span(session) if session.status in ("completed", "partial") else None
    if span is None:
        return None
    start, end = span
    return {"start": start.astimezone(tz).isoformat(), "end": end.astimezone(tz).isoformat(),
            "exercise_type": WORKOUT_TYPES[session.kind], "title": f"Project12 · {session.title}"}


@transaction.atomic
def workouts(device):
    """Everything the phone should have written to Health Connect, each with a stable id and a version that rises on
    any change, plus deletions (deleted=true) for workouts that no longer exist or no longer qualify.

    The window (WRITE_WINDOW_DAYS) only limits which workouts are exported for the first time; a workout already
    exported stays exported however old it gets, and is only ever deleted when its session is gone or no longer a
    completed or partial workout. Requests for one member run one at a time (their preferences row is locked first),
    and the answer is built from the same payloads used for the versions. Notes, difficulty, discomfort and sets stay
    private. `ids` lists every clientRecordId ever issued to this member, also when writing is off."""
    from training.models import ScheduledSession
    user = device.user
    HealthPreferences.of(user)  # make sure the row exists, then lock it: concurrent first fetches queue here
    prefs = HealthPreferences.objects.select_for_update().get(user=user)
    if not prefs.write_workouts:  # ids only, so the phone can remove this account's records
        return {"enabled": False, "workouts": [], "ids": list(_issued_ids(user))}
    tz = user.profile.tz
    since = user.profile.today() - dt.timedelta(days=WRITE_WINDOW_DAYS)
    exports = list(WorkoutExport.objects.filter(user=user).order_by("pk"))
    by_session = {e.session_id: e for e in exports if e.session_id is not None}
    sessions = ScheduledSession.objects.filter(user=user).filter(
        Q(pk__in=list(by_session)) | Q(date__gte=since, status__in=["completed", "partial"]))
    payloads = {}  # session id -> payload, computed once
    for s in sessions:
        p = _payload(s, tz)
        if p is not None:
            payloads[s.pk] = p
    for sid, p in payloads.items():
        if sid not in by_session:
            e = WorkoutExport.objects.create(user=user, session_id=sid, fingerprint=_fingerprint(p),
                                             client_record_id="p12w-" + secrets.token_hex(16))
            exports.append(e)
            by_session[sid] = e
    out = []
    for e in exports:
        p = payloads.get(e.session_id) if e.session_id is not None else None
        if p is None:  # session deleted, or no longer a workout: delete on the phone (once)
            if not e.deleted:
                e.version, e.deleted, e.fingerprint = e.version + 1, True, ""
                e.save(update_fields=["version", "deleted", "fingerprint", "updated_at"])
            out.append({"client_record_id": e.client_record_id, "version": e.version, "deleted": True})
            continue
        fp = _fingerprint(p)
        if e.fingerprint != fp or e.deleted:
            e.version, e.fingerprint, e.deleted = e.version + 1, fp, False
            e.save(update_fields=["version", "fingerprint", "deleted", "updated_at"])
        out.append({"client_record_id": e.client_record_id, "version": e.version, "deleted": False, **p})
    return {"enabled": True, "workouts": out, "ids": [w["client_record_id"] for w in out]}


def _fingerprint(payload):
    return hashlib.sha256(repr(sorted(payload.items())).encode()).hexdigest()


def _issued_ids(user):
    """Every clientRecordId Project12 ever gave this account's phones to write. Removal on a phone uses exactly these,
    so it never touches what the same app wrote for another account."""
    return WorkoutExport.objects.filter(user=user).order_by("pk").values_list("client_record_id", flat=True)


@transaction.atomic
def delete_all(user):
    """Delete every imported sample. Paired devices stay paired unless the user also disconnects them."""
    return HealthSample.objects.filter(user=user).delete()[0]


def export_rows(user):
    rev = {v: k for k, v in TYPES.items()}
    return [{"type": rev[s.kind], "id": s.external_id, "source": s.source, "start": s.start.isoformat(),
             "end": s.end.isoformat() if s.end else None, "value": s.value, "unit": UNITS[s.kind],
             "detail": s.detail, "local_date": s.local_date.isoformat(), "device": s.device.name if s.device else None}
            for s in HealthSample.objects.filter(user=user).select_related("device").order_by("start")]
