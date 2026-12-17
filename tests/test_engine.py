"""The deterministic training engine (#12): personalization, one-variable progression from comparable evidence,
stage checks, member-approved transitions, and simulated members walked through every stage.
Simulations test the algorithm against synthetic data; they are not predictions about real people."""
import datetime as dt

import pytest
from django.utils import timezone

from conftest import make_user
from training import adjust, engine, planner
from training import stages as S
from training.models import PlanVersion, PullupTest, ScheduledSession, SessionExercise

ALL = "1,2,3,4,5"


def inp(**kw):
    d = {"baseline": 0, "goal": 12, "aspiration_date": None, "experience": "new", "days": ["mon", "wed", "fri"],
         "minutes": 15, "equipment": ["band", "high_bar", "low_bar", "step"], "overhead_restricted": False}
    d.update(kw)
    return d


def main_item(t):
    return next(i for i in engine.items_of(t) if i.get("main"))


def slugs(t):
    return {i["exercise"] for i in engine.items_of(t)}


# ---- prescription: inputs really change the plan --------------------------------------------------------------------

def test_same_inputs_same_plan():
    assert engine.build(inp()) == engine.build(inp())


def test_baseline_sets_the_entry_stage_and_starting_numbers(settings):
    settings.P12_ACTIVE_STAGES = ALL
    zero, one, three, eight = (engine.build(inp(baseline=b)) for b in (0, 1, 3, 8))
    assert [t["meta"]["stage"] for t in (zero, one, three, eight)] == [1, 3, 4, 5]
    assert main_item(zero)["exercise"] == "low-bar-row"
    assert (main_item(one)["exercise"], main_item(one)["target"]) == ("pull-up", 1)
    assert main_item(three)["target"] == 2 and main_item(eight)["target"] == 4  # about half: submaximal
    for t in (one, three, eight):
        assert "band-external-rotation" in slugs(t)  # shoulder care stays whenever overhead pulling is in


def test_unknown_baseline_is_not_zero_but_still_starts_safely(settings):
    settings.P12_ACTIVE_STAGES = ALL
    t = engine.build(inp(baseline=None))
    assert t["meta"]["stage"] == 1 and any("weren't sure" in r for r in t["meta"]["reasons"])


def test_goal_changes_volume_ceiling_and_maintenance(settings):
    settings.P12_ACTIVE_STAGES = ALL
    big, small, met = (engine.build(inp(baseline=8, goal=g)) for g in (12, 9, 8))
    assert engine.item_limits("pull-up", "reps", big["meta"])["hi"] > engine.item_limits("pull-up", "reps", small["meta"])["hi"]
    assert met["meta"]["mode"] == "maintain" and main_item(met)["sets"] < main_item(big)["sets"]
    low = engine.build(inp(baseline=3, goal=4))
    high = engine.build(inp(baseline=3, goal=12))
    assert main_item(low)["sets"] < main_item(high)["sets"]  # a small goal needs less volume
    assert main_item(low)["target"] == main_item(high)["target"]  # never harder because a goal is ambitious


def test_ambitious_goal_or_near_date_never_adds_load():
    a = engine.build(inp(goal=20, aspiration_date="2027-01-01"))
    b = engine.build(inp(goal=3))
    assert engine.items_of(a) == engine.items_of(b)  # foundations are the same: safety first


def test_two_or_three_days_change_distribution():
    two, three = engine.build(inp(days=["tue", "fri"])), engine.build(inp())
    assert len(two["strength"]) == 2 and len(three["strength"]) == 3
    assert main_item(two)["sets"] > main_item(three)["sets"]  # fewer days: a little more per session, within limits


def test_time_budget_reduces_rather_than_crams():
    for minutes in (10, 15, 20):
        t = engine.build(inp(minutes=minutes, baseline=0))
        for day in t["strength"]:
            assert day["minutes"] <= minutes, (minutes, day)
    short, long_ = engine.build(inp(minutes=10)), engine.build(inp(minutes=20))
    assert len(engine.items_of(short)) < len(engine.items_of(long_))
    assert all(any(i.get("main") for i in d["items"]) for d in short["strength"] if any(
        x.get("main") for x in engine.build(inp(minutes=20))["strength"][short["strength"].index(d)]["items"]))


