"""The alcohol journal's import (#79) and what AI may read of it: two switches, for the coach and for connected apps. Synthetic data only."""
import copy
import datetime as dt
import json
import uuid

import pytest
from django.urls import reverse
from django.utils import timezone

from alcohol import services
from alcohol.models import AlcoholFreeDay, Episode, Favorite
from coach import context, hooks
from coach.models import CoachAnswer, CoachSettings, ConsentRecord
from conftest import make_user
from connector import tools
from nutrition import services as nutrition
from tests.test_alcohol import change, drink
from tests.test_coach import ask, connect, fake  # noqa: F401 - fake is a fixture
from tests.test_feature_ai import During, coach_on, share  # noqa: F401 - coach_on is a fixture
from tests.test_mcp import call, connect as connect_app, on, result  # noqa: F401 - on is a fixture
from tests.test_wellness import _while_locked, at
from tests.test_wellness_exchange import apply, upload
from training import planner
from training.exchange import build_export
from training.models import ImportAudit
from wellness import ai, exchange, services as wellness

pytestmark = pytest.mark.django_db
READ, NOTES = "alcohol:read", "alcohol_notes:read"
WORDS = ("House red", "Private words", "Stress")


def person(email):
    u = make_user(email, onboarded_at=timezone.now())
    planner.start_plan(u, u.profile.today())
    wellness.set_enabled(u, ["nutrition", "alcohol"])
    return u


@pytest.fixture
def member(catalog):
    u = person("a@example.com")
    with at(u, u.profile.today(), 23, 30):
        yield u


@pytest.fixture
def today(member):
    return member.profile.today()


@pytest.fixture
def full(member, today):
    day = (today - dt.timedelta(days=2)).isoformat()
    e = drink(member, date=day, start_time="17:00", finish_time="19:00", amount="150", abv="12", name="House red", notes="Private words", tags=["stress"])
    drink(member, date=day, start_time="22:00", kind="spirits", amount="1.5", unit="fl_oz", abv="40")
    drink(member, date=(today - dt.timedelta(days=40)).isoformat(), kind="beer", name="Too old")
    services.declare_free(member, today - dt.timedelta(days=3))
    services.save_favorite(member, {f: getattr(e, f) for f in services.DRINK})
    return member


def exported(user):
    return json.loads(json.dumps(build_export(user, {"alcohol"})))


def file(**alcohol):
    return {"schema_version": exchange.SCHEMA, "wellness": {"alcohol": alcohol}}


def episode(day, **kw):
    return {"type": "wine", "unit": "ml", "timezone": "UTC", "started_at": f"{day.isoformat()}T17:00:00+00:00", **kw}


def rows(user):
    return [list(m.objects.filter(user=user).order_by("pk").values()) for m in (Episode, AlcoholFreeDay, Favorite)]


# ---- import -------------------------------------------------------------------------------------------------------------------

def test_an_export_restores_into_another_account_and_twice_changes_nothing(full, client_for):
    other = person("b@example.com")
    c = client_for(other)
    data = exported(full)
    location = upload(c, data)["Location"]
    assert services.count(other) == 0
    page = c.get(location).content.decode()
    for shown in ("House red", "Private words", "Stress", "150 ml", "12% ABV", "1.5 US fl oz", "No alcohol", "Favorite: House red", "19:00"):
        assert shown in page, shown
    apply(c, location, ["alcohol"])
    assert exported(other)["wellness"]["alcohol"] == data["wellness"]["alcohol"] and ImportAudit.objects.get(user=other).payload == {}
    before = rows(other)
    c.post(location + "apply/", {"sections": ["alcohol"], "digest": "x"})  # a second tap
    again = upload(c, data)["Location"]
    assert not any(s.rows for s in c.get(again).context["result"].sections)
    apply(c, again, ["alcohol"])
    assert rows(other) == before


