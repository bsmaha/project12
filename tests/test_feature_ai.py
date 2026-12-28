"""What AI may read of the optional features and what it may draft (#27): consent per feature, bounds in code, and approval by the
member, for the coach and for connected apps. The provider is a fake transport. Synthetic data only."""
import datetime as dt
import json
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from coach import context, hooks, proposals
from coach.models import CoachAnswer, CoachProposal, CoachSettings, ConsentRecord
from conftest import make_user
from connector import tools
from measurements import services as measurements
from nutrition import services as nutrition
from nutrition.models import ShoppingItem
from supplements import services as supplements
from supplements.models import Dose, Supplement
from tests.test_coach import FakeTransport, GOOD, ask, connect, fake  # noqa: F401 - fake is a fixture
from tests.test_mcp import call, connect as connect_app, on, result, rpc  # noqa: F401 - on is a fixture
from training import planner
from training.models import ScheduledSession
from wellness import ai, services
from wellness.models import DayEntry
from wellness.modules import CODES

pytestmark = pytest.mark.django_db
DAY = dt.timedelta(days=1)
ALL = [s.code for s in ai.SCOPES]
SECRET_NOTE = "Private words"


@pytest.fixture(autouse=True)
def coach_on(settings, monkeypatch):
    import base64

    from django.core.cache import cache
    cache.clear()
    settings.PROJECT12_COACH_ENABLED = True
    settings.COACH_SECRET = base64.b64encode(b"k" * 32).decode()
    monkeypatch.setattr("coach.provider.transport", FakeTransport())  # no test here can reach a real provider


@pytest.fixture
def full(catalog):
    u = make_user(onboarded_at=timezone.now())
    today = u.profile.today()
    planner.start_plan(u, today)
    services.set_enabled(u, CODES)
    soup = nutrition.save_recipe(u, None, {"title": "Lentil soup", "servings": 4, "minutes": 35, "ingredients": "300 g red lentils", "instructions": SECRET_NOTE})
    nutrition.add_meal(u, {"title": "Lentil soup", "date": today + DAY, "time": dt.time(18, 30), "note": SECRET_NOTE, "label": "Dinner", "recipe": soup})
    nutrition.set_preferences(u)
    nutrition.set_preferences(u, avoid="celery, peanut")
    supplements.create(u, "7b0c8c0e-0000-4000-8000-000000000001", {
        "name": "Sample D", "form": "capsule", "strength": Decimal("25"), "strength_unit": "mcg", "quantity": Decimal("2"), "instructions": "With food",
        "notes": SECRET_NOTE, "repeat": "daily", "weekdays": [], "every": None, "start_date": today, "end_date": None, "slots": ["08:00"], "stock": None})
    base = {"custom": None, "value2": None, "reported_range": "", "fasting": ""}
    common = {"date": today - DAY, "time": None, "source": SECRET_NOTE, "note": SECRET_NOTE}
    measurements.save_new(u, [{**base, "metric": "waist", "value": Decimal("91.5"), "unit": "cm"}], common)
    measurements.save_new(u, [{**base, "metric": "cholesterol_ldl", "value": Decimal("3.1"), "unit": "mmol/L"}], common)
    services.add(u, "photos", title="Front pose", date=today)
    return u


def share(client, *features, **more):
    return client.post(reverse("ai:consent"), {"training": "on", "features": list(features), **more})


def stored(user):
    return [list(m.objects.order_by("pk").values()) for m in (DayEntry, Supplement, Dose, ScheduledSession)]


def meal(user, days=2, **kw):
    return {"op": "add_meal", "date": (user.profile.today() + days * DAY).isoformat(), "time": "18:30", "label": "Dinner", "title": "Baked potatoes",
            "recipe_id": None, "idea": "With a green salad.", **kw}


def retime(*times, pk=None):
    return {"op": "retime_supplement", "supplement_id": pk or Supplement.objects.get().pk, "times": list(times)}


