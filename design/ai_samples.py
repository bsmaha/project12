"""Synthetic contexts for the optional AI screens (issues #5, #6) and a reference geometry helper for the
recovery charts. Used by the design render check and screenshots; safe to reuse in view tests.

Everything here is invented demo data (user "Sam", Mar/Apr 2027). No real people, keys or health records.
`recovery_charts()` is plain Python with no Django imports, so the health view can call it directly.
"""
import datetime as dt

TZ = dt.timezone.utc
NOW = dt.datetime(2027, 4, 11, 14, 2, tzinfo=TZ)
D0 = dt.date(2027, 3, 29)  # a Monday


# ---- recovery charts -------------------------------------------------------------------------------------------

def _hm(h):
    if h is None:
        return "–"
    m = round(h * 60)
    return f"{m // 60} h {m % 60:02d}"


def _training_text(t):
    """t: None (rest day), "test", or {"status": "missed"|"skipped"|"logged", "prescribed", "at_target", "short"}."""
    if t is None:
        return "Rest day"
    if t == "test":
        return "Check-in test"
    if t["status"] in ("missed", "skipped"):
        return "Missed, not logged" if t["status"] == "missed" else "Skipped"
    n, a, b = t["prescribed"], t["at_target"], t["short"]
    if a == 0 and b == 0:
        return f"0 of {n} sets"
    text = f"{a}/{n} at target"
    return text + (f", {b} short" if b else "")


