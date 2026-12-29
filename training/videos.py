"""Video candidate search, publishing the picked set, and availability recheck (docs/VIDEO.md, docs/VIDEO-SEARCH.md).

Search only ever creates `candidate` rows. A video becomes visible when an admin approves it, or when the owner runs
`manage.py publish_videos` for the set picked in `exercise_videos.json`. A video rejected for an exercise is never
queued or published for it again. All HTTP goes through `http` (requests by default) so tests can mock it.
"""
import datetime as dt
import json
import logging
import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import requests
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import Exercise, ExerciseVideo

log = logging.getLogger(__name__)
SEARCH = "https://www.googleapis.com/youtube/v3/search"
DETAILS = "https://www.googleapis.com/youtube/v3/videos"
OEMBED = "https://www.youtube.com/oembed"
BANNED = ("challenge", "routine", "follow along", "workout", "reps a day", "kipping", "muscle up", "jumping")
CREDIBLE = re.compile(r"\b(pt|dpt|physio\w*|physical therap\w*|cscs|coach)\b", re.I)
BEGINNER = re.compile(r"\b(beginners?|over 50|50\+|seniors?|safe(ly)?)\b", re.I)
CUES = re.compile(r"\b(form|steps|mistakes|how to)\b", re.I)
SHOULDER_CORE = ("shoulder", "core")
QUEUE_MAX = 10
PICKS = Path(__file__).with_name("exercise_videos.json")
PICKED_BY = "Claude (not watched by a person)"  # reviewed_by of a video shown without anyone having watched it
ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def parse_id(value):
    """A YouTube ID from an ID or a watch/short/embed URL; None if it isn't one."""
    value = (value or "").strip()
    if ID_RE.fullmatch(value):
        return value
    m = re.search(r"(?:v=|youtu\.be/|embed/|shorts/)([A-Za-z0-9_-]{11})", value)
    return m.group(1) if m else None


def linked_id(url):
    """The video ID of a YouTube link a member or their file gives, or None. Only the address is read: nothing is fetched."""
    try:
        u = urlsplit(url.strip()) if isinstance(url, str) and len(url) <= 300 else None
        host, plain = (u.hostname or "", u.port is None and not u.username) if u else ("", False)
    except ValueError:
        return None
    if not plain or u.scheme != "https":
        return None
    path = u.path.strip("/").split("/")
    if host == "youtu.be":
        found = path[0]
    elif host in ("www.youtube.com", "youtube.com", "m.youtube.com", "www.youtube-nocookie.com"):
        found = (parse_qs(u.query).get("v") or [""])[0] if path == ["watch"] else path[1] if len(path) > 1 and path[0] in ("shorts", "embed") else ""
    else:
        return None
    return found if ID_RE.fullmatch(found) else None


def queries(exercise):
    variant = exercise.equipment_label.lower()
    name = exercise.name.lower()
    audience = "physical therapist demonstration" if exercise.pattern in SHOULDER_CORE else "over 50"
    return [f"{name} {variant} proper form tutorial".replace("  ", " ").strip(), f"{name} beginner {audience}",
            f"{name} how to"]


def _seconds(iso):
    m = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    if not m:
        return 0
    h, mi, s = (int(x or 0) for x in m.groups())
    return h * 3600 + mi * 60 + s


def keep(item, exercise):
    """Hard filters: embeddable, public, 20 s–8 min, not a vertical Short, no banned framing, movement named."""
    st, cd, sn = item.get("status", {}), item.get("contentDetails", {}), item.get("snippet", {})
    if not st.get("embeddable") or st.get("privacyStatus") != "public":
        return False
    secs = _seconds(cd.get("duration"))
    if secs < 20 or secs > 480:
        return False
    text = f"{sn.get('title', '')} {sn.get('description', '')}".lower()
    if "#shorts" in text and secs < 60:
        return False
    if any(b in text for b in BANNED):
        return False
    words = [w for w in re.findall(r"[a-z]+", exercise.name.lower()) if len(w) > 2]
    return all(w in text for w in words[:2])


def score(item, exercise):
    sn, cd = item.get("snippet", {}), item.get("contentDetails", {})
    title, desc, channel = sn.get("title", ""), sn.get("description", ""), sn.get("channelTitle", "")
    secs = _seconds(cd.get("duration"))
    points = 0
    if exercise.name.lower() in title.lower():
        points += 30
    if CREDIBLE.search(f"{channel} {title} {desc}"):
        points += 20
    if BEGINNER.search(f"{title} {desc}"):
        points += 15
    if str(cd.get("caption")).lower() == "true":
        points += 10
    if 45 <= secs <= 240:
        points += 10
    if CUES.search(f"{title} {desc}"):
        points += 10
    if not re.search(r"\b(music|montage|buy|discount|coupon)\b", f"{title} {desc}", re.I):
        points += 5
    return points