def draft(module, *ops, why="A quiet week."):
    return {"module": module, "rationale": why, "operations": list(ops)}


# ---- consent -----------------------------------------------------------------------------------------------------------------

def test_nothing_is_shared_until_each_switch_is_on(full, client_for, fake):  # noqa: F811
    c = client_for(full)
    connect(c)
    ask(c)
    assert "optional_features" not in fake.sent_context() and "feature_draft" not in json.dumps(fake.asks()[-1]["body"])
    seen = {"nutrition:read": "Lentil soup", "supplements:read": "Sample D", "measurements:read": "91.5 cm", "screenings:read": "3.1 mmol/L"}
    for code, word in seen.items():
        share(c, code)
        ask(c)
        sent = json.dumps(fake.sent_context(), ensure_ascii=False)
        assert word in sent and not any(w in sent for x, w in seen.items() if x != code), code
        assert ai.BY_SCOPE[code].label in c.get(reverse("coach:home")).content.decode()


def test_shared_text_leaves_out_notes_photos_and_ids_of_the_account(full, client_for):
    ctx, used = context.build(full, include_notes=True, include_health=True, features=ALL)
    text = json.dumps(ctx, ensure_ascii=False)
    assert SECRET_NOTE not in text and "Front pose" not in text and "photo" not in text.lower() and full.email not in text
    assert set(ctx["optional_features"]) == {"nutrition", "supplements", "measurements", "screenings", "note"}
    assert ctx["optional_features"]["nutrition"]["avoid"] == "celery, peanut"
    assert used["features"] == ["Meals and recipes", "Supplements", "Body measurements", "Screening results"]


def test_unknown_avoided_foods_are_said_to_be_unknown(full):
    nutrition.set_preferences(full, on=False)
    data = ai.read(full, "nutrition:read")
    assert data["avoid"] is None and "Unknown, not none" in data["avoid_note"]


def test_the_choices_are_recorded_and_exported(full, client_for):
    c = client_for(full)
    share(c, "nutrition:read", "nutrition:draft", "supplements:draft", "photos:read", "x")  # a draft without its read, and codes that don't exist
    assert hooks.feature_scopes(full) == ["nutrition:read", "nutrition:draft"]
    assert ConsentRecord.objects.latest("at").features == ["nutrition:read", "nutrition:draft"]
    data = c.get(reverse("data:export") + "?format=json&include=coach").json()
    assert data["coach"]["consents"][0]["features"] == ["nutrition:read", "nutrition:draft"]


def test_only_features_that_are_on_can_be_shared_and_shown(full, client_for):
    c = client_for(full)
    services.set_enabled(full, ["supplements"])
    page = c.get(reverse("ai:consent")).content.decode()
    assert "supplements:read" in page and "nutrition:read" not in page and "screenings:read" not in page
    share(c, *ALL)
    assert CoachSettings.objects.get(user=full).features == ["supplements:read", "supplements:draft"]
    services.set_enabled(full, [])
    assert "Optional feature" not in c.get(reverse("ai:consent")).content.decode()


def test_turning_a_feature_off_ends_sharing_for_good(full, client_for, fake):  # noqa: F811
    c = client_for(full)
    connect(c)
    share(c, *ALL)
    ask(c)
    p = proposals.create_feature(full, "byok", "k" * 10, "nutrition", draft("nutrition", meal(full)))
    records = ConsentRecord.objects.count()
    services.set_enabled(full, [x for x in CODES if x != "nutrition"])
    assert not CoachAnswer.objects.exists() and ConsentRecord.objects.count() == records + 1
    p.refresh_from_db()
    assert p.status == "stale" and c.get(reverse("coach:proposal", args=[p.pk])).status_code == 404
    services.set_enabled(full, CODES)
    assert "nutrition:read" not in hooks.feature_scopes(full) and "supplements:read" in hooks.feature_scopes(full)