def test_what_the_member_recorded_wins_over_a_file(full, today, client_for):
    c, data = client_for(full), exported(full)
    first = Episode.objects.get(user=full, name="House red")
    change(full, first, amount="100", notes="Corrected later")
    free, drank = today - dt.timedelta(days=3), today - dt.timedelta(days=2)
    data["wellness"]["alcohol"] = {"episodes": [*data["wellness"]["alcohol"]["episodes"], episode(free)], "alcohol_free_days": [], "favorites": []}
    before = rows(full)
    location = upload(c, data)["Location"]
    result_ = c.get(location).context["result"]
    assert not any(s.rows for s in result_.sections) and "2 records left out" in " ".join(result_.sections[0].notes)
    apply(c, location, ["alcohol"])
    location = upload(c, file(alcohol_free_days=[drank.isoformat()]))["Location"]
    apply(c, location, ["alcohol"])
    assert rows(full) == before


def test_two_equal_drinks_in_a_file_are_two_and_a_late_change_is_shown_first(member, today, client_for):
    c = client_for(member)
    location = upload(c, file(episodes=[episode(today - dt.timedelta(days=1))] * 2))["Location"]
    digest = c.get(location).context["result"].digest
    services.declare_free(member, today - dt.timedelta(days=1))
    c.post(location + "apply/", {"sections": ["alcohol"], "digest": digest})
    assert not Episode.objects.exists()
    services.undo_free(member, today - dt.timedelta(days=1))
    c.post(location + "apply/", {"sections": ["alcohol"], "digest": digest})
    assert Episode.objects.count() == 2


def test_a_file_never_turns_it_on(member, today, client_for):
    c = client_for(member)
    wellness.set_enabled(member, [])
    location = upload(c, file(alcohol_free_days=[today.isoformat()]))["Location"]
    apply(c, location, ["alcohol"])
    assert services.count(member) == 0 and wellness.enabled(member) == []
    wellness.delete_entries(member, "alcohol")
    assert not ImportAudit.objects.filter(status="previewed").exists()  # the file held the same data


@pytest.mark.parametrize("bad, why", [
    ({"episodes": [{"type": "wine", "unit": "ml"}]}, "started_at"),
    ({"episodes": [{"type": "wine", "unit": "ml", "started_at": "2026-01-04T17:00:00"}]}, "offset"),
    ({"episodes": [{"type": "wine", "unit": "ml", "started_at": "2099-01-04T17:00:00+00:00"}]}, "too far away"),
    ({"episodes": [{"type": "wine", "unit": "ml", "started_at": "2026-01-04T17:00:00+00:00", "finished_at": "2026-01-04T16:00:00+00:00"}]}, "finish after"),
    ({"episodes": [{"type": "wine", "unit": "ml", "started_at": "2026-01-04T17:00:00+00:00", "timezone": "Mars/Base"}]}, "timezone"),
    ({"episodes": [{"type": "wine", "unit": "ml", "started_at": "2026-01-04T17:00:00+00:00", "timezone": "../etc/passwd"}]}, "timezone"),
    ({"episodes": [{"type": "wine", "unit": "ml", "started_at": "2026-01-04T17:00:00+00:00", "timezone": "UTC", "date": "2026-01-05"}]}, "isn't the day"),
    ({"episodes": [{"type": "vodka", "unit": "ml", "started_at": "2026-01-04T17:00:00+00:00"}]}, "episodes 1.type"),
    ({"episodes": [{"type": "wine", "unit": "ml", "amount": 20000, "started_at": "2026-01-04T17:00:00+00:00"}]}, "at most 10000"),
    ({"episodes": [{"type": "wine", "unit": "ml", "notes": "x" * 501, "started_at": "2026-01-04T17:00:00+00:00"}]}, "500 characters"),
    ({"episodes": [{"type": "wine", "unit": "ml", "context": ["wild"], "started_at": "2026-01-04T17:00:00+00:00"}]}, "context"),
    ({"episodes": [{"type": "wine", "unit": "ml", "context": "stress", "started_at": "2026-01-04T17:00:00+00:00"}]}, "context"),
    ({"episodes": [{"type": "wine", "unit": "ml", "user": 1, "started_at": "2026-01-04T17:00:00+00:00"}]}, "unknown fields: user"),
    ({"episodes": [{"type": "wine", "unit": "ml", "notes": "<b>x</b>", "started_at": "2026-01-04T17:00:00+00:00"}]}, "HTML"),
    ({"episodes": [{"type": "wine", "unit": "ml", "started_at": "2026-01-04T17:00:00+00:00", "timezone": "UTC"}] * 25}, "more than 24"),
    ({"episodes": [{"type": "wine", "unit": "ml", "started_at": "2026-01-04T17:00:00+00:00", "timezone": "UTC"}], "alcohol_free_days": ["2026-01-04"]}, "both"),
    ({"alcohol_free_days": ["2099-01-04"]}, "not later than today"), ({"alcohol_free_days": [7]}, "must be a day"), ({"alcohol_free_days": "2026-01-04"}, "list"),
    ({"favorites": [{"type": "wine", "unit": "ml", "name": str(n)} for n in range(31)]}, "At most 30"), ({"enabled": True}, "unknown fields: enabled")])
