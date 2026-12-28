from unittest import mock

import pytest
from django.test import Client
from django.urls import reverse

from training import videos
from training.models import Exercise, ExerciseVideo, VideoReport
from training.presenters import video_queue


class Resp:
    def __init__(self, status=200, data=None):
        self.status_code, self._data = status, data or {}

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


def item(vid, title, secs="PT1M30S", embeddable=True, privacy="public", channel="Coach Ann DPT", caption="true", desc=""):
    return {"id": vid, "snippet": {"title": title, "description": desc, "channelTitle": channel},
            "contentDetails": {"duration": secs, "caption": caption},
            "status": {"embeddable": embeddable, "privacyStatus": privacy}}


def fake_http(details):
    def get(url, params=None, timeout=None):
        if url == videos.SEARCH:
            return Resp(200, {"items": [{"id": {"videoId": d["id"]}} for d in details]})
        if url == videos.DETAILS:
            return Resp(200, {"items": [d for d in details if d["id"] in params["id"].split(",")]})
        raise AssertionError(url)
    return mock.Mock(get=mock.Mock(side_effect=get))


@pytest.mark.django_db
def test_search_queues_filtered_scored_candidates_never_published(catalog):
    ex = Exercise.objects.get(slug="low-bar-row")
    ExerciseVideo.objects.create(exercise=ex, provider_id="rejectedAAA", review_state="rejected")
    details = [
        item("goodAAAAAAA", "Low-bar row proper form for beginners", desc="how to, steps"),
        item("okBBBBBBBBB", "Low-bar row how to", channel="Some channel", caption="false", secs="PT6M"),
        item("privCCCCCCC", "Low-bar row", privacy="unlisted"),
        item("shortDDDDDD", "Low-bar row", secs="PT12S"),
        item("workEEEEEEE", "Low-bar row 30 day workout challenge"),
        item("noembFFFFFF", "Low-bar row", embeddable=False),
        item("otherGGGGGG", "Push up tutorial"),
        item("rejectedAAA", "Low-bar row perfect form"),
    ]
    made = videos.search(ex, key="k", http=fake_http(details))
    assert [v.provider_id for v in made] == ["goodAAAAAAA", "okBBBBBBBBB"]  # filtered, best score first
    assert all(v.review_state == "candidate" for v in made)
    assert video_queue(ex) == [] or all(q["provider_id"] not in ("goodAAAAAAA", "okBBBBBBBBB") for q in video_queue(ex))
    assert ExerciseVideo.objects.get(provider_id="rejectedAAA").review_state == "rejected"  # never re-queued
    # a second run adds nothing new
    assert videos.search(ex, key="k", http=fake_http(details)) == []


def test_search_needs_a_key(settings):
    settings.YOUTUBE_API_KEY = ""
    with pytest.raises(RuntimeError):
        videos.search(Exercise(name="x"), http=mock.Mock())


@pytest.mark.django_db
def test_recheck_marks_unavailable_promotes_backup_and_ignores_network_errors(catalog):
    import requests
    ex = Exercise.objects.get(slug="low-bar-row")
    ExerciseVideo.objects.filter(exercise=ex).delete()
    a = ExerciseVideo.objects.create(exercise=ex, provider_id="aaaaaaaaaaa", rank=1, review_state="approved")
    b = ExerciseVideo.objects.create(exercise=ex, provider_id="bbbbbbbbbbb", rank=2, review_state="approved")
    c = ExerciseVideo.objects.create(exercise=ex, provider_id="ccccccccccc", rank=3, review_state="approved")
    cand = ExerciseVideo.objects.create(exercise=ex, provider_id="ddddddddddd", rank=4, review_state="candidate")

    def get(url, params=None, timeout=None):
        vid = params["url"][-11:]
        if vid == "ccccccccccc":
            raise requests.ConnectionError()
        return Resp({"aaaaaaaaaaa": 404, "bbbbbbbbbbb": 200}.get(vid, 500))
    stats = videos.recheck(http=mock.Mock(get=mock.Mock(side_effect=get)))
    a.refresh_from_db(); b.refresh_from_db(); c.refresh_from_db(); cand.refresh_from_db()
    assert (a.available, b.available, c.available) == (False, True, True)
    assert c.checked_at is None and cand.checked_at is None  # error: unchanged; candidates never checked or shown
    assert stats["unavailable"] == 1
    assert [q["provider_id"] for q in video_queue(ex)] == ["bbbbbbbbbbb", "ccccccccccc"]