def test_ten_minutes_keeps_required_shoulder_care_with_overhead_work(settings):
    settings.P12_ACTIVE_STAGES = ALL
    t = engine.build(inp(baseline=4, minutes=10))
    for day in t["strength"]:
        if any(i["exercise"] == "pull-up" for i in day["items"]):
            assert any(i["exercise"] == "band-external-rotation" for i in day["items"])


def test_equipment_and_overhead_restriction_gate_stages(settings):
    settings.P12_ACTIVE_STAGES = ALL
    no_bar = engine.build(inp(baseline=5, equipment=["low_bar", "band"]))
    assert no_bar["meta"]["stage"] == 1 and any("pull-up bar" in r for r in no_bar["meta"]["reasons"])
    gentle = engine.build(inp(baseline=5, overhead_restricted=True))
    assert gentle["meta"]["stage"] == 1
    assert not [i for i in engine.items_of(gentle) if engine.EXERCISES[i["exercise"]].get("overhead")]
    nothing = engine.build(inp(equipment=[]))
    assert not slugs(nothing) & {"low-bar-row", "ring-row", "scapular-pull"}  # no improvised pulling
    assert {o["exercise"] for o in nothing["meta"]["omitted"]} >= {"low-bar-row"}
    rings = engine.build(inp(equipment=["rings"]))
    assert "ring-row" in slugs(rings)


def test_unreviewed_stages_stay_inactive_by_default():
    assert S.active_stages() == {1}
    t = engine.build(inp(baseline=8))
    assert t["meta"]["stage"] == 1 and any("awaiting a qualified program review" in r for r in t["meta"]["reasons"])


def test_active_stages_cannot_skip_an_unreviewed_one(settings):
    settings.P12_ACTIVE_STAGES = "1,2,4"
    assert S.active_stages() == {1, 2}


def test_experience_moves_the_start_within_the_stage():
    assert main_item(engine.build(inp(experience="regular")))["target"] > main_item(engine.build(inp()))["target"]


def test_rationale_explains_stage_time_and_omissions():
    lines = engine.rationale(engine.build(inp(minutes=10, equipment=[])))
    text = " ".join(lines)
    assert "Stage 1" in text and "minutes per strength session" in text and "Left out" in text and "To move on" in text


# ---- one-variable decisions -------------------------------------------------------------------------------------------

META = {"stage": 1, "mode": "build", "inputs": inp()}


@pytest.mark.parametrize("kinds,expected", [
    (["comfortable", "comfortable"], ("progress", {"target": 7})),
    (["comfortable"], ("hold", None)),  # once is not enough
    (["comfortable", "hard"], ("hold", None)),
    (["comfortable", "incomplete"], ("hold", None)),
    (["under", "under"], ("reduce", {"target": 5})),
    (["under", "comfortable"], ("hold", None)),
    (["pain", "comfortable", "comfortable"], ("hold", None)),
])
def test_item_decisions(kinds, expected):
    kind, change, _ = engine.decide_item("low-bar-row", "reps", 2, 6, kinds, META)
    assert (kind, change) == expected


def test_one_variable_at_a_time_then_variant_then_ceiling():
    assert engine.decide_item("low-bar-row", "reps", 2, 12, ["comfortable"] * 2, META)[:2] == ("progress", {"sets": 3})
    assert engine.decide_item("low-bar-row", "reps", 3, 12, ["comfortable"] * 2, META)[0] == "ceiling"
    assert engine.decide_item("incline-push-up", "reps", 3, 12, ["comfortable"] * 2, META)[0] == "ceiling"  # push-up is stage 3
    m3 = {**META, "stage": 3}
    assert engine.decide_item("incline-push-up", "reps", 3, 12, ["comfortable"] * 2, m3)[:2] == (
        "variant_up", {"exercise": "push-up", "sets": 2, "target": 3})
    assert engine.decide_item("plank", "seconds", 2, 20, ["comfortable"] * 2, META)[1] == {"target": 25}