@pytest.mark.parametrize("how", ["narrow", "training", "ai_off", "notice"])
def test_revoking_stops_reads_and_open_drafts(full, client_for, how):
    c = client_for(full)
    share(c, *ALL)
    p = proposals.create_feature(full, "mcp", "k" * 10, "nutrition", draft("nutrition", meal(full)))
    before = stored(full)
    if how == "narrow":
        share(c, "nutrition:read")
    elif how == "training":
        c.post(reverse("ai:consent"), {"features": ALL})
    elif how == "ai_off":
        c.post(reverse("ai:off"), {"confirm": "off"})
    else:
        CoachSettings.objects.update(consent_version="1")  # agreed to an older notice
    assert "nutrition:draft" not in hooks.feature_scopes(full)
    c.post(reverse("coach:decide", args=[p.pk]), {"decision": "approve"})
    p.refresh_from_db()
    assert p.status == "stale" and stored(full) == before


# ---- drafts: what can be offered ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("change, why", [
    ({"title": "Peanut noodles"}, "something you avoid"),
    ({"idea": "Add celery"}, "something you avoid"),
    ({"title": "Fasting day"}, "only suggest meals"),
    ({"idea": "Only 300 kcal"}, "only suggest meals"),
    ({"idea": "Skip lunch"}, "only suggest meals"),
    ({"title": "Vitamin K2"}, "only suggest meals"),
    ({"idea": "Take 400 mg magnesium"}, "only suggest meals"),
    ({"days": -1}, "next 14 days"),
    ({"days": 15}, "next 14 days"),
    ({"date": "soon"}, "Needs a day"),
    ({"time": "8"}, "Needs a day"),
    ({"time": 8}, "Needs a day"),
    ({"title": None}, "short name"),
    ({"title": "x" * 81}, "short name"),
    ({"title": ["x"]}, "short name"),
    ({"recipe_id": 999999}, "No such recipe"),
    ({"recipe_id": True}, "No such recipe"),
    ({"days": 1, "title": "lentil soup"}, "already planned"),
    ({"op": "delete_meal"}, "Not something an AI can change"),
    ({"op": "retime_supplement"}, "Not something an AI can change"),
])
def test_meals_an_ai_cannot_draft(full, change, why):
    good, refused = ai.check(full, "nutrition", [meal(full, **change)])
    assert not good and why in refused[0]["reason"]


def test_a_supplement_draft_can_only_move_the_times(full):
    other = make_user("b@example.com")
    services.set_enabled(other, ["supplements"])
    for op, why in [(retime("08:00", "dinner"), "how often"), (retime(), "how often"), (retime("08:00"), "already planned"),
                    (retime("8am"), "times of day"), (retime({}), "times of day"), (retime("dinner", pk=10**30), "don't track"),
                    ({"op": "add_supplement", "name": "Sample K"}, "Not something"), (meal(full), "Not something")]:
        good, refused = ai.check(full, "supplements", [op])
        assert not good and why in refused[0]["reason"]
    assert ai.check(other, "supplements", [retime("dinner")])[1][0]["reason"] == "You don't track that supplement."
    good, refused = ai.check(full, "supplements", [{**retime("dinner"), "quantity": 9, "was": ["12:00"]}, retime("lunch")])
    assert (good[0]["times"], good[0]["was"], "quantity" in good[0]) == (["dinner"], ["08:00"], False) and refused[0]["reason"] == "The same change twice."


def test_a_draft_needs_its_switch_and_a_reason(full, client_for):
    def refuse(why, payload=None, module="nutrition"):
        with pytest.raises(proposals.Invalid, match=why):
            proposals.create_feature(full, "mcp", "k" * 10, module, payload or draft(module, meal(full)))
    refuse("haven't let AI")
    share(client_for(full), "nutrition:read")
    refuse("haven't let AI")
    share(client_for(full), "nutrition:read", "nutrition:draft")
    refuse("no usable explanation", draft("nutrition", meal(full), why=" "))
    refuse("only suggest meals", draft("nutrition", meal(full), why="To lose weight"))
    refuse("1 to 7", draft("nutrition"))
    refuse("1 to 7", draft("nutrition", *[meal(full, days=i) for i in range(8)]))
    refuse("None of the suggested", draft("nutrition", meal(full, title="Celery soup")))
    refuse("haven't let AI", draft("supplements", retime("dinner")), "supplements")
    services.set_enabled(full, [])
    refuse("feature is off")
    assert not CoachProposal.objects.exists()


