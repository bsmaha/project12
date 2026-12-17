"""Engine (#12) through the app and API: onboarding inputs, previewed settings changes, plan status, the check-in,
v2 template import, and accounts whose plan predates the engine (v1 templates)."""
import json

import pytest
from django.test import Client
from django.urls import reverse

from conftest import make_user
from training import adjust, engine, planner
from training.models import PlanVersion, PullupTest


def onboard(c, first, days=("mon", "wed", "fri"), equipment=("low_bar", "band")):
    steps = [first, {"goal_pullups": 10, "target_mode": "none"}, {"session_minutes": 15},
             {"strength_days": list(days)}, {"equipment": list(equipment)}, {"safety_overhead": "yes"}, {}]
    r = None
    for i, data in enumerate(steps, start=1):
        r = c.post(reverse("onboarding"), {"step": i, "next": "1", "tz": "Europe/Kyiv", **data})
    return r


@pytest.mark.django_db
def test_onboarding_unknown_baseline_two_days(catalog):
    u = make_user("o@example.com")
    c = Client()
    c.force_login(u)
    r = onboard(c, {"current_pullups": "", "pullups_unknown": "1", "experience": "regular"}, days=("tue", "fri"))
    assert r["Location"] == reverse("today")
    u.refresh_from_db()
    assert u.profile.pullups_known is False and u.profile.experience == "regular"
    assert not PullupTest.objects.filter(user=u).exists()  # unknown is not recorded as zero
    v = planner.latest_version(u)
    assert v.stage == 1 and len(v.template["strength"]) == 2
    assert u.profile.strength_day_list == ["tue", "fri"]


@pytest.mark.django_db
def test_onboarding_rejects_one_or_four_days(catalog):
    u = make_user("o2@example.com")
    c = Client()
    c.force_login(u)
    for days in (["mon"], ["mon", "wed", "fri", "sun"]):
        r = c.post(reverse("onboarding"), {"step": 4, "next": "1", "strength_days": days})
        assert r.status_code == 200  # stays on the step with an error


@pytest.mark.django_db
def test_settings_change_is_previewed_then_applied_or_kept(planned_user, client_for):
    c = client_for(planned_user)
    before = planner.latest_version(planned_user).number
    r = c.post(reverse("settings_schedule"), {"strength_days": ["tue", "fri"], "session_minutes": 15})
    assert r["Location"] == reverse("settings_review")
    assert c.get(reverse("settings_review")).status_code == 200
    planned_user.profile.refresh_from_db()
    assert planned_user.profile.strength_days == "mon,wed,fri"  # nothing saved by the preview
    c.post(reverse("settings_review_decide"), {"decision": "keep"})
    assert planner.latest_version(planned_user).number == before
    c.post(reverse("settings_schedule"), {"strength_days": ["tue", "fri"], "session_minutes": 15})
    c.post(reverse("settings_review_decide"), {"decision": "apply"})
    planned_user.profile.refresh_from_db()
    assert planned_user.profile.strength_days == "tue,fri"
    assert planner.latest_version(planned_user).number == before + 1
    # replaying the same apply does nothing: the pending change was consumed
    c.post(reverse("settings_review_decide"), {"decision": "apply"})
    assert planner.latest_version(planned_user).number == before + 1


@pytest.mark.django_db
def test_stale_settings_preview_changes_nothing(planned_user, client_for):
    c = client_for(planned_user)
    c.post(reverse("settings_goal"), {"goal_pullups": 3})
    planner.revise_from_settings(planned_user, "Something else changed the plan first")
    n = planner.latest_version(planned_user).number
    c.post(reverse("settings_review_decide"), {"decision": "apply"})
    planned_user.profile.refresh_from_db()
    assert planned_user.profile.goal_pullups != 3 and planner.latest_version(planned_user).number == n