def test_floor_goes_to_easier_variant_or_flags_the_stage():
    assert engine.decide_item("incline-push-up", "reps", 2, 5, ["under"] * 2, META)[:2] == (
        "variant_down", {"exercise": "wall-push-up", "sets": 2, "target": 8})
    assert engine.decide_item("low-bar-row", "reps", 2, 5, ["under"] * 2, META)[0] == "floor"


def test_strict_pull_ups_need_three_comfortable_sessions_and_maintenance_never_steps_up():
    m = {**META, "stage": 4}
    assert engine.decide_item("pull-up", "reps", 3, 2, ["comfortable"] * 2, m)[0] == "hold"
    assert engine.decide_item("pull-up", "reps", 3, 2, ["comfortable"] * 3, m)[0] == "progress"
    assert engine.decide_item("pull-up", "reps", 3, 2, ["comfortable"] * 3, {**m, "mode": "maintain"})[0] == "hold"


# ---- comparable evidence against the database ---------------------------------------------------------------------------

def finish(s, when, difficulty="easy", short_by=0, discomfort="none"):
    ScheduledSession.objects.filter(user=s.user, date=when).exclude(pk=s.pk).update(date=dt.date(2099, 6, 1) + dt.timedelta(days=s.pk % 900))
    now = timezone.now()
    s.date = when
    for a in s.attempts.all():
        for st in a.sets.all():
            st.actual = max(0, st.target - short_by)
            st.status = "partial" if short_by else "completed"
            st.logged_at = now
            st.save()
    s.started_at = s.finished_at = now
    s.status = "partial" if short_by else "completed"
    s.difficulty, s.discomfort = difficulty, discomfort
    s.save()
    return s


def row_sessions(user, n):
    return [s for s in ScheduledSession.objects.filter(user=user, kind="strength", started_at__isnull=True).order_by("date")
            if s.attempts.filter(exercise__slug="low-bar-row").exists()][:n]


def row_suggestion(user):
    return next((x for x in adjust.suggestions(user) if x.get("slug") == "low-bar-row"), None)


@pytest.mark.django_db
def test_evidence_at_an_old_prescription_never_justifies_a_second_step(planned_user):
    today = planned_user.profile.today()
    for s, d in zip(row_sessions(planned_user, 2), (5, 3)):
        finish(s, today - dt.timedelta(days=d))
    sug = row_suggestion(planned_user)
    assert sug["change"] == {"target": 7}
    adjust.decide(planned_user, sug["key"], accept=True)
    assert row_suggestion(planned_user) is None  # the two easy sessions were at 6, not 7
    s = row_sessions(planned_user, 1)[0]
    finish(s, today - dt.timedelta(days=1))
    assert row_suggestion(planned_user) is None  # one session at 7 is not enough


@pytest.mark.django_db
def test_short_swapped_unrated_and_skipped_sessions_are_not_evidence(planned_user):
    today = planned_user.profile.today()
    a, b = row_sessions(planned_user, 2)
    planner.shorten(a)
    a.refresh_from_db()
    finish(a, today - dt.timedelta(days=5))
    finish(b, today - dt.timedelta(days=3), difficulty="")
    assert row_suggestion(planned_user) is None
    c = row_sessions(planned_user, 1)[0]
    att = c.attempts.get(exercise__slug="low-bar-row")
    from training.models import Exercise
    att.substituted_from, att.exercise = att.exercise, Exercise.objects.get(slug="ring-row")
    att.save()
    finish(c, today - dt.timedelta(days=1))
    assert row_suggestion(planned_user) is None
    d = row_sessions(planned_user, 1)[0]
    planner.skip(d, "busy")
    assert not [x for x in adjust.suggestions(planned_user) if x["kind"] in ("reduce", "stage_down")]


@pytest.mark.django_db
def test_genuine_misses_reduce_one_variable(planned_user):
    today = planned_user.profile.today()
    for s, d in zip(row_sessions(planned_user, 2), (5, 3)):
        finish(s, today - dt.timedelta(days=d), short_by=2)
    sug = row_suggestion(planned_user)
    assert sug["kind"] == "reduce" and sug["change"] == {"target": 5}