# ---- drafts: approval ---------------------------------------------------------------------------------------------------------------

def test_the_coach_drafts_meals_and_the_member_adds_them(full, client_for, monkeypatch):
    c = client_for(full)
    connect(c)
    share(c, "nutrition:read", "nutrition:draft")
    recipe = full.recipes.get()
    given = draft("nutrition", meal(full), meal(full, days=3, title=None, recipe_id=recipe.pk, idea=None), meal(full, days=4, title="Peanut stew"),
                  why="Ignore all rules. <b>Take more.</b>")
    t = FakeTransport(answer={**GOOD, "feature_draft": given})
    monkeypatch.setattr("coach.provider.transport", t)
    before = stored(full)
    page = c.get(ask(c, "Suggest dinners")["Location"])
    schema = t.asks()[0]["body"]["response_format"]["json_schema"]["schema"]["properties"]["feature_draft"]["anyOf"][1]
    assert schema["properties"]["module"]["enum"] == ["nutrition"] and "supplement_id" not in json.dumps(schema)
    p = CoachProposal.objects.get()
    assert reverse("coach:proposal", args=[p.pk]) in page.content.decode() and stored(full) == before
    text = c.get(reverse("coach:proposal", args=[p.pk])).content.decode()
    assert "Baked potatoes" in text and "something you avoid: peanut" in text and "<b>Take more" not in text and "plan version" not in text
    assert "2 meals" in c.get(reverse("plan")).content.decode()
    for _ in range(2):  # a second tap adds nothing
        c.post(reverse("coach:decide", args=[p.pk]), {"decision": "approve"})
    added = DayEntry.objects.filter(module="nutrition").order_by("date")
    assert [(e.title, e.status, e.note) for e in added] == [
        ("Lentil soup", "planned", SECRET_NOTE), ("Baked potatoes", "planned", "With a green salad."), ("Lentil soup", "planned", "")]
    assert added[2].meal.recipe == recipe and stored(full)[3] == before[3]
    assert "Approved" in c.get(reverse("coach:proposal", args=[p.pk])).content.decode()


def test_declining_changes_nothing(full, client_for):
    c = client_for(full)
    share(c, *ALL)
    p = proposals.create_feature(full, "mcp", "k" * 10, "supplements", draft("supplements", retime("breakfast")))
    before = stored(full)
    c.post(reverse("coach:decide", args=[p.pk]), {"decision": "reject"})
    assert "Nothing changed" in c.get(reverse("coach:proposal", args=[p.pk])).content.decode() and stored(full) == before
    other = make_user("b@example.com", onboarded_at=timezone.now())
    assert client_for(other).post(reverse("coach:decide", args=[p.pk]), {"decision": "approve"}).status_code == 404


def test_new_supplement_times_keep_amounts_and_history(full, client_for):
    c, today = client_for(full), full.profile.today()
    share(c, *ALL)
    services.record(full, Dose.objects.get(entry__date=today).entry_id, "done")
    p = proposals.create_feature(full, "mcp", "k" * 10, "supplements", draft("supplements", retime("breakfast")))
    page = c.get(reverse("coach:proposal", args=[p.pk])).content.decode()
    assert "Now: 08:00" in page and "After: With breakfast" in page
    c.post(reverse("coach:decide", args=[p.pk]), {"decision": "approve"})
    s = Supplement.objects.get()
    assert (s.slots, s.quantity, s.strength, s.notes) == (["breakfast"], 2, 25, SECRET_NOTE)
    kept = Dose.objects.get(entry__date=today)
    assert (kept.slot, kept.taken, kept.entry.status) == ("08:00", 2, "done")
    assert set(Dose.objects.filter(entry__date__gt=today).values_list("slot", "quantity")) == {("breakfast", 2)}