def test_a_bad_file_is_explained_and_nothing_is_kept(member, client_for, bad, why):
    r = upload(client_for(member), file(**bad))
    from html import unescape
    assert r.status_code == 400 and why in unescape(r.content.decode())
    assert not ImportAudit.objects.exists() and services.count(member) == 0


def test_the_public_schema_and_privacy_page_name_it_only_where_it_is_offered(client, settings, db):
    for offered in (True, False):
        settings.P12_ALCOHOL = offered
        assert ("alcohol" in client.get(reverse("data:optional_schema")).content.decode()) == offered
        assert ("lcohol" in client.get(reverse("privacy")).content.decode()) == offered
        assert ("It never sees your notes, email" in client.get(reverse("privacy")).content.decode()) != offered  # an AI app can get these notes


# ---- AI -------------------------------------------------------------------------------------------------------------------------

def test_the_summary_tells_unknown_from_none(full, today):
    data = ai.read(full, READ)
    states = {d["date"]: d["state"] for d in data["days"]}
    ago = [(today - dt.timedelta(days=n)).isoformat() for n in range(4)]
    assert [states[d] for d in ago] == ["not_recorded", "not_recorded", "recorded", "alcohol_free"] and len(states) == 28
    assert data["day_counts"] == {"recorded": 1, "alcohol_free": 1, "not_recorded": 25} and data["days"][-1]["so_far"]
    assert [e["type"] for e in data["episodes_newest_first"]] == ["spirits", "wine"] and data["totals"]["us_standard_drinks"] == 2.0
    drink(full, date=today.isoformat())
    data = ai.read(full, READ)
    assert data["totals"]["alcohol_unknown"] == 1 and data["episodes_newest_first"][0]["alcohol_g"] is None and data["days"][-1]["alcohol_g"] is None
    text = json.dumps(data)
    assert not any(w in text for w in (*WORDS, "stress", "Too old"))
    assert "Too old" not in json.dumps(ai.read(full, NOTES)) and "Private words" in json.dumps(ai.read(full, NOTES))


def test_the_coach_gets_each_part_only_with_its_own_switch(full, client_for, fake):  # noqa: F811
    c = client_for(full)
    connect(c)
    page = c.get(reverse("ai:consent")).content.decode()
    assert "Alcohol summary" in page and "Alcohol notes and context" in page
    share(c, "nutrition:read", notes="on")
    ask(c)
    assert "lcohol" not in json.dumps(fake.sent_context())
    share(c, NOTES)  # without the switch it needs
    assert hooks.feature_scopes(full) == []
    share(c, READ)
    ask(c)
    sent = json.dumps(fake.sent_context())
    assert "alcohol_g" in sent and not any(w in sent for w in WORDS)
    share(c, READ, NOTES)
    ask(c)
    assert all(w in json.dumps(fake.sent_context()) for w in WORDS)
    share(c, READ)
    assert not CoachAnswer.objects.exists()  # taken back: unsaved answers may quote it
    ctx, _used = context.build(full, features=hooks.feature_scopes(full))
    assert set(ctx["optional_features"]) == {"alcohol", "note"}