@pytest.mark.django_db
def test_sore_next_day_holds_a_step_up(planned_user, client_for):
    today = planned_user.profile.today()
    a, b = row_sessions(planned_user, 2)
    finish(a, today - dt.timedelta(days=5))
    finish(b, today - dt.timedelta(days=1))
    assert row_suggestion(planned_user)
    c = client_for(planned_user)
    c.post(f"/app/workout/session/{b.pk}/checkin/", {"feeling": "sore"})
    b.refresh_from_db()
    assert b.next_day_feeling == "sore" and row_suggestion(planned_user) is None
    other = make_user("x@example.com", onboarded_at=timezone.now())
    assert client_for(other).post(f"/app/workout/session/{a.pk}/checkin/", {"feeling": "fine"}).status_code == 404


@pytest.mark.django_db
def test_stage_checks_report_reason_codes(planned_user, settings):
    status = engine.stage_status(planned_user)
    codes = {c["code"]: c["status"] for c in status["checks"]}
    assert status["stage"] == 1 and status["decision"] == "not_yet"
    assert codes["sessions"] == "not_yet" and codes["key_lift"] == "not_yet" and codes["reviewed"] == "blocked"
    assert codes["equipment"] == "blocked"  # the default test member has no step for foot-assisted pull-ups
    settings.P12_ACTIVE_STAGES = ALL
    codes = {c["code"]: c["status"] for c in engine.stage_status(planned_user)["checks"]}
    assert codes["reviewed"] == "met"


# ---- simulated members ----------------------------------------------------------------------------------------------------

class Clock:
    def __init__(self, day):
        self.day = day

    def now(self):
        return dt.datetime.combine(self.day, dt.time(12), tzinfo=dt.UTC)


@pytest.fixture
def clock(monkeypatch):
    c = Clock(dt.date(2027, 1, 4))  # a Monday
    monkeypatch.setattr(timezone, "now", c.now)
    return c


def snapshot(user):
    return sorted(SessionExercise.objects.filter(session__user=user, session__finished_at__isnull=False)
                  .values_list("pk", "target", "sets_planned", "exercise_id"))


def changed_prescriptions(before, after):
    b, a = set(engine.prescriptions(before)), set(engine.prescriptions(after))
    return b - a, a - b


class Member:
    """A synthetic member: does every set it can, rates sessions easy, records a strict check on Sundays once it
    trains pull-ups. Its strict capacity grows by one per `rate` strength sessions after Stage 1."""

    def __init__(self, user, clock, rate=4, capacity=0):
        self.user, self.clock, self.rate, self.capacity, self.pull_sessions = user, clock, rate, capacity, 0
        self.stages, self.accepted = [], []

    @property
    def stage(self):
        v = planner.latest_version(self.user)
        return engine.meta_of(v.template, v.stage)

    def train(self, perform=None):
        day = self.clock.day
        planner.ensure_horizon(self.user)
        s = ScheduledSession.objects.filter(user=self.user, date=day, kind="strength", status="planned").first()
        if not s:
            return None
        now = timezone.now()
        s.started_at = now
        all_ok = True
        for a in s.attempts.select_related("exercise"):
            for st in a.sets.all():
                cap = self.capacity if a.exercise.slug == "pull-up" else st.target
                st.actual = min(st.target, cap) if perform is None else perform(a.exercise.slug, st.target)
                st.status = "completed" if st.actual >= st.target else "partial"
                all_ok &= st.status == "completed"
                st.logged_at = now
                st.save()
        s.finished_at, s.status, s.difficulty, s.discomfort = now, "completed" if all_ok else "partial", "easy", "none"
        s.save()
        if self.stage["stage"] >= 2:
            self.pull_sessions += 1
            if self.pull_sessions % self.rate == 0:
                self.capacity += 1
        return s

    def check(self):
        if self.stage["stage"] >= 2 and self.clock.day.weekday() == 6:
            PullupTest.objects.create(user=self.user, date=self.clock.day, count=self.capacity, note="check")

    def accept_all(self):
        for _ in range(10):
            sug = [x for x in adjust.suggestions(self.user) if x["kind"] != "frequency"]
            if not sug:
                return
            x = sug[0]
            before_v = planner.latest_version(self.user)
            history = snapshot(self.user)
            adjust.decide(self.user, x["key"], accept=True)
            after_v = planner.latest_version(self.user)
            assert snapshot(self.user) == history  # completed work is never rewritten
            if x["kind"] in ("progress", "reduce"):
                gone, new = changed_prescriptions(before_v.template, after_v.template)
                assert len(gone) == 1 and len(new) == 1 and len(x["change"]) == 1  # one variable of one prescription
            self.accepted.append(x["kind"])
            m = self.stage
            if not self.stages or self.stages[-1] != m["stage"]:
                self.stages.append(m["stage"])

    def run(self, days, until=None):
        for _ in range(days):
            self.train()
            self.check()
            self.accept_all()
            if until and until(self):
                return True
            self.clock.day += dt.timedelta(days=1)
        return False


