"""Regressions for the PR #14 integration review: every path that prescribes or changes training enforces the same
stage gate, bounds, units, session budget and locking. Synthetic members only."""
import copy
import datetime as dt
import json

import pytest
from django.urls import reverse
from django.utils import timezone

from conftest import due, make_user
from training import engine, exchange, planner, workouts
from training.models import Exercise, ExerciseAlternative, ImportAudit, PlanVersion, ScheduledSession, SessionExercise


def revision(user, items=None, **over):
    v = planner.latest_version(user)
    doc = {"schema_version": "project12.plan_revision.v1", "base_plan_version": v.number,
           "effective_date": (user.profile.today() + dt.timedelta(days=1)).isoformat(),
           "template": {"strength": [{"title": "A", "items": items or [{"exercise": "low-bar-row", "sets": 2, "target": 6}]}]},
           "rationale": "synthetic"}
    doc.update(over)
    return doc


def previewed(user, doc):
    """An import previewed before something changed (settings, stage gate): the apply step must re-check it."""
    return ImportAudit.objects.create(user=user, token="t" * 32, filename="plan.json", payload=doc,
                                      base_version=doc["base_plan_version"], status="previewed")


def slugs(user, since):
    return set(SessionExercise.objects.filter(session__user=user, session__date__gte=since)
               .values_list("exercise__slug", flat=True))


# ---- 1. stage gate on import, apply, rollback and materialization -----------------------------------------------------

@pytest.mark.django_db
def test_import_refuses_unreviewed_later_stage_movement(planned_user, settings):
    settings.P12_ACTIVE_STAGES = "1"
    errors, _w, _c = exchange.validate(planned_user, revision(planned_user, [{"exercise": "assisted-pull-up", "sets": 2, "target": 3}]))
    assert any("Assisted" in e or "stage" in e for e in errors)


@pytest.mark.django_db
def test_import_apply_rechecks_the_stage_gate(planned_user, settings):
    settings.P12_ACTIVE_STAGES = "1"
    doc = revision(planned_user, [{"exercise": "assisted-pull-up", "sets": 2, "target": 3}])
    audit = previewed(planned_user, doc)
    version, errors = exchange.apply_audit(planned_user, audit.token)
    assert version is None and errors
    assert planner.latest_version(planned_user).number == 1
    assert "assisted-pull-up" not in slugs(planned_user, planned_user.profile.today())


@pytest.mark.django_db
def test_rollback_to_a_template_that_is_no_longer_allowed_is_refused(planned_user, client_for, settings):
    settings.P12_ACTIVE_STAGES = "1"
    bad = copy.deepcopy(planner.latest_version(planned_user).template)
    bad["strength"][0]["items"].append({"exercise": "assisted-pull-up", "sets": 2, "target": 3})
    today = planned_user.profile.today()
    old = planner.new_version(planned_user, bad, "import", today, "an old revision")  # stored before the gate existed
    planner.new_version(planned_user, copy.deepcopy(planner.latest_version(planned_user).template), "settings", today)
    latest = planner.latest_version(planned_user).number
    r = client_for(planned_user).post(reverse("data:rollback", args=[old.number]))
    assert planner.latest_version(planned_user).number == latest
    assert r.status_code in (200, 400)


@pytest.mark.django_db
def test_sessions_never_materialize_a_gated_movement(planned_user, settings):
    """Defence in depth: even a stored template that names a later-stage movement prescribes nothing from it."""
    settings.P12_ACTIVE_STAGES = "1"
    tpl = copy.deepcopy(planner.latest_version(planned_user).template)
    for day in tpl["strength"]:
        day["items"].insert(0, {"exercise": "assisted-pull-up", "sets": 2, "target": 3})
    today = planned_user.profile.today()
    v = planner.new_version(planned_user, tpl, "import", today + dt.timedelta(days=1), "stored")
    planner.regenerate(planned_user, v, today + dt.timedelta(days=1))
    assert "assisted-pull-up" not in slugs(planned_user, today + dt.timedelta(days=1))


@pytest.mark.django_db
def test_public_page_marks_draft_movements(client, catalog):
    page = client.get(reverse("exercise", args=["assisted-pull-up"])).content.decode()
    assert "No exercise professional has reviewed this movement" in page and "not part of any plan" not in page  # plans can include it


# ---- 2. import bounds, two-day plans, budget and stale settings ---------------------------------------------------------

