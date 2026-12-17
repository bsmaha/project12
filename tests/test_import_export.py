import io
import json

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from conftest import due
from training import planner
from training.models import ImportAudit, ScheduledSession, SetResult


def revision(user, **over):
    v = planner.latest_version(user)
    doc = {"schema_version": "project12.plan_revision.v1", "base_plan_version": v.number,
           "effective_date": user.profile.today().isoformat(), "template": {
               "strength": [{"title": "A", "items": [{"exercise": "low-bar-row", "sets": 3, "target": 7}]},
                            {"title": "B", "items": [{"exercise": "squat", "sets": 2, "target": 10}]}],
               "mobility": [{"title": "M", "items": [{"exercise": "wall-slide", "sets": 1, "target": 8}]}]},
           "rationale": "synthetic"}
    doc.update(over)
    return doc


def upload(c, doc):
    f = SimpleUploadedFile("plan.json", json.dumps(doc).encode(), content_type="application/json")
    return c.post(reverse("data:import_upload"), {"file": f})


@pytest.mark.django_db
@pytest.mark.parametrize("over,needle", [
    ({"schema_version": "x"}, "Unknown schema_version"),
    ({"base_plan_version": 99}, "based on plan v99"),
    ({"strength_days": ["mon", "tue", "fri"]}, "in a row"),
    ({"rationale": "<script>alert(1)</script>"}, "HTML"),
    ({"effective_date": "2000-01-01"}, "past"),
])
def test_import_rejects(planned_user, client_for, over, needle):
    c = client_for(planned_user)
    r = upload(c, revision(planned_user, **over))
    page = c.get(r["Location"]).content.decode()
    assert needle in page and "can't be applied" in page
    assert planner.latest_version(planned_user).number == 1


@pytest.mark.django_db
def test_import_rejects_unknown_exercise_and_oversize(planned_user, client_for):
    c = client_for(planned_user)
    doc = revision(planned_user)
    doc["template"]["strength"][0]["items"][0]["exercise"] = "muscle-up"
    assert "Unknown exercise ID" in c.get(upload(c, doc)["Location"]).content.decode()
    big = SimpleUploadedFile("big.json", b"{" + b" " * 70000 + b"}")
    assert c.post(reverse("data:import_upload"), {"file": big}).status_code == 400


@pytest.mark.django_db
def test_import_apply_future_only_idempotent_history_immutable(planned_user, client_for):
    c = client_for(planned_user)
    today = planned_user.profile.today()
    past = ScheduledSession.objects.filter(user=planned_user, date__lt=today).first() or ScheduledSession.objects.filter(user=planned_user).order_by("date").first()
    st = SetResult.objects.filter(attempt__session=past).first()
    if past.date < today:  # a session started back then (training an old unstarted session is refused)
        past.started_at = timezone.now()
        past.save(update_fields=["started_at"])
    else:
        due(past)
    c.post(reverse("workouts:log_set", args=[st.pk]), {"actual": 2})
    started_ids = set(ScheduledSession.objects.filter(user=planned_user, started_at__isnull=False).values_list("pk", flat=True))
    loc = upload(c, revision(planned_user))["Location"]
    token = loc.rstrip("/").split("/")[-1]
    assert c.get(loc).context["preview"]["can_apply"]
    for _ in range(2):
        c.post(reverse("data:import_apply", args=[token]))
    assert planner.latest_version(planned_user).number == 2
    assert ImportAudit.objects.get(token=token).status == "applied"
    st.refresh_from_db()
    assert st.actual == 2
    assert started_ids <= set(ScheduledSession.objects.filter(user=planned_user).values_list("pk", flat=True))
    fut = ScheduledSession.objects.filter(user=planned_user, date__gte=today, started_at__isnull=True, kind="strength").first()
    assert fut.plan_version.number == 2


@pytest.mark.django_db
def test_export_round_trip_shapes(planned_user, client_for):
    c = client_for(planned_user)
    st = SetResult.objects.filter(attempt__session__user=planned_user).first()
    due(st.attempt.session)
    c.post(reverse("workouts:log_set", args=[st.pk]), {"actual": 0})
    data = json.loads(c.get(reverse("data:export") + "?format=json&include=profile&include=plan&include=sessions").content)
    assert data["schema_version"] == "project12.export.v1"
    assert "email" not in json.dumps(data) and "password" not in json.dumps(data)
    assert "limitations" not in data  # notes are off unless asked
    sets = [x for s in data["sessions"] for e in s["exercises"] for x in e["sets"]]
    assert any(x["actual"] == 0 for x in sets) and any(x["actual"] is None for x in sets)
    csv = c.get(reverse("data:export") + "?format=csv").content.decode()
    assert csv.splitlines()[0].startswith("session_date,")
    # the exported template re-imports as a revision
    doc = revision(planned_user, template={k: data["plan_versions"][0]["template"][k] for k in ("strength", "mobility")})
    assert c.get(upload(c, doc)["Location"]).context["preview"]["can_apply"]
