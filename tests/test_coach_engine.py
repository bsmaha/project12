"""#5/#6 against the #12 engine: the shared context carries the stage checks, and an AI can only propose accepting a
suggestion that eases the plan."""
import datetime as dt

import pytest

from coach import context, proposals
from training import adjust
from tests.test_engine import finish, row_sessions, row_suggestion


def test_only_easing_suggestions_are_ai_acceptable():
    ok = [{"kind": k} for k in ("reduce", "restart", "stage_down", "frequency", "maintain")] + [{"kind": "variant", "direction": "down"}]
    no = [{"kind": k} for k in ("progress", "stage_up")] + [{"kind": "variant", "direction": "up"}]
    assert all(adjust.ai_may_accept(s) for s in ok) and not any(adjust.ai_may_accept(s) for s in no)


@pytest.mark.django_db
def test_context_has_stage_checks_and_marks_suggestions(planned_user):
    today = planned_user.profile.today()
    for s, d in zip(row_sessions(planned_user, 2), (5, 3), strict=True):
        finish(s, today - dt.timedelta(days=d))
    ctx, used = context.build(planned_user)
    assert ctx["stage"]["stage"] == 1 and ctx["stage"]["decision"] and ctx["stage"]["rules_version"]
    assert {c["code"] for c in ctx["stage"]["checks"]} >= {"sessions", "key_lift", "no_pain"}
    step = next(x for x in ctx["open_suggestions"] if x["kind"] == "progress")
    assert step["ai_may_accept"] is False


@pytest.mark.django_db
def test_ai_cannot_accept_a_step_up_but_can_accept_a_reduction(planned_user):
    from training import planner
    today = planned_user.profile.today()
    for s, d in zip(row_sessions(planned_user, 2), (5, 3), strict=True):
        finish(s, today - dt.timedelta(days=d))
    up = row_suggestion(planned_user)
    v = planner.latest_version(planned_user).number
    payload = {"plan_version": v, "rationale": "more", "operations": [
        {"op": "accept_suggestion", "suggestion_key": up["key"], "session_id": None, "exercise": None, "alternative": None}]}
    with pytest.raises(proposals.Invalid):
        proposals.validate(planned_user, payload)
    for s, d in zip(row_sessions(planned_user, 2), (2, 1), strict=True):
        finish(s, today - dt.timedelta(days=d), short_by=2)
    down = row_suggestion(planned_user)
    assert down["kind"] == "reduce"
    payload["operations"][0]["suggestion_key"] = down["key"]
    good, refused = proposals.validate(planned_user, payload)
    assert good[0]["suggestion_key"] == down["key"] and not refused