@pytest.mark.django_db
@pytest.mark.parametrize("item", [
    {"exercise": "low-bar-row", "sets": 5, "target": 6},     # above the exercise's set limit
    {"exercise": "low-bar-row", "sets": 2, "target": 30},    # above its rep limit
    {"exercise": "plank", "sets": 2, "target": 120},         # above the seconds limit
    {"exercise": "squat", "sets": 2, "target": 1},           # below the floor
])
def test_import_refuses_prescriptions_outside_the_exercise_limits(planned_user, item):
    errors, _w, _c = exchange.validate(planned_user, revision(planned_user, [item]))
    assert errors


@pytest.mark.django_db
def test_import_refuses_a_day_longer_than_the_members_sessions(planned_user):
    p = planned_user.profile
    p.session_minutes = 15
    p.save()
    items = [{"exercise": s, "sets": 3, "target": 12} for s in ("low-bar-row", "squat", "incline-push-up", "wall-push-up")]
    items += [{"exercise": "plank", "sets": 3, "target": 60}, {"exercise": "band-external-rotation", "sets": 3, "target": 15}]
    errors, _w, _c = exchange.validate(planned_user, revision(planned_user, items))
    assert any("minutes" in e for e in errors)


@pytest.mark.django_db
def test_two_day_engine_plan_round_trips(catalog, client_for):
    u = make_user("two@example.com", strength_days="mon,thu", onboarded_at=timezone.now())
    today = timezone.now().date()
    planner.start_plan(u, today - dt.timedelta(days=today.weekday()))
    planner.revise_from_settings(u)
    c = client_for(u)
    exported = c.get(reverse("api:export")).json()["plan_versions"][-1]["template"]
    doc = {"schema_version": "project12.plan_revision.v1", "base_plan_version": planner.latest_version(u).number,
           "effective_date": (u.profile.today() + dt.timedelta(days=1)).isoformat(), "strength_days": ["mon", "thu"],
           "template": exported, "rationale": "two days"}
    r = c.post(reverse("api:imports"), json.dumps(doc), content_type="application/json")
    assert r.status_code == 201, r.json()
    assert c.post(reverse("api:import_apply", args=[r.json()["token"]])).json()["applied"] is True


@pytest.mark.django_db
def test_import_apply_rechecks_current_settings(planned_user):
    """Previewed with a high bar and no gentle start; by apply time the member turned gentle start on."""
    doc = revision(planned_user, [{"exercise": "low-bar-row", "sets": 2, "target": 6},
                                  {"exercise": "scapular-pull", "sets": 2, "target": 5}])
    assert exchange.validate(planned_user, doc)[0] == []
    audit = previewed(planned_user, doc)
    p = planned_user.profile
    p.gentle_start = True
    p.save()
    version, errors = exchange.apply_audit(planned_user, audit.token)
    assert version is None and errors
    assert planner.latest_version(planned_user).number == 1


# ---- 3. alternatives keep the unit and dose ----------------------------------------------------------------------------

def _cross_unit_link():
    """A link an older catalog load could have left in the database."""
    plank, bug = Exercise.objects.get(slug="plank"), Exercise.objects.get(slug="dead-bug")
    ExerciseAlternative.objects.get_or_create(exercise=plank, alternative=bug, defaults={"note": "old"})
    return plank, bug


@pytest.mark.django_db
def test_catalog_has_no_cross_unit_alternatives(catalog):
    for a, b, _note in __import__("training.catalog", fromlist=["x"]).ALTERNATIVES:
        assert engine.EXERCISES[a].get("unit", "reps") == engine.EXERCISES[b].get("unit", "reps"), (a, b)


@pytest.mark.django_db
def test_manual_swap_refuses_a_different_unit(planned_user):
    plank, bug = _cross_unit_link()
    a = SessionExercise.objects.filter(session__user=planned_user, exercise=plank).order_by("session__date").first()
    due(a.session)
    workouts.start(planned_user, a.session.pk)
    with pytest.raises(workouts.Refused):
        workouts.swap(planned_user, a.pk, bug)
    a.refresh_from_db()
    assert a.exercise == plank and a.unit == "seconds"


@pytest.mark.django_db
def test_ai_swap_refuses_a_different_unit(planned_user):
    from coach import proposals
    _cross_unit_link()
    s = (ScheduledSession.objects.filter(user=planned_user, date__gt=planned_user.profile.today(), attempts__exercise__slug="plank")
         .order_by("date").first())
    payload = {"plan_version": planner.latest_version(planned_user).number, "rationale": "core",
               "operations": [{"op": "swap", "session_id": s.pk, "exercise": "plank", "alternative": "dead-bug",
                               "suggestion_key": None}]}
    with pytest.raises(proposals.Invalid):
        proposals.validate(planned_user, payload)