def simulated_user(clock, **profile):
    u = make_user(f"sim{PlanVersion.objects.count()}@example.com",
                  **{"equipment": ["low_bar", "band", "high_bar", "step"], "strength_days": "mon,wed,fri", **profile})
    planner.start_plan(u, clock.day)
    return u


def no_back_to_back(user):
    days = sorted(ScheduledSession.objects.filter(user=user, kind="strength").exclude(status="skipped").values_list("date", flat=True))
    return all((b - a).days >= 2 for a, b in zip(days, days[1:], strict=False))


@pytest.mark.django_db
def test_simulated_member_walks_every_stage_to_maintenance(catalog, clock, settings):
    settings.P12_ACTIVE_STAGES = ALL
    u = simulated_user(clock, goal_pullups=12)
    m = Member(u, clock)
    m.stages = [1]
    reached = m.run(700, until=lambda mem: mem.stage["mode"] == "maintain")
    assert reached, (m.stages, m.capacity, clock.day)
    assert m.stages == [1, 2, 3, 4, 5]
    assert "stage_up" in m.accepted and "maintain" in m.accepted and "progress" in m.accepted
    assert no_back_to_back(u)
    # maintenance: the strict lift is held, never stepped up again
    m.run(42)
    v = planner.latest_version(u)
    assert engine.meta_of(v.template)["mode"] == "maintain"
    assert all(i["sets"] == S.limits("pull-up")["min_sets"] for i in engine.items_of(v.template) if i["exercise"] == "pull-up")


@pytest.mark.django_db
def test_reaching_the_goal_early_offers_maintenance_at_any_stage(catalog, clock, settings):
    settings.P12_ACTIVE_STAGES = ALL
    u = simulated_user(clock, goal_pullups=8)
    m = Member(u, clock)
    assert m.run(500, until=lambda mem: mem.stage["mode"] == "maintain")
    assert m.capacity >= 8 and "maintain" in m.accepted


@pytest.mark.django_db
def test_same_history_same_decisions(catalog, clock, settings):
    settings.P12_ACTIVE_STAGES = ALL
    start = clock.day
    runs = []
    for i in range(2):
        clock.day = start
        u = simulated_user(clock, goal_pullups=6)
        m = Member(u, clock)
        m.run(120)
        runs.append((m.accepted, [engine.prescriptions(v.template) for v in PlanVersion.objects.filter(user=u).order_by("number")]))
    assert runs[0] == runs[1]


@pytest.mark.django_db
def test_starting_higher_enters_later_and_still_needs_evidence(catalog, clock, settings):
    settings.P12_ACTIVE_STAGES = ALL
    u = simulated_user(clock, current_pullups=3, goal_pullups=10)
    v = planner.latest_version(u)
    assert engine.meta_of(v.template)["stage"] == 4
    assert adjust.suggestions(u) == []  # nothing to change before any evidence
    m = Member(u, clock, capacity=3)
    m.run(21)
    assert m.stage["stage"] == 4  # three weeks is not enough evidence for a stage change


