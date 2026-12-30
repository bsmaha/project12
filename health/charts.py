"""Recovery chart geometry for app/health/insights.html. Moved unchanged from design/ai_samples.py (Claudia D, PR #9)
so app code does not import from the design folder. Plain Python, no Django."""
import datetime as dt


def _hm(h):
    if h is None:
        return "–"
    m = round(h * 60)
    return f"{m // 60} h {m % 60:02d}"


def _training_text(t):
    """t: None (rest day), "test", or {"status": "missed"|"skipped"|"paused"|"logged", "prescribed", "at_target", "short"}."""
    if t is None:
        return "Rest day"
    if t == "test":
        return "Check-in test"
    if t["status"] in ("missed", "skipped"):
        return "Missed, not logged" if t["status"] == "missed" else "Skipped"
    if t["status"] == "paused":
        return "Plan paused"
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
        elif t["status"] == "paused":
            continue  # nothing was due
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




def series_chart(start, values, title, unit, kind="line", fmt=str):
    """One more small chart on the same 14-day axis as recovery_charts: a line (HRV, weight) or bars (steps).
    values: one number or None per day; None is drawn as "–", never 0. Returns a chart dict in the same shape."""
    n = len(values)
    step = 294 / max(n - 1, 1) if n > 1 else 0
    X = [45 + i * step for i in range(n)]
    present = [v for v in values if v is not None]
    marks = [{"x": round(X[i], 1), "y": 80, "text": "–"} for i, v in enumerate(values) if v is None]
    aria = f"{title} per day. {sum(v is None for v in values)} days not recorded."
    if kind == "bars":
        top = max(present or [1]) * 1.1

        def by(v):
            return 88 - v / top * 80
        return {"title": title, "unit": unit, "height": 96, "aria": aria, "line": [], "dots": [], "marks": marks,
                "grid": [{"y": 88, "ty": 92, "v": 0}, {"y": round(by(max(present or [0])), 1),
                                                      "ty": round(by(max(present or [0])) + 4, 1), "v": fmt(max(present or [0]))}],
                "bars": [{"x": round(X[i] - 6, 1), "y": round(by(v), 1), "h": round(88 - by(v), 1), "partial": False}
                         for i, v in enumerate(values) if v is not None]}
    lo, hi = min(present or [0]), max(present or [1])
    pad = max((hi - lo) * 0.15, abs(hi) * 0.02, 1)
    lo, hi = lo - pad, hi + pad

    def ly(v):
        return 84 - (v - lo) / (hi - lo) * 74
    runs, cur = [], []
    for i, v in enumerate(values):
        if v is None:
            if cur:
                runs.append(" ".join(cur))
            cur = []
        else:
            cur.append(f"{X[i]:.1f},{ly(v):.1f}")
    if cur:
        runs.append(" ".join(cur))
    ticks = sorted({min(present), max(present)}) if present else []
    return {"title": title, "unit": unit, "height": 96, "aria": aria, "bars": [], "line": runs, "marks": marks,
            "grid": [{"y": round(ly(v), 1), "ty": round(ly(v) + 4, 1), "v": fmt(v)} for v in ticks],
            "dots": [{"x": round(X[i], 1), "y": round(ly(v), 1)} for i, v in enumerate(values) if v is not None]}


def training_by_day(user, start, days):
    """Per local date: None (no session), "test", or {status, prescribed, at_target, short} for the chart."""
    from training import planner
    from training.models import PullupTest, ScheduledSession
    end = start + dt.timedelta(days=days)
    tests = set(PullupTest.objects.filter(user=user, date__gte=start, date__lt=end).values_list("date", flat=True))
    out = {}
    today = user.profile.today()
    for s in (ScheduledSession.objects.filter(user=user, date__gte=start, date__lt=end, kind="strength")
              .prefetch_related("attempts__sets")):
        if planner.in_pause(s, user.profile):
            out[s.date] = {"status": "paused"}
        elif s.status == "skipped":
            out[s.date] = {"status": "skipped"}
        elif s.started_at is None:
            out[s.date] = {"status": "missed"} if s.date < today else None
        else:
            sets = [x for a in s.attempts.all() for x in a.sets.all() if not x.is_extra]
            out[s.date] = {"status": "logged", "prescribed": len(sets),
                           "at_target": sum(1 for x in sets if x.actual is not None and x.actual >= x.target),
                           "short": sum(1 for x in sets if x.actual is not None and 0 < x.actual < x.target)}
    return [("test" if (start + dt.timedelta(days=i)) in tests and out.get(start + dt.timedelta(days=i)) is None
             else out.get(start + dt.timedelta(days=i))) for i in range(days)]