@pytest.mark.django_db
def test_plan_fallback_never_changes_the_unit(catalog):
    """A member without the row's equipment gets an omission, not a seconds-based core hold measured in reps."""
    u = make_user("nobar@example.com", equipment=[])
    row, plank = Exercise.objects.get(slug="low-bar-row"), Exercise.objects.get(slug="plank")
    ExerciseAlternative.objects.get_or_create(exercise=row, alternative=plank, defaults={"note": "old"})
    exercises = {e.slug: e for e in Exercise.objects.prefetch_related("alternative_links__alternative")}
    assert planner.resolve_exercise("low-bar-row", u.profile, exercises) is None


# ---- 4. only completed sessions count toward a stage ----------------------------------------------------------------

@pytest.mark.django_db
def test_partial_sessions_do_not_count_toward_the_stage(planned_user):
    today = planned_user.profile.today()
    past = list(ScheduledSession.objects.filter(user=planned_user, kind="strength").order_by("date")[:3])
    for s in past:
        s.started_at = s.finished_at = timezone.now()
        s.status = "partial"
        s.save()
    st = engine.stage_status(planned_user, today)
    check = next(c for c in st["checks"] if c["code"] == "sessions")
    assert check["label"].startswith("0 of")
    for s in past:
        s.status = "completed"
        s.save()
    check = next(c for c in engine.stage_status(planned_user, today)["checks"] if c["code"] == "sessions")
    assert check["label"].startswith("3 of")


# ---- 6. AI proposal apply: lock, re-check, all or nothing ------------------------------------------------------------

def _proposal(user, ops):
    from coach.models import CoachProposal
    return CoachProposal.objects.create(user=user, source="mcp", idempotency_key=f"k-{len(ops)}-{ops[0]['session_id']}",
                                        plan_version=planner.latest_version(user).number, rationale="lighter",
                                        operations=ops, refused=[])


def _future(user, n=2):
    return list(ScheduledSession.objects.filter(user=user, kind="strength", date__gt=user.profile.today())
                .order_by("date")[:n])


@pytest.mark.django_db
def test_workout_started_during_apply_is_not_changed(planned_user, monkeypatch):
    from coach import proposals
    s = _future(planned_user, 1)[0]
    p = _proposal(planned_user, [{"op": "shorten", "session_id": s.pk}])
    real = proposals.validate

    def racing(user, payload):  # the member starts this workout right after the check
        out = real(user, payload)
        ScheduledSession.objects.filter(pk=s.pk).update(started_at=timezone.now(), status="in_progress")
        return out
    monkeypatch.setattr(proposals, "validate", racing)
    with pytest.raises(proposals.Stale):
        proposals.apply(planned_user, p.pk)
    s.refresh_from_db()
    p.refresh_from_db()
    assert not s.short and p.status == "stale"


@pytest.mark.django_db
def test_failed_multi_change_apply_rolls_back_cleanly(planned_user, monkeypatch):
    from coach import proposals
    first, second = _future(planned_user, 2)
    p = _proposal(planned_user, [{"op": "shorten", "session_id": first.pk}, {"op": "postpone", "session_id": second.pk}])
    monkeypatch.setattr(planner, "postpone", lambda session: (_ for _ in ()).throw(ValueError("no slot found")))
    with pytest.raises(proposals.Stale):
        proposals.apply(planned_user, p.pk)
    first.refresh_from_db()
    p.refresh_from_db()
    assert not first.short and p.status == "stale"
    assert PlanVersion.objects.filter(user=planned_user).count() == 1


@pytest.mark.django_db
def test_unrated_session_is_unknown_not_comfortable_and_missing_checkin_is_no_penalty(planned_user):
    s = ScheduledSession.objects.filter(user=planned_user, kind="strength").order_by("date").first()
    a = s.attempts.order_by("order").first()
    for x in a.sets.all():
        x.status, x.actual, x.logged_at = "completed", x.target, timezone.now()
        x.save()
    s.status, s.started_at, s.finished_at, s.difficulty, s.next_day_feeling = "completed", timezone.now(), timezone.now(), "", ""
    s.save()
    a = SessionExercise.objects.get(pk=a.pk)
    assert engine.classify(a) == "incomplete"  # no rating: no credit toward a step up
    s.difficulty = "moderate"
    s.save()
    assert engine.classify(SessionExercise.objects.get(pk=a.pk)) == "comfortable"  # next-day check-in skipped: fine


# ---- re-review of fdd4577 ----------------------------------------------------------------------------------------------