def recovery_charts(start, sleep_hours, resting_hr, training):
    """Geometry for three small charts on one shared day axis (viewBox 340 wide).

    sleep_hours, resting_hr: lists (one per day) of numbers or None (None = nothing recorded, drawn as "–", never 0).
    training: per day None (rest), "test", or % of target reps (int). Partial (< 100) is hatched, not a 2nd colour.
    Returns dict(charts, days, xlabels) for templates/project12/app/health/insights.html.
    """
    n = len(sleep_hours)
    step = 294 / max(n - 1, 1) if n > 1 else 0
    X = [45 + i * step for i in range(n)]
    W = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

    def missing(vals, y):
        return [{"x": round(X[i], 1), "y": y, "text": "–"} for i, v in enumerate(vals) if v is None]

    top = max(9, -(-max([h for h in sleep_hours if h is not None] or [9]) // 1))  # autoscale, never overflow

    def sy(h):  # sleep 0..top hours
        return 88 - h / top * 80

    sleep = {"title": "Sleep", "unit": "hours", "height": 96,
             "aria": f"Sleep per night. {sum(v is None for v in sleep_hours)} nights not recorded. Values in the table.",
             "grid": [{"y": round(sy(v), 1), "ty": round(sy(v) + 4, 1), "v": v} for v in (0, 4, 8) if v <= top],
             "bars": [{"x": round(X[i] - 6, 1), "y": round(sy(h), 1), "h": round(88 - sy(h), 1), "partial": False}
                      for i, h in enumerate(sleep_hours) if h is not None],
             "line": [], "dots": [], "marks": missing(sleep_hours, 84)}

    lo = min([b for b in resting_hr if b is not None] or [50])
    hi = max([b for b in resting_hr if b is not None] or [70])
    lo, hi = min(50, (lo // 10) * 10), max(70, -(-hi // 10) * 10)
    def hy(b):
        return 84 - (b - lo) / (hi - lo) * 74

    runs, cur = [], []
    for i, b in enumerate(resting_hr):
        if b is None:
            if cur:
                runs.append(" ".join(cur))
            cur = []
        else:
            cur.append(f"{X[i]:.1f},{hy(b):.1f}")
    if cur:
        runs.append(" ".join(cur))
    hr = {"title": "Resting heart rate", "unit": "bpm", "height": 96,
          "aria": f"Resting heart rate per day. {sum(v is None for v in resting_hr)} days not recorded.",
          "grid": [{"y": round(hy(v), 1), "ty": round(hy(v) + 4, 1), "v": v} for v in (lo, (lo + hi) // 2, hi)],
          "bars": [], "line": runs,
          "dots": [{"x": round(X[i], 1), "y": round(hy(b), 1)} for i, b in enumerate(resting_hr) if b is not None],
          "marks": missing(resting_hr, 80)}

    # Training: share of prescribed sets, unit-free, so reps and timed holds are never added together.
    # Each set is judged against its own target (reps or seconds). Solid = sets at target, hatched = logged
    # below target, stacked; by construction the bar never exceeds 100%. Rest days: no mark. Missed or
    # skipped: "×". Logged with 0 sets: a "0" on the baseline. Check-in test: "Test".
    def ty(p):
        return 76 - p * 66

    bars, marks = [], []
    for i, t in enumerate(training):
        if t is None:
            continue
        if t == "test":
            marks.append({"x": round(X[i], 1), "y": 72, "text": "Test"})
        elif t["status"] in ("missed", "skipped"):
            marks.append({"x": round(X[i], 1), "y": 72, "text": "×"})
        else:
            pres = max(t["prescribed"], 1)
            full, short = t["at_target"] / pres, t["short"] / pres
            if full == 0 and short == 0:
                marks.append({"x": round(X[i], 1), "y": 72, "text": "0"})
            if full:
                bars.append({"x": round(X[i] - 6, 1), "y": round(ty(full), 1), "h": round(76 - ty(full), 1), "partial": False})
            if short:
                bars.append({"x": round(X[i] - 6, 1), "y": round(ty(full + short), 1), "h": round(ty(full) - ty(full + short) - 1.5, 1), "partial": True})
    tr = {"title": "Training", "unit": "% of planned sets at target", "height": 84,
          "aria": "Training: share of prescribed sets done at target, with sets logged below target shown hatched. "
                  "Rest days are blank, missed days marked with a cross.",
          "grid": [{"y": round(ty(v), 1), "ty": round(ty(v) + 4, 1), "v": int(v * 100)} for v in (0, 1)],
          "bars": bars, "line": [], "dots": [], "marks": marks}

    days = []
    for i in range(n):
        d = start + dt.timedelta(days=i)
        days.append({"x": round(X[i] - 11, 1), "label": f"{W[d.weekday()]} {d.day} {d:%b}", "short_label": f"{W[d.weekday()]} {d.day}",
                     "sleep_text": _hm(sleep_hours[i]),
                     "hr_text": "–" if resting_hr[i] is None else str(resting_hr[i]),
                     "training_text": _training_text(training[i])})
    picks = sorted({0, n // 4, n // 2, (3 * n) // 4, n - 1})
    xlabels = [{"x": 336 if i == n - 1 else round(X[i], 1), "anchor": "end" if i == n - 1 else "middle",
                "text": f"{(start + dt.timedelta(days=i)).day} {(start + dt.timedelta(days=i)):%b}"} for i in picks]
    return {"charts": [sleep, hr, tr], "days": days, "xlabels": xlabels}


SLEEP = [7.2, 6.5, None, 7.8, 6.1, 7.0, 7.4, 6.8, None, None, 7.1, 6.4, 7.6, 7.0]
RHR = [58, 60, None, 57, 61, 59, 58, 60, None, None, 59, 62, 58, 57]
def _s(n, a, b=0, status="logged"):
    return {"status": status, "prescribed": n, "at_target": a, "short": b}


TRAIN = [_s(8, 8), None, _s(8, 8), None, _s(8, 7, 1), "test", None,
         _s(8, 8), None, _s(8, 4, 2), _s(8, 0, 0, "missed"), _s(8, 8), None, None]


# ---- shared bits -----------------------------------------------------------------------------------------------

USED = {"date_from": D0, "date_to": D0 + dt.timedelta(days=13), "sessions": 6, "tests": 1,
        "plan_label": "Stage 2 · v7", "notes_shared": False, "health_shared": False, "context_version": 1}
EXAMPLES = ["How am I progressing toward my pull-up goal?", "What did I manage this week?",
            "How do sleep and workout performance compare?", "Can I make next week's plan easier?"]
MCP_EXAMPLES = ["How did my last two weeks go?",
                "Compare my sleep and workout performance without assuming causation.",
                "What does my current stage require?", "Suggest a lighter upcoming session for my review."]
DOW = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _week(kinds, changed=()):
    return [{"dow": DOW[i], "kind": k, "changed": i in changed, "rest": k == "Rest"} for i, k in enumerate(kinds)]


def proposal(status="open", source="byok"):
    ext = source == "mcp"
    return {"pk": 41, "title": "Move Wednesday's session to Thursday", "source": source,
            "source_label": "ChatGPT" if ext else "Coach", "created_at": NOW, "plan_version": 7,
            "current_version": 8, "affects_label": "affects 1 session", "status": status,
            "rationale": "Wednesday ended early in 2 of the last 3 weeks. Thursday still leaves a rest day before "
                         "Saturday's test.",
            "week_label": "Week of 12 Apr",
            "rows": [{"label": "Now", "days": _week(["Train", "Rest", "Train", "Rest", "Train", "Test", "Rest"])},
                     {"label": "After", "days": _week(["Train", "Rest", "Rest", "Train", "Train", "Test", "Rest"], (2, 3))}],
            "checks": ["Same number of sessions, same exercises and reps",
                       "A rest day still sits between Thursday and Saturday's test",
                       "Only future sessions change; your history stays as logged",
                       "Plan version 7 is still current"],
            "refused": [{"what": "Add a 4th set of negatives",
                         "why": "AI suggestions can't make training harder. Sets go up through your stage rules."},
                        ({"what": "Log Thursday as done", "why": "Only you can log a workout."} if ext else
                         {"what": "Skip Saturday's test", "why": "Tests are set by your stage. Use Can't train if you need to."})]}


ANSWER = {"pk": 7, "kind": "weekly", "title": "A steady week, with one short Wednesday", "question": "",
          "created_at": NOW, "provider_label": "OpenAI", "saved": False, "safety_note": None,
          "evidence": [{"when": "Mon 5 Apr", "text": "Full · all sets done", "url": "/app/history/", "link_label": "Session"},
                       {"when": "Wed 7 Apr", "text": "Partial · band rows 4 of 6 sets", "url": "/app/history/", "link_label": "Session"},
                       {"when": "Fri 9 Apr", "text": "Full · negatives 3 × 3, about 4 s down", "url": "/app/history/", "link_label": "Session"},
                       {"when": "Sat 3 Apr", "text": "Pull-up test: 3 strict", "url": "/app/progress/", "link_label": "Progress"}],
          "went_well": ["Three sessions in a week, the second week in a row.",
                        "Slow negatives went from about 3 to about 4 seconds down. Control on the way down is what "
                        "builds toward the first pull-up."],
          "cant_tell": ["Why Wednesday ended early. Your notes aren't shared, so I won't guess.",
                        "Anything about sleep or recovery. That data isn't shared with the coach."],
          "suggestions": ["Keep slow negatives at 3 × 3 next week and aim for 5 seconds down. Your stage rules add "
                          "reps when you hit that.",
                          "Wednesdays ran short in 2 of the last 3 weeks. Moving that session to Thursday keeps a "
                          "rest day before Saturday's test."]}


def contexts():
    """{template_name[#variant]: context} for every AI template and state."""
    rc = recovery_charts(D0, SLEEP, RHR, TRAIN)
    home = dict(state=None, review_ready=True, week={"date_from": D0 + dt.timedelta(days=7), "date_to": D0 + dt.timedelta(days=13),
                                  "done": 3, "planned": 3, "partial": 1},
                examples=EXAMPLES, used=USED,
                saved=[{"pk": 3, "title": "Week of 29 Mar", "kind_label": "Weekly review", "saved_at": NOW - dt.timedelta(days=7), "provider_label": "OpenAI"},
                       {"pk": 2, "title": "Can I train on Saturdays instead?", "kind_label": "Question", "saved_at": NOW - dt.timedelta(days=17), "provider_label": "OpenAI"}])
    c = {
        "project12/app/coach/home.html": home,
        "project12/app/coach/answer.html": dict(answer=ANSWER, used=USED,
                                                proposal={"pk": 41, "title": "x", "summary": "Move Wed 14 Apr to Thu 15 Apr"}),
        "project12/app/coach/answer.html#saved-question": dict(answer=dict(ANSWER, kind="question", saved=True,
                                                               title="Focus on slower negatives", question="What should I focus on next week?",
                                                               safety_note="You mentioned your shoulder."), used=USED, proposal=None),
        "project12/app/coach/answer.html#new-member-question": dict(answer=dict(ANSWER, kind="question", limited_data=True, evidence=[], went_well=[], cant_tell=["How your training is going: nothing is logged yet."],
                                                                    title="What your first week asks of you", question="How do I read today's plan?",
                                                                    suggestions=["Today has 4 exercises, about 15 minutes. Each one shows its sets and target, and a demo video."]),
                                                       used=dict(USED, sessions=0, tests=0), proposal=None),
        "project12/app/coach/proposal.html": dict(proposal=proposal()),
        "project12/app/coach/proposal.html#mcp": dict(proposal=proposal(source="mcp")),
        "project12/app/coach/proposal.html#stale": dict(proposal=proposal("stale")),
        "project12/app/coach/proposal.html#approved": dict(proposal=proposal("approved")),
        "project12/app/coach/proposal.html#rejected": dict(proposal=proposal("rejected")),
        "project12/app/settings/ai/home.html": dict(coach={"connected": True, "provider_label": "OpenAI", "key_hint": "…3fA9", "last_success_at": NOW},
                                                    apps=[{"pk": 1, "name": "ChatGPT", "last_used_at": NOW - dt.timedelta(days=2), "scopes_label": "training summary, drafts"}],
                                                    sharing={"training": True, "notes": False, "health": False}),
        "project12/app/settings/ai/home.html#off": dict(coach={"connected": False}, apps=[], sharing={"training": False, "notes": False, "health": False}),
        "project12/app/settings/ai/key.html#empty": dict(state="empty"),
        "project12/app/settings/ai/key.html#rejected": dict(state="rejected"),
        "project12/app/settings/ai/key.html#testing": dict(state="testing"),
        "project12/app/settings/ai/key.html#connected": dict(state="connected", key={"hint": "…3fA9", "added_at": NOW - dt.timedelta(days=20),
                                                                                     "last_success_at": NOW, "used_today": 3, "daily_limit": None}),
        "project12/app/settings/ai/consent.html": dict(sharing={"training": True, "notes": False, "health": False}, health_available=True,
                                                       first_time=True, next="/app/coach/", provider_privacy_url="https://example.invalid/openai-data-controls"),
        "project12/app/settings/ai/consent.html#no-phone": dict(sharing={"training": True, "notes": False, "health": False}, health_available=False,
                                                                first_time=False, next="", provider_privacy_url="#"),
        "project12/app/settings/ai/external.html": dict(apps=[{"pk": 1, "name": "ChatGPT", "connected_at": NOW - dt.timedelta(days=13),
                                                              "last_used_at": NOW - dt.timedelta(days=2), "can_draft": True, "can_health": False}],
                                                        drafts=[{"pk": 41, "title": "Move Wed 14 Apr to Thu 15 Apr", "source_label": "ChatGPT", "created_at": NOW - dt.timedelta(days=2)}],
                                                        connector_url="https://project12.hashcp.com/mcp", examples=MCP_EXAMPLES),
        "project12/app/settings/ai/external.html#none": dict(apps=[], drafts=[], connector_url="https://project12.hashcp.com/mcp", examples=MCP_EXAMPLES),
        "project12/app/health/insights.html": dict(connected=True, range_label="Mon 29 Mar – Sun 11 Apr",
                                                   sources={"sleep": "Zepp", "resting_hr": "Zepp"}, last_sync_at=NOW - dt.timedelta(hours=7),
                                                   coach_url="/app/coach/?q=compare", **rc),
        "project12/app/health/insights.html#none": dict(connected=False),
        "project12/account/authorize.html": dict(client={"name": "ChatGPT", "redirect_host": "chatgpt.com"},
                                                 scopes=[{"name": "training.read", "title": "Read your training summary", "note": "Goal, stage, plan and the last 14 days of sessions", "required": True},
                                                         {"name": "plan.draft", "title": "Draft plan changes", "note": "You review each one in Project12 before anything changes", "checked": True},
                                                         {"name": "health.read", "title": "Sleep and resting heart rate", "note": "Daily summaries from Health Connect. Optional."}],
                                                 hidden=[("client_id", "demo"), ("state", "xyz")], error=None),
        "project12/account/authorize.html#error": dict(client={"name": "Unknown app"}, scopes=[], hidden=[], error="This app isn't recognised, or its return address doesn't match. Nothing was shared."),
    }
    states = {"off": {}, "consent": {}, "no_data": dict(sessions_needed=2, sessions_logged=1),
              "loading": dict(pending={"pk": 9, "kind": "weekly"}),
              "key_rejected": {}, "key_rejected_local": dict(nothing_sent=True), "provider_quota": dict(retry_url="/app/coach/review/"),
              "daily_limit": dict(daily_limit=10), "provider_down": dict(retry_url="/app/coach/review/"),
              "timeout": dict(retry_url="/app/coach/review/"), "cancelled": {}, "unavailable": {}}
    for s, extra in states.items():
        c[f"project12/app/coach/state.html#{s}"] = dict(state=s, **extra)
    c["project12/app/coach/home.html#off"] = dict(state="off")
    c["project12/app/coach/home.html#new-member"] = dict(home, review_ready=False, sessions_needed=2, sessions_logged=0,
                                                         week=dict(home["week"], done=0, partial=0), saved=[],
                                                         used=dict(USED, sessions=0, tests=0, plan_label="Stage 1 · v1"))
    c["project12/app/settings/ai/key.html#connected-limit"] = dict(c["project12/app/settings/ai/key.html#connected"])
    c["project12/app/settings/ai/key.html#connected-limit"]["key"] = dict(c["project12/app/settings/ai/key.html#connected"]["key"], daily_limit=10)
    return c