@pytest.mark.parametrize("value,expected", [
    ("dQw4w9WgXcQ", "dQw4w9WgXcQ"), ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=3", "dQw4w9WgXcQ"),
    ("https://youtu.be/dQw4w9WgXcQ", "dQw4w9WgXcQ"), ("https://www.youtube.com/shorts/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
    ("javascript:alert(1)", None), ("", None)])
def test_parse_id(value, expected):
    assert videos.parse_id(value) == expected


@pytest.mark.django_db
def test_admin_added_video_starts_as_candidate(catalog):
    from training.admin import VideoForm
    ex = Exercise.objects.get(slug="plank")
    f = VideoForm(data={"exercise": ex.pk, "provider": "youtube", "provider_id": "https://youtu.be/dQw4w9WgXcQ",
                        "rank": 1, "start_seconds": 0, "review_state": "approved", "language": "en", "skip_count": 0})
    assert f.is_valid(), f.errors
    v = f.save()
    assert v.provider_id == "dQw4w9WgXcQ" and v.review_state == "candidate"


@pytest.mark.django_db
def test_user_report_only_for_approved_and_changes_nothing_for_others(planned_user, client_for):
    ex = Exercise.objects.get(slug="plank")
    v = ExerciseVideo.objects.create(exercise=ex, provider_id="eeeeeeeeeee", review_state="approved")
    cand = ExerciseVideo.objects.create(exercise=ex, provider_id="fffffffffff", review_state="candidate")
    c = client_for(planned_user)
    url = reverse("videos:report", args=[ex.pk])
    assert c.post(url, {"video": cand.provider_id}).status_code == 400
    for _ in range(2):
        c.post(url, {"video": v.provider_id, "reason": "unsafe"}, HTTP_ACCEPT="application/json")
    assert VideoReport.objects.filter(video=v).count() == 1
    v.refresh_from_db()
    assert v.review_state == "approved" and v.available
    assert Client().post(url, {"video": v.provider_id}).status_code == 302  # anonymous: sign-in redirect


def picked():
    import json
    return [p for p in json.loads(videos.PICKS.read_text())["videos"] if p.get("publish")]


def test_picks_cover_the_pull_up_program_and_nothing_else():
    from training.management.commands.publish_videos import PULL_UP_PROGRAM
    assert {p["exercise"] for p in picked()} == set(PULL_UP_PROGRAM)
    assert all(videos.ID_RE.match(p["video_id"]) and p["channel"] and p["title"] for p in picked())
    assert len({(p["exercise"], p["rank"]) for p in picked()}) == len(picked())


@pytest.mark.django_db
def test_publish_shows_picks_says_nobody_watched_them_and_respects_admins(catalog):
    ring, plank, squat = (Exercise.objects.get(slug=s) for s in ("ring-row", "plank", "squat"))
    first = {p["exercise"]: p for p in reversed(picked())}
    no = ExerciseVideo.objects.create(exercise=ring, provider_id=first["ring-row"]["video_id"], review_state="rejected")
    yes = ExerciseVideo.objects.create(exercise=plank, provider_id=first["plank"]["video_id"], review_state="approved",
                                       reviewed_by="7", rank=9)
    old = ExerciseVideo.objects.create(exercise=squat, provider_id="oldpickAAAA", review_state="approved",
                                       reviewed_by=videos.PICKED_BY)
    stats = videos.publish_picks()
    assert stats == {"published": len(picked()) - 2, "hidden": 1, "kept": 2}
    for v in (no, yes, old):
        v.refresh_from_db()
    assert (no.review_state, yes.reviewed_by, yes.rank, old.review_state) == ("rejected", "7", 9, "candidate")
    shown = ExerciseVideo.objects.filter(review_state="approved").exclude(pk=yes.pk)
    assert shown.count() == len(picked()) - 2
    assert all(v.reviewed_by == videos.PICKED_BY and v.reviewed_at is None for v in shown)
    assert video_queue(squat)[0]["provider_id"] == first["squat"]["video_id"]
    assert videos.publish_picks() == {"published": 0, "hidden": 0, "kept": 2}  # safe to run again


@pytest.mark.django_db
def test_publish_command_hides_what_youtube_no_longer_serves(catalog, capsys):
    from django.core.management import call_command
    gone = next(p for p in picked() if p["exercise"] == "pull-up")["video_id"]
    get = mock.Mock(side_effect=lambda url, params=None, timeout=None: Resp(404 if gone in params["url"] else 200))
    with mock.patch.object(videos.requests, "get", get):
        call_command("publish_videos")
    out = capsys.readouterr().out
    assert "1 unavailable" in out and "16 of 17; written steps only: Strict pull-up" in out
    assert video_queue(Exercise.objects.get(slug="pull-up")) == []
