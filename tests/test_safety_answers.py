"""Safety answers can be changed after onboarding. Synthetic data only."""
import pytest
from django.urls import reverse

from conftest import make_user
from training import engine, planner, year
from training.models import PlanVersion, SessionExercise
from training.views import SAFETY_QUESTIONS

pytestmark = pytest.mark.django_db
FINE = {"safety_injury": "no", "safety_overhead": "no", "safety_advised": "no"}
URL = "settings_safety"


@pytest.fixture(autouse=True)
def stages_on(settings):
    settings.P12_ACTIVE_STAGES = "1,2,3,4,5"


def member(answers=None, **kw):
    answers = {"injury": "yes", "overhead": "no", "advised": "no"} if answers is None else answers
    u = make_user(**{"equipment": ["band", "high_bar", "low_bar", "step"], "gentle_start": "yes" in answers.values(), "safety_answers": answers, **kw})
    planner.start_plan(u, u.profile.today())
    return u


def overhead(u):
    return SessionExercise.objects.filter(session__user=u, session__status="planned", exercise__overhead=True).exists()


def decide(c, decision="apply"):
    return c.post(reverse("settings_review_decide"), {"decision": decision})


def test_a_recovered_injury_opens_the_stages_after_a_preview(catalog, client_for):
    u = member()
    c, before = client_for(u), planner.latest_version(u)
    assert year.outlook(u)["next_stage"] == 2 and reverse(URL) in c.get(reverse("year")).content.decode()
    assert "No hanging or overhead" in c.get(reverse("profile")).content.decode()
    assert c.post(reverse(URL), {**FINE, "safety_injury": "recovered"}).url == reverse("settings_review")
    u.profile.refresh_from_db()
    assert u.profile.gentle_start and planner.latest_version(u) == before  # nothing before the member applies it
    assert "possible again" in c.get(reverse("settings_review")).content.decode()
    decide(c, "keep")
    u.profile.refresh_from_db()
    assert u.profile.gentle_start
    c.post(reverse(URL), {**FINE, "safety_injury": "recovered"})
    decide(c)
    u.profile.refresh_from_db()
    assert not u.profile.gentle_start and u.profile.safety_answers["injury"] == "recovered"
    v = planner.latest_version(u)
    assert v.number == before.number + 1 and v.stage == 1 and overhead(u)  # still by results, never a jump
    assert not year.outlook(u)["held"] and year.outlook(u)["goal_when"]


@pytest.mark.parametrize("code", [q[0] for q in SAFETY_QUESTIONS])
def test_any_current_problem_takes_overhead_work_out(catalog, client_for, code):
    u = member({}, current_pullups=4)
    assert planner.latest_version(u).stage == 4 and overhead(u)
    c = client_for(u)
    c.post(reverse(URL), {**FINE, f"safety_{code}": "yes"})
    decide(c)
    u.profile.refresh_from_db()
    assert u.profile.gentle_start and planner.latest_version(u).stage == 1 and not overhead(u)
    assert dict((x, s) for x, s, _ in engine.stage_gates(2, engine.inputs(u.profile)))["overhead"] == "blocked"


def test_lifting_it_needs_all_three_answers(catalog, client_for):
    u = member()
    c = client_for(u)
    for post in ({}, {"safety_injury": "no"}, {**FINE, "safety_advised": "maybe"}, {**FINE, "safety_overhead": "recovered"}):
        r = c.post(reverse(URL), post)
        assert r.status_code == 200 and "Answer all three" in r.content.decode()
    u.profile.refresh_from_db()
    assert u.profile.gentle_start and "p12_pending_settings" not in c.session


def test_an_answer_that_changes_nothing_in_the_plan_is_just_saved(catalog, client_for):
    u = member({"injury": "no", "overhead": "no", "advised": "no"})
    c, n = client_for(u), PlanVersion.objects.filter(user=u).count()
    assert c.post(reverse(URL), {**FINE, "safety_injury": "recovered"}).url == reverse("profile")
    u.profile.refresh_from_db()
    assert u.profile.safety_answers["injury"] == "recovered" and not u.profile.gentle_start
    assert PlanVersion.objects.filter(user=u).count() == n


def test_earlier_answers_stay_and_show_as_given(catalog, client_for):
    u = member()
    page = client_for(u).get(reverse(URL)).content.decode()
    u.profile.refresh_from_db()
    assert u.profile.gentle_start and u.profile.safety_answers["injury"] == "yes"
    assert page.count(" checked") == 3 and 'name="safety_injury" value="yes" checked' in page


def test_it_works_while_the_plan_is_paused(catalog, client_for):
    u = member()
    planner.pause(u, "other")
    c = client_for(u)
    c.post(reverse(URL), FINE)
    decide(c)
    u.profile.refresh_from_db()
    assert u.profile.paused_at and not u.profile.gentle_start
    planner.resume(u)
    assert overhead(u)


@pytest.mark.parametrize("answer, gentle", [("no", False), ("recovered", False), ("yes", True)])
def test_onboarding_asks_the_same(catalog, client_for, answer, gentle):
    c = client_for(make_user())
    page = c.post(reverse("onboarding"), {"step": 5}).content.decode()
    assert "Yes, fully recovered" in page
    c.post(reverse("onboarding"), {"step": 6, **FINE, "safety_injury": answer})
    assert c.session["onboarding"]["gentle_start"] is gentle