@pytest.mark.django_db
def test_struggling_member_reduces_then_goes_back_a_stage(catalog, clock, settings):
    settings.P12_ACTIVE_STAGES = ALL
    u = simulated_user(clock, current_pullups=1, goal_pullups=5)
    m = Member(u, clock, capacity=0, rate=10 ** 6)  # can't do a strict rep yet, despite the estimate

    def weak(slug, target):
        return 0 if slug == "pull-up" else target
    for _ in range(40):
        m.train(perform=weak)
        sug = adjust.suggestions(u)
        downs = [x for x in sug if x["kind"] == "stage_down"]
        if downs:
            adjust.decide(u, downs[0]["key"], accept=True)
            break
        for x in sug:
            if x["kind"] == "reduce":
                adjust.decide(u, x["key"], accept=True)
                break
        clock.day += dt.timedelta(days=1)
    assert m.stage["stage"] == 2  # back to assisted pull-ups, never forced: the member accepted it


@pytest.mark.django_db
def test_pain_blocks_every_step_up_and_stage_change(catalog, clock, settings):
    settings.P12_ACTIVE_STAGES = ALL
    u = simulated_user(clock)
    m = Member(u, clock)
    m.run(10)
    s = m.train() or (clock.__setattr__("day", clock.day + dt.timedelta(days=1)) or m.train())
    s = s or ScheduledSession.objects.filter(user=u, finished_at__isnull=False).latest("date")
    s.discomfort = "stopped"
    s.save()
    assert not [x for x in adjust.suggestions(u) if x["kind"] in ("progress", "stage_up", "variant")]
    planner.pause(u, "pain")
    assert adjust.suggestions(u) == [] and engine.stage_status(u)["decision"] == "paused"


@pytest.mark.django_db
def test_missed_days_are_not_weakness_and_can_prompt_fewer_days(catalog, clock):
    u = simulated_user(clock)
    clock.day += dt.timedelta(days=22)
    planner.ensure_horizon(u)
    kinds = {x["kind"] for x in adjust.suggestions(u)}
    assert "reduce" not in kinds and "stage_down" not in kinds
    freq = [x for x in adjust.suggestions(u) if x["kind"] == "frequency"]
    assert not freq  # 22 days away is an absence: a gentle restart comes first
    assert "restart" in kinds


@pytest.mark.django_db
def test_frequency_review_keeps_recovery_spacing(catalog, clock):
    u = simulated_user(clock)
    m = Member(u, clock)
    for i in range(28):
        if i % 7 == 0:  # trains once a week, misses the rest
            m.train()
        clock.day += dt.timedelta(days=1)
        planner.ensure_horizon(u)
    freq = [x for x in adjust.suggestions(u) if x["kind"] == "frequency"]
    assert freq and freq[0]["change"]["strength_days"] == ["mon", "fri"]
    adjust.decide(u, freq[0]["key"], accept=True)
    u.profile.refresh_from_db()
    assert u.profile.strength_day_list == ["mon", "fri"] and no_back_to_back(u)
    assert len(planner.latest_version(u).template["strength"]) == 2


@pytest.mark.django_db
def test_stage_change_is_atomic_future_only_and_never_twice(catalog, clock, settings):
    settings.P12_ACTIVE_STAGES = ALL
    u = simulated_user(clock, goal_pullups=8)
    m = Member(u, clock)
    stage_key = None
    for _ in range(200):
        m.train()
        m.check()
        sug = adjust.suggestions(u)
        up = [x for x in sug if x["kind"] == "stage_up"]
        if up:
            stage_key = up[0]["key"]
            break
        for x in sug:
            if x["kind"] != "frequency":
                adjust.decide(u, x["key"], accept=True)
                break
        clock.day += dt.timedelta(days=1)
    assert stage_key
    history = snapshot(u)
    adjust.decide(u, stage_key, accept=True)
    assert snapshot(u) == history and m.stage["stage"] == 2
    with pytest.raises(adjust.Stale):
        adjust.decide(u, stage_key, accept=True)
    today = u.profile.today()
    assert all(s.plan_version == planner.latest_version(u) for s in planner.future_unstarted(u, today))