@pytest.mark.django_db
def test_import_refuses_strength_work_on_a_mobility_day(planned_user):
    doc = revision(planned_user)
    doc["template"]["mobility"] = [{"title": "M", "items": [{"exercise": "low-bar-row", "sets": 3, "target": 12},
                                                            {"exercise": "squat", "sets": 3, "target": 15}]}]
    errors, _w, _c = exchange.validate(planned_user, doc)
    assert any("mobility" in e.lower() for e in errors)


@pytest.mark.django_db
def test_mobility_day_never_materializes_strength_work(planned_user):
    tpl = copy.deepcopy(planner.latest_version(planned_user).template)
    tpl["mobility"] = [{"title": "M", "items": [{"exercise": "squat", "sets": 3, "target": 15},
                                                {"exercise": "wall-slide", "sets": 2, "target": 8}]}]
    start = planned_user.profile.today() + dt.timedelta(days=1)
    planner.regenerate(planned_user, planner.new_version(planned_user, tpl, "import", start, "stored"), start)
    on_mobility = set(SessionExercise.objects.filter(session__user=planned_user, session__kind="mobility",
                                                     session__date__gte=start).values_list("exercise__slug", flat=True))
    assert on_mobility and "squat" not in on_mobility


@pytest.mark.django_db
def test_client_flags_cannot_buy_an_over_budget_day(planned_user):
    p = planned_user.profile
    p.session_minutes = 15
    p.save()
    items = [{"exercise": "low-bar-row", "sets": 2, "target": 12, "main": True}]
    items += [{"exercise": s, "sets": 2, "target": t, "required": True} for s, t in
              (("squat", 15), ("incline-push-up", 12), ("plank", 45), ("dead-bug", 10), ("band-external-rotation", 15))]
    errors, _w, _c = exchange.validate(planned_user, revision(planned_user, items))
    assert any("minutes" in e for e in errors)


def _squat_at(user, sets, target):
    a = (SessionExercise.objects.filter(session__user=user, exercise__slug="squat", session__date__gt=user.profile.today())
         .order_by("session__date").first())
    a.sets_planned, a.target = sets, target
    a.save()
    a.sets.all().delete()
    for n in range(1, sets + 1):
        a.sets.create(number=n, target=target)
    return a


@pytest.mark.django_db
def test_manual_swap_refuses_a_dose_the_alternative_does_not_allow(planned_user):
    a = _squat_at(planned_user, 3, 15)  # squat allows 15; sit-to-stand at most 12
    due(a.session)
    workouts.start(planned_user, a.session.pk)
    with pytest.raises(workouts.Refused):
        workouts.swap(planned_user, a.pk, Exercise.objects.get(slug="sit-to-stand"))
    a.refresh_from_db()
    assert a.exercise.slug == "squat" and a.target == 15


@pytest.mark.django_db
def test_ai_swap_refuses_a_dose_the_alternative_does_not_allow(planned_user):
    from coach import proposals
    a = _squat_at(planned_user, 3, 15)
    payload = {"plan_version": planner.latest_version(planned_user).number, "rationale": "easier legs",
               "operations": [{"op": "swap", "session_id": a.session_id, "exercise": "squat", "alternative": "sit-to-stand",
                               "suggestion_key": None}]}
    with pytest.raises(proposals.Invalid):
        proposals.validate(planned_user, payload)


@pytest.mark.django_db
def test_schema_describes_the_rules_that_are_enforced(client, catalog):
    doc = client.get(reverse("data:schema")).json()
    rules = " ".join(doc["rules"])
    assert "exactly three" not in rules and "sets 1–5" not in rules
    assert "2 or 3" in rules
    assert doc["exercise_ids"]["sit-to-stand"]["target"] == [6, 12]


@pytest.mark.django_db
@pytest.mark.parametrize("path", ["import", "rollback"])
def test_plan_writes_lock_the_member_before_checking(planned_user, client_for, path):
    """Import apply and rollback take the same lock as a settings change, then check the fresh profile under it,
    so a stale revision can't overwrite new restrictions or race to a duplicate version number."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    with CaptureQueriesContext(connection) as q:
        if path == "import":
            exchange.apply_audit(planned_user, previewed(planned_user, revision(planned_user)).token)
        else:
            client_for(planned_user).post(reverse("data:rollback", args=[1]))
    sql = [x["sql"] for x in q.captured_queries]
    lock = next((i for i, s in enumerate(sql) if "accounts_profile" in s and "FOR UPDATE" in s), None)
    write = next((i for i, s in enumerate(sql) if s.startswith("INSERT INTO \"training_planversion\"")), None)
    assert lock is not None and write is not None and lock < write