def search(exercise, key=None, http=requests, limit=QUEUE_MAX):
    """Queue up to `limit` new candidates for one exercise. Returns the created rows. Uses ~300 quota units."""
    key = key or settings.YOUTUBE_API_KEY
    if not key:
        raise RuntimeError("P12_YOUTUBE_API_KEY is not set")
    known = set(ExerciseVideo.objects.filter(exercise=exercise).values_list("provider_id", flat=True))  # incl. rejected
    ids = []
    for q in queries(exercise):
        r = http.get(SEARCH, params={"part": "id", "type": "video", "q": q, "videoEmbeddable": "true",
                                     "safeSearch": "strict", "relevanceLanguage": "en", "maxResults": 10, "key": key},
                     timeout=20)
        r.raise_for_status()
        for it in r.json().get("items", []):
            vid = it.get("id", {}).get("videoId")
            if vid and vid not in ids and vid not in known:
                ids.append(vid)
    if not ids:
        return []
    r = http.get(DETAILS, params={"part": "snippet,contentDetails,status", "id": ",".join(ids[:50]), "key": key}, timeout=20)
    r.raise_for_status()
    ranked = sorted(((score(it, exercise), it) for it in r.json().get("items", []) if keep(it, exercise)),
                    key=lambda p: -p[0])
    base = (ExerciseVideo.objects.filter(exercise=exercise).order_by("-rank").values_list("rank", flat=True).first() or 0)
    made = []
    for i, (pts, it) in enumerate(ranked[:limit], start=1):
        sn = it.get("snippet", {})
        made.append(ExerciseVideo.objects.create(
            exercise=exercise, provider_id=it["id"], title=sn.get("title", "")[:200], channel=sn.get("channelTitle", "")[:120],
            rank=base + i, review_state="candidate", technique_notes=f"search score {pts}", available=True))
    return made


def publish_picks(picks=None):
    """Show the picks marked `"publish": true`. The record says who picked them and that nobody watched them:
    `reviewed_by` is PICKED_BY and `reviewed_at` stays empty. What an admin approved or rejected is left alone, and a
    video this function showed earlier is hidden again once it is no longer picked. Returns {published, hidden, kept}."""
    if picks is None:
        picks = json.loads(PICKS.read_text())["videos"]
    stats = {"published": 0, "hidden": 0, "kept": 0}
    exercises = {e.slug: e for e in Exercise.objects.all()}
    wanted = []
    with transaction.atomic():
        for p in picks:
            ex = exercises.get(p["exercise"])
            if ex is None or not p.get("publish"):
                continue
            v, _ = ExerciseVideo.objects.select_for_update().get_or_create(
                exercise=ex, provider="youtube", provider_id=p["video_id"])
            wanted.append(v.pk)
            if v.review_state == "rejected" or (v.review_state == "approved" and v.reviewed_by != PICKED_BY):
                stats["kept"] += 1
                continue
            stats["published"] += v.review_state != "approved"
            v.variant, v.title, v.channel = p.get("variant", ""), p.get("title", ""), p.get("channel", "")
            v.start_seconds, v.rank, v.technique_notes = p.get("start_seconds", 0), p.get("rank", 1), p.get("why", "")
            v.review_state, v.reviewed_by, v.reviewed_at = "approved", PICKED_BY, None
            v.save()
        stats["hidden"] = (ExerciseVideo.objects.filter(review_state="approved", reviewed_by=PICKED_BY)
                           .exclude(pk__in=wanted).update(review_state="candidate", reviewed_by=""))
    return stats


def recheck(http=requests, older_than=dt.timedelta(days=6)):
    """oEmbed check of approved videos. 401/404 → unavailable (the next approved backup is shown automatically);
    200 → available. Network trouble or other codes change nothing. Returns {checked, unavailable, restored}."""
    stats = {"checked": 0, "unavailable": 0, "restored": 0}
    cutoff = timezone.now() - older_than
    qs = ExerciseVideo.objects.filter(review_state="approved", provider="youtube").exclude(checked_at__gt=cutoff)
    for v in qs:
        try:
            r = http.get(OEMBED, params={"url": f"https://www.youtube.com/watch?v={v.provider_id}", "format": "json"}, timeout=15)
        except requests.RequestException as e:
            log.warning("recheck %s: %s", v.provider_id, e.__class__.__name__)
            continue
        if r.status_code in (401, 403, 404):
            stats["unavailable"] += v.available
            v.available = False
        elif r.status_code == 200:
            stats["restored"] += not v.available
            v.available = True
        else:
            continue
        v.checked_at = timezone.now()
        ExerciseVideo.objects.filter(pk=v.pk).update(available=v.available, checked_at=v.checked_at)  # a member may have removed it meanwhile
        stats["checked"] += 1
    return stats


def exercises_without_queue():
    """Published exercises with no approved, available video: the ones worth searching for first."""
    covered = ExerciseVideo.objects.filter(review_state="approved", available=True).values("exercise")
    return Exercise.objects.filter(published=True).exclude(pk__in=covered)