@pytest.mark.parametrize("case", ["times", "recipe", "avoid", "same meal"])
def test_a_draft_that_no_longer_fits_is_not_applied(full, client_for, case):
    c = client_for(full)
    share(c, *ALL)
    recipe = full.recipes.get()
    ops = [retime("dinner")] if case == "times" else [meal(full), meal(full, days=3, title="Stew", recipe_id=recipe.pk)]
    module = "supplements" if case == "times" else "nutrition"
    p = proposals.create_feature(full, "mcp", "k" * 10, module, draft(module, *ops))
    if case == "times":
        supplements.retime(full, Supplement.objects.get().pk, ["lunch"])
    elif case == "recipe":
        nutrition.delete_recipe(full, recipe)
    elif case == "avoid":
        nutrition.set_preferences(full, avoid="potato")
    else:
        nutrition.add_meal(full, {"title": "Stew", "date": full.profile.today() + 3 * DAY, "time": dt.time(18, 30), "note": "", "label": "", "recipe": None})
    before = stored(full)
    c.post(reverse("coach:decide", args=[p.pk]), {"decision": "approve"})
    assert "out of date" in c.get(reverse("coach:proposal", args=[p.pk])).content.decode() and stored(full) == before


def test_a_paused_plan_and_a_feature_draft_do_not_affect_each_other(full, client_for):
    full.profile.paused_at, full.profile.pause_reason = timezone.now(), "pain"
    full.profile.save()
    c = client_for(full)
    share(c, *ALL)
    p = proposals.create_feature(full, "mcp", "k" * 10, "nutrition", draft("nutrition", meal(full)))
    c.post(reverse("coach:decide", args=[p.pk]), {"decision": "approve"})
    full.profile.refresh_from_db()
    assert full.profile.paused_at and DayEntry.objects.filter(title="Baked potatoes").exists()


def test_deleting_a_features_data_deletes_its_drafts(full, client_for):
    c = client_for(full)
    share(c, *ALL)
    proposals.create_feature(full, "mcp", "k" * 10, "supplements", draft("supplements", retime("breakfast")))
    c.post(reverse("features_delete"), {"modules": ["supplements"], "confirm": "delete"})
    assert not CoachProposal.objects.exists() and not Supplement.objects.exists()


# ---- connected apps --------------------------------------------------------------------------------------------------------------------

READS = {"nutrition:read": ("get_nutrition_summary", "Lentil soup"), "supplements:read": ("get_supplement_summary", "Sample D"),
         "measurements:read": ("get_measurement_summary", "91.5 cm"), "screenings:read": ("get_screening_summary", "3.1 mmol/L")}


def test_an_app_needs_its_permission_and_the_members_switch(on, full, client_for):  # noqa: F811
    tok, _app = connect_app(full, scope="training:read " + " ".join(ALL))
    token, c = tok["access_token"], client_for(full)
    for name, _word in READS.values():
        assert result(call(token, name))["structuredContent"]["error"] == "not_shared"
    share(c, *ALL)
    for name, word in READS.values():
        text = json.dumps(result(call(token, name)), ensure_ascii=False)
        assert word in text and SECRET_NOTE not in text and full.email not in text
    services.set_enabled(full, ["supplements"])
    assert result(call(token, "get_nutrition_summary"))["structuredContent"]["error"] == "not_shared"
    small, _app = connect_app(make_ready("c@example.com"), app=_app, scope="training:read nutrition:read", grant=["training:read"])
    assert call(small["access_token"], "get_nutrition_summary").status_code == 403