def test_an_app_needs_both_permissions_and_both_switches(on, full, client_for):  # noqa: F811
    c = client_for(full)
    tok, app = connect_app(full, scope=f"training:read nutrition:read {READ} {NOTES}")
    token = tok["access_token"]

    def says(name):
        return json.dumps(result(call(token, name)))
    for name in ("get_alcohol_summary", "get_alcohol_notes"):
        assert "not_shared" in says(name)
    share(c, READ, "nutrition:read")
    assert "alcohol_g" in says("get_alcohol_summary") and "not_shared" in says("get_alcohol_notes")
    share(c, READ, NOTES, "nutrition:read")
    assert "Private words" in says("get_alcohol_notes") and "lcohol" not in says("get_nutrition_summary")
    wellness.set_enabled(full, ["nutrition"])
    wellness.set_enabled(full, ["nutrition", "alcohol"])  # turning it on again shares nothing
    assert "not_shared" in says("get_alcohol_summary") and "not_shared" in says("get_alcohol_notes")
    share(c, READ, NOTES)
    only, _app = connect_app(full, app=app, scope=f"training:read {NOTES}")  # the notes permission without the other isn't given
    assert set(only["scope"].split()) == {"training:read"} and call(only["access_token"], "get_alcohol_notes").status_code == 403
    caller = tools.Caller(user=full, scopes=frozenset({"training:read", NOTES}))  # and wouldn't work if it were
    with pytest.raises(tools.ToolError, match="alcohol:read"):
        tools.call(caller, "get_alcohol_notes", {})
    assert not any(t.write and "alcohol" in t.name for t in tools.TOOLS.values())


def test_the_server_switch_stops_ai_too(full, client_for, settings):
    share(client_for(full), READ, NOTES)
    settings.P12_ALCOHOL = False
    assert hooks.feature_scopes(full) == []


def test_an_older_agreement_stays_valid_but_never_covers_alcohol(full, client_for):
    c = client_for(full)
    share(c, "nutrition:read")
    CoachSettings.objects.update(consent_version="4")
    assert hooks.feature_scopes(full) == ["nutrition:read"]
    CoachSettings.objects.update(features=["nutrition:read", READ, NOTES])  # however it got there
    assert hooks.feature_scopes(full) == ["nutrition:read"]
    wellness.set_enabled(full, ["alcohol"])
    assert ConsentRecord.objects.latest("pk").notice_version == "4"  # the one they agreed to
    share(c, READ)
    assert hooks.feature_scopes(full) == [READ] and ConsentRecord.objects.latest("pk").notice_version == "5"
    CoachSettings.objects.update(consent_version="3")
    assert hooks.feature_scopes(full) == []


def test_an_answer_on_its_way_is_dropped_when_alcohol_is_taken_back(full, client_for, monkeypatch):
    c = client_for(full)
    t = During(lambda: share(client_for(full)))
    monkeypatch.setattr("coach.provider.transport", t)
    connect(c)
    share(c, READ)
    ask(c)
    assert len(t.asks()) == 1 and not CoachAnswer.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_reading_waits_for_a_simultaneous_turn_off(settings, catalog):
    u = person("a@example.com")
    drink(u, date=(u.profile.today() - dt.timedelta(days=1)).isoformat())
    CoachSettings.objects.create(user=u, features=[READ], consent_training_at=timezone.now(), consent_provider="openai", consent_version=hooks.NOTICE_VERSION)

    def read():
        with hooks.sharing(u):
            return hooks.feature_scopes(u)
    assert read() == [READ]
    assert _while_locked(lambda: wellness.set_enabled(u, []), read) == []


def test_nothing_of_it_is_in_what_nutrition_shares_or_exports(full, today):
    meal = wellness.add(full, "nutrition", title="Dinner", date=today, status="done", done_at=timezone.now())
    f = {**{x: getattr(Episode.objects.first(), x) for x in services.FIELDS}, "date": today, "meal": meal, "timezone": str(full.profile.tz),
         "started_at": timezone.now() - dt.timedelta(hours=3)}
    services.add(full, f, uuid.uuid4())
    text = json.dumps([ai.read(full, "nutrition:read"), nutrition.export(full), build_export(full, {"nutrition", "wellness", "coach"})], default=str)
    assert "Dinner" in text and not any(w in text for w in ("House red", "Private words", "lcohol"))
    data = copy.deepcopy(exported(full))
    assert data["wellness"]["alcohol"]["episodes"][-1]["counted_in_meal"] is True and "Dinner" not in json.dumps(data)