@pytest.mark.django_db
def test_plan_status_api_is_private_and_complete(planned_user, client_for):
    assert Client().get(reverse("api:plan_status")).status_code in (401, 403, 302)
    data = client_for(planned_user).get(reverse("api:plan_status")).json()
    assert data["stage"] == 1 and data["rules"] and data["decision"] in engine.DECISION_LABELS
    assert {c["code"] for c in data["checks"]} >= {"sessions", "no_pain"}
    other = make_user("x@example.com", strength_days="mon,wed,fri")
    planner.start_plan(other, planned_user.profile.today())
    assert client_for(other).get(reverse("api:plan_status")).json()["plan_version"] == 1  # own plan only


@pytest.mark.django_db
def test_pages_show_stage_and_decision(planned_user, client_for):
    c = client_for(planned_user)
    for name in ("plan", "today", "progress"):
        assert c.get(reverse(name)).status_code == 200
    assert "Stage 1" in c.get(reverse("plan")).content.decode()


@pytest.mark.django_db
def test_v2_template_round_trips_through_import(planned_user, client_for):
    c = client_for(planned_user)
    exported = c.get(reverse("api:export")).json()["plan_versions"][-1]["template"]
    assert exported["schema"] == "project12.template.v2" and exported["meta"]["stage"] == 1
    import datetime as dt
    doc = {"schema_version": "project12.plan_revision.v1", "base_plan_version": 1,
           "effective_date": (planned_user.profile.today() + dt.timedelta(days=1)).isoformat(),
           "template": exported, "rationale": "round trip"}
    r = c.post(reverse("api:imports"), json.dumps(doc), content_type="application/json")
    assert r.status_code == 201, r.json()
    assert c.post(reverse("api:import_apply", args=[r.json()["token"]])).json()["applied"] is True
    meta = planner.latest_version(planned_user).template["meta"]
    assert meta["imported"] is True and meta["stage"] == 1


@pytest.mark.django_db
def test_v1_template_accounts_keep_working(planned_user, client_for):
    """A plan written before the engine (no schema, no meta) reads as its version's stage in build mode."""
    v = planner.latest_version(planned_user)
    v1 = {"strength": [{"title": t["title"], "items": [{k: i[k] for k in ("exercise", "sets", "target")} for i in t["items"]]}
                       for t in v.template["strength"]],
          "mobility": [{"title": t["title"], "items": [{k: i[k] for k in ("exercise", "sets", "target")} for i in t["items"]]}
                       for t in v.template["mobility"]]}
    PlanVersion.objects.filter(pk=v.pk).update(template=v1)
    assert engine.meta_of(v1, 1)["stage"] == 1 and engine.meta_of(v1, 1)["mode"] == "build"
    c = client_for(planned_user)
    for name in ("plan", "today", "progress"):
        assert c.get(reverse(name)).status_code == 200
    assert c.get(reverse("api:plan_status")).status_code == 200
    adjust.suggestions(planned_user)
    planner.revise_from_settings(planned_user, "settings")
    assert planner.latest_version(planned_user).template["schema"] == "project12.template.v2"


@pytest.mark.django_db
@pytest.mark.parametrize("tz,start", [("America/New_York", "2027-03-08"), ("Europe/Kyiv", "2027-10-25")])
def test_schedule_across_dst_keeps_days_and_rest(catalog, monkeypatch, tz, start):
    import datetime as dt
    from django.utils import timezone
    from training.models import ScheduledSession
    u = make_user(f"dst-{tz[:3].lower()}@example.com", strength_days="mon,wed,fri", timezone=tz)
    first = dt.date.fromisoformat(start)
    planner.start_plan(u, first)
    for d in range(0, 21):
        when = dt.datetime.combine(first + dt.timedelta(days=d), dt.time(23, 30), tzinfo=dt.timezone.utc)
        monkeypatch.setattr(timezone, "now", lambda w=when: w)
        planner.ensure_horizon(u)
    strength = list(ScheduledSession.objects.filter(user=u, kind="strength").values_list("date", flat=True))
    assert len(strength) == len(set(strength))
    assert {d.weekday() for d in strength} <= {0, 2, 4}
    assert engine.stage_status(u)["decision"] in engine.DECISION_LABELS