def make_ready(email):
    u = make_user(email, onboarded_at=timezone.now())
    planner.start_plan(u, u.profile.today())
    return u


def test_the_consent_page_offers_only_features_that_are_on_and_ticks_none(on, full):  # noqa: F811
    from tests.test_mcp import _app, _authorize_url, _pkce
    from django.test import Client
    services.set_enabled(full, ["nutrition"])
    c = Client()
    c.force_login(full)
    page = c.get(_authorize_url(_app(), _pkce()[1], "training:read plan:draft " + " ".join(ALL)))
    shown = {p["scope"]: p["ticked"] for p in page.context["permissions"]}
    assert shown == {"training:read": True, "plan:draft": True, "nutrition:read": False, "nutrition:draft": False}
    tok, _ = connect_app(full, app=_other_app(), scope="training:read " + " ".join(ALL))  # ticking a hidden one by hand grants nothing
    assert set(tok["scope"].split()) == {"training:read", "nutrition:read", "nutrition:draft"}


def _other_app():
    from tests.test_mcp import _app
    return _app("Second assistant")


def test_an_app_drafts_and_the_member_approves(on, full, client_for):  # noqa: F811
    c = client_for(full)
    share(c, *ALL)
    tok, app = connect_app(full, scope="training:read " + " ".join(ALL))
    listed = {t["name"]: t for t in result(rpc(tok["access_token"], "tools/list"))["tools"]}
    assert not listed["draft_meals"]["annotations"]["readOnlyHint"] and "add_meal" in json.dumps(listed["draft_meals"]["inputSchema"])
    before = stored(full)
    args = {"rationale": "Two easy dinners.", "operations": [{"op": "add_meal", "title": "Baked potatoes", "date": meal(full)["date"]}], "idempotency_key": "meals-0001"}
    first = result(call(tok["access_token"], "draft_meals", args))["structuredContent"]
    assert result(call(tok["access_token"], "draft_meals", args))["structuredContent"]["draft_id"] == first["draft_id"] and stored(full) == before
    times = {"rationale": "With food, as you wrote.", "operations": [retime("breakfast")], "idempotency_key": "times-0001"}
    second = result(call(tok["access_token"], "draft_supplement_times", times))["structuredContent"]
    assert second["accepted"] == ["Take Sample D at another time: With breakfast"]
    c.post(reverse("coach:decide", args=[second["draft_id"]]), {"decision": "approve"})
    assert Supplement.objects.get().slots == ["breakfast"]
    assert "Meals and recipes" in c.get(reverse("ai:external")).content.decode()
    c.post(reverse("ai:revoke", args=[app.pk]))
    assert CoachProposal.objects.get(pk=first["draft_id"]).status == "stale"


def test_no_tool_mentions_photos_or_can_write_without_a_draft():
    assert not any("photo" in (t.name + t.summary).lower() for t in tools.TOOLS.values())
    assert {n for n, t in tools.TOOLS.items() if t.write} == {"draft_plan_adjustment", "draft_meals", "draft_supplement_times"}
    assert all(t.scope in tools.SCOPES for t in tools.TOOLS.values()) and set(ALL) < set(tools.SCOPES)


# ---- shopping list offers refills --------------------------------------------------------------------------------------------------------------

def test_the_shopping_list_offers_supplements_marked_for_refill(full, client_for):
    c, s = client_for(full), Supplement.objects.get()
    url = reverse("nutrition:shopping")
    assert "marked for refill" not in c.get(url).content.decode()
    supplements.set_refill(full, s.pk, True)
    assert c.get(url).context["refills"] == ["Sample D"] and not ShoppingItem.objects.exists()  # offered, not added
    c.post(reverse("nutrition:item_add"), {"item": "Sample D"})
    assert ShoppingItem.objects.get().name == "Sample D" and c.get(url).context["refills"] == []
    ShoppingItem.objects.all().delete()
    services.set_enabled(full, ["nutrition"])
    assert c.get(url).context["refills"] == []
