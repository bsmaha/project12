"""The year ahead, as an estimate (docs/TRAINING-ENGINE.md, section 14). Read-only: it writes nothing and decides nothing.

It plays the member's current plan forward with the engine's own rules: the same day templates, step-ups, stage exits
and gates. The one thing it has to guess is how often a session goes well. It is worked out again from the current plan
and results on every visit, so the dates move with what the member really does.
"""
import calendar
import datetime as dt

from measurements import services as measurements
from measurements.models import Cadence
from photos.models import PhotoSchedule
from wellness import services as wellness

from . import catalog, engine, loads, planner, safety
from . import stages as S
from .models import PlanVersion, ScheduledSession

MONTHS = 12  # after the current one
PACE = 2  # every step takes this many times the good sessions the rules ask for: some days are hard, short or missed


def _key(it):
    return it["exercise"], int(it["sets"]), int(it["target"]), it.get("load", "")


def _name(slug):
    return engine.EXERCISES[slug]["name"]


def _dose(it):
    """"2 × 8". Weighted exercises show their whole range: which weight a member is on by then can't be known."""
    slug, unit = it["exercise"], engine.EXERCISES[it["exercise"]].get("unit", "reps")
    if slug in catalog.LOADED:
        lim = S.limits(slug, unit)
        return f"{it['sets']} × {lim['lo']}–{lim['hi']}" + ("s" if unit == "seconds" else "")
    return f"{it['sets']} × {it['target']}" + ("s" if unit == "seconds" else "")


def _when(day):
    """A date only as precise as the estimate is."""
    return f"{'early ' if day.day <= 10 else 'mid-' if day.day <= 20 else 'late '}{day:%B}"


class _Forecast:
    """The member's plan, one strength day at a time, as `planner.build_session` would lay it out."""

    def __init__(self, user, today):
        self.profile, self.today = user.profile, today
        versions = list(PlanVersion.objects.filter(user=user).order_by("-number"))
        version = versions[0]
        self.inputs = engine.inputs(self.profile)
        meta = engine.meta_of(version.template, version.stage)
        self.stage, self.mode = safety.member_stage(version), meta["mode"]
        self.first_stage = self.stage
        self.template = {**version.template, "meta": {**meta, "stage": self.stage, "inputs": self.inputs}}
        self.done = engine.stage_sessions(user, versions, self.stage).filter(place="").count()
        trained_today = ScheduledSession.objects.filter(user=user, kind="strength", date=today, started_at__isnull=False).exists()
        self.start = max(today + dt.timedelta(days=trained_today), versions[-1].effective_date)
        self.anchor = planner.plan_anchor(user)
        self.seq = ScheduledSession.objects.filter(user=user, kind="strength", date__lt=self.start).count()
        self.credit = {}
        for it in engine.items_of(self.template):
            slug, sets, target, load = _key(it)
            since = engine.prescription_since(versions, slug, sets, target, load)
            good = 0
            for a in engine.comparable(user, slug, sets, target, since, today, load):
                if engine.classify(a) != "comfortable":
                    break
                good += 1
            self.credit[_key(it)] = good * PACE
        self._own_weights()
        self.stage_dates = {self.stage: self.start}
        self.checks = []  # (day, pull-ups to expect, why)
        self.goal_day = None
        self.held, self.held_by = [], []  # what keeps the next stage closed, whatever the results

    def _own_weights(self):
        """A weighted exercise without a weight yet is played forward from the lightest one listed. Never shown."""
        for it in engine.items_of(self.template):
            if it["exercise"] in catalog.LOADED and not it.get("load"):
                options = loads.options(it["exercise"], self.inputs.get("gear"))
                if options:
                    old = _key(it)
                    it["load"] = options[0]
                    self.credit.setdefault(_key(it), self.credit.get(old, 0))

    def session(self, day):
        """(title, items) of the next strength session if it falls on this day."""
        spec = self.template["strength"][self.seq % len(self.template["strength"])]
        week = (day - self.anchor).days // 7 + 1
        items = []
        for it in spec["items"]:
            if week >= int(it.get("from_week", 1)) and all(i["exercise"] != it["exercise"] for i in items):
                items.append(it)
        budget = self.profile.session_minutes * 60
        while len(items) > 1 and engine.day_seconds(items) > budget:
            drop = safety.first_to_drop([(i["exercise"], i) for i in items], self.stage)
            if drop is None:
                break
            items.pop(drop)
        return spec["title"], [dict(i) for i in items]

    def train(self, day, items):
        """What this session leads to, from the next one on."""
        self.seq += 1
        self.done += 1
        for key in {_key(i) for i in items}:
            self.credit[key] = self.credit.get(key, 0) + 1
        if self.mode == "maintain":
            return
        able = self._pull_ups()
        exit_ready = self._exit_ready(able)
        if able >= self.inputs["goal"] or (exit_ready and self.stage == 2 and self.inputs["goal"] <= 1):
            self.checks.append((day, self.inputs["goal"], "goal"))
            self.goal_day, self.mode = day, "maintain"
            self._rebuild(self.stage)
            return
        self._step_up()
        if exit_ready and not self._gates():
            wanted = S.stage(self.stage)["exit"]
            if wanted.get("test") or wanted.get("test_or"):
                self.checks.append((day, wanted.get("test") or wanted["test_or"], "stage"))
            self.stage += 1
            self.done = 0
            self._rebuild(self.stage)
            self.stage_dates[self.stage] = day + dt.timedelta(days=1)

    def _pull_ups(self):
        """Strict pull-ups to expect in a check: the engine trains at about half of a count, so twice what is comfortable."""
        need = S.limits("pull-up")["evidence"] * PACE
        return max((2 * int(i["target"]) for i in engine.items_of(self.template)
                    if i["exercise"] == "pull-up" and self.credit.get(_key(i), 0) >= need), default=0)

    def _exit_ready(self, able):
        ex = S.stage(self.stage)["exit"]
        if ex is None or self.done < ex["sessions"]:
            return False
        if ex.get("test_or") and able >= ex["test_or"]:
            return True
        return any(i["exercise"] in ex["item"] and int(i["target"]) >= ex["target"] and int(i["sets"]) >= ex["sets"]
                   and self.credit.get(_key(i), 0) >= 2 * PACE for i in engine.items_of(self.template))

    def _gates(self):
        nxt = self.stage + 1
        closed = [(code, detail) for code, status, detail in engine.stage_gates(nxt, self.inputs) if status == "blocked"]
        self.held_by, self.held = [c for c, _ in closed], [d for _, d in closed]
        if nxt not in S.active_stages():
            self.held.append(f"Stage {nxt} isn't switched on yet.")
        return self.held

    def _step_up(self):
        for it in [dict(i) for i in engine.items_of(self.template)]:
            key = _key(it)
            slug, sets, target, load = key
            unit = engine.EXERCISES[slug].get("unit", "reps")
            need = engine.item_limits(slug, unit, self.template["meta"]).get("evidence", 2)
            if self.credit.get(key, 0) < need * PACE or key not in [_key(i) for i in engine.items_of(self.template)]:
                continue
            _, change, _ = engine.decide_item(slug, unit, sets, target, ["comfortable"] * need, self.template["meta"], load,
                                             engine.room_for_set(self.template, slug, sets, target, self.profile.session_minutes))
            if change:
                self.template = engine.apply_change(self.template, slug, sets, target, change)
        self._after_change()

    def _rebuild(self, n):
        self.template = engine.build(self.inputs, n=n, mode=self.mode, carry=self.template)
        self._after_change()

    def _after_change(self):
        """Evidence belongs to one unbroken run of a prescription."""
        self._own_weights()
        now = {_key(i) for i in engine.items_of(self.template)}
        self.credit = {k: v for k, v in self.credit.items() if k in now}


def _check_ins(user, first, last):
    """{label: days} for photos and measurements, for the ones that are on. The member's own repeats if they set any,
    otherwise the first rest day of each month. Second value: the ones without a repeat of their own."""
    on, out, unset = wellness.enabled(user), {}, []
    rest = planner.WEEKDAY_CODES.index(planner.rest_day(user.profile.strength_day_list) or "sun")  # an own program can train every day
    monthly, day = [], first.replace(day=1)
    while day <= last:
        monthly.append(day + dt.timedelta(days=(rest - day.weekday()) % 7))
        day = _next_month(day)
    if "measurements" in on:
        repeats = list(Cadence.objects.filter(user=user))
        out["Measurements"] = sorted({d for c in repeats for d in measurements.occurrences(c, first, last)}) if repeats else monthly
        if not repeats:
            unset.append("measurements")
    if "photos" in on:
        s = PhotoSchedule.objects.filter(user=user).first()
        out["Progress photos"] = ([s.start + dt.timedelta(weeks=s.weeks * n) for n in range((last - s.start).days // (7 * s.weeks) + 1)]
                                  if s else monthly)
        if not s:
            unset.append("photos")
    return {k: [d for d in v if first <= d <= last] for k, v in out.items()}, unset


def _next_month(day):
    return (day.replace(day=1) + dt.timedelta(days=32)).replace(day=1)


def _days_text(days):
    if len(days) > 5:
        return f"{len(days)} times"
    return ", ".join(f"{d:%a} {d.day}" for d in days)


def outlook(user, today=None):
    """{"months": [...], "stages": [...], ...} for the Your year page, or None without a plan."""
    today = today or user.profile.today()
    if planner.latest_version(user) is None:
        return None
    own = engine.own_program(planner.latest_version(user).template)
    if own:
        return own_outlook(user, today, own)
    f = _Forecast(user, today)
    last = f.start.replace(day=1)
    for _ in range(MONTHS):
        last = _next_month(last)
    last = last.replace(day=calendar.monthrange(last.year, last.month)[1])
    check_ins, unset = _check_ins(user, f.start, last)
    trained, rotation, day = [], len(f.template.get("strength") or []), f.start
    while day <= last and rotation:
        if planner.slot_kind(user.profile, day) == "strength":
            title, items = f.session(day)
            trained.append({"day": day, "stage": f.stage, "mode": f.mode, "title": title, "items": items})
            f.train(day, items)
        day += dt.timedelta(days=1)
    seen = {i["exercise"] for s in trained[:rotation] for i in s["items"]}
    months, first = [], f.start.replace(day=1)
    while first <= last:
        month = [s for s in trained if (s["day"].year, s["day"].month) == (first.year, first.month)]
        if month:
            new = list(dict.fromkeys(i["exercise"] for s in month for i in s["items"] if i["exercise"] not in seen))
            seen |= set(new)
            months.append({
                "label": f"{first:%B %Y}", "stages": _stages_in(month), "main": _main_lift(month),
                "new": [_name(x) for x in new],
                "checks": [{"count": n, "goal": why == "goal", "when": _when(d)[0].upper() + _when(d)[1:]} for d, n, why in f.checks
                           if (d.year, d.month) == (first.year, first.month)],
                "check_ins": [{"label": k, "days": _days_text(in_month)} for k, v in check_ins.items()
                              if (in_month := [d for d in v if (d.year, d.month) == (first.year, first.month)])],
                "week": _week(month, rotation),
            })
        first = _next_month(first)
    return {"months": months, "stages": _stage_rows(f, last), "held": f.held, "held_by": f.held_by, "next_stage": f.stage + 1 if f.held else None,
            "goal": f.inputs["goal"], "goal_when": f"{_when(f.goal_day)} {f.goal_day.year}" if f.goal_day else "",
            "maintaining": bool(trained) and trained[0]["mode"] == "maintain", "unset": unset}


def own_outlook(user, today, own):
    """The same page for a member's own program (#66): the weeks its file plans, from where the member is now."""
    from . import programs
    versions = list(PlanVersion.objects.filter(user=user).order_by("-number"))
    data = programs.running(programs.current(user))
    began = max(programs._stage_versions(versions, own)[-1].effective_date, dt.date.fromisoformat(own["starts"]))
    k, done = own["stage"] - 1, max(0, (today - began).days // 7)
    status = programs.status(user, versions, today)["decision"]
    left = 0 if status in ("ready", "program_end") else max(1, data["stages"][k]["weeks"] - done)  # not ready yet: the stage gets longer
    return program_year(user, data, max(today, began), k, left)


def program_year(user, data, start, k=0, left=None):
    """A program file spread over the months ahead, in the shape of `outlook`. Also the preview before it is approved."""
    from . import program_file as F
    profile, begins, spans = user.profile, start, []
    for i, s in enumerate(data["stages"][k:], start=k):
        days = 7 * (s["weeks"] if i > k or left is None else left)
        if days:
            spans.append((i, begins, begins + dt.timedelta(days=days - 1)))
            begins += dt.timedelta(days=days)
    if not spans:  # the end of the last stage: it goes on until the member loads something new
        spans = [(k, start, start + dt.timedelta(days=27))]
    last = spans[-1][2]
    check_ins, unset = _check_ins(user, start, last)
    total, seen, months = max(1, (last - start).days), set(), []
    first = start.replace(day=1)
    while first <= last:
        end = _next_month(first) - dt.timedelta(days=1)
        here = [i for i, a, b in spans if a <= end and b >= first]
        new = [x["id"] for i in here for w in data["stages"][i]["workouts"] for x in w["exercises"]]
        fresh = [x for x in dict.fromkeys(new) if x not in seen]
        months.append({"label": f"{first:%B %Y}", "stages": [f"Stage {i + 1} · {data['stages'][i]['name']}" for i in here],
                       "main": [], "checks": [], "new": [_name(x) for x in fresh] if seen else [],
                       "check_ins": [{"label": n, "days": _days_text(m)} for n, v in check_ins.items() if (m := [d for d in v if first <= d <= end])],
                       "week": [{"title": f"{F.DAY_NAMES[w['day']]} · {w['title']}",
                                 "minutes": -(-engine.day_seconds([F.stored(x) for x in w["exercises"]]) // 60),
                                 "rows": [own_row(x) for x in w["exercises"]]} for w in data["stages"][here[-1]]["workouts"]]})
        seen |= set(new)
        first = _next_month(first)
    rows = [{"n": i + 1, "name": data["stages"][i]["name"], "now": i == k and left is not None, "when": f"{_when(a)} {a.year}",
             "left": round((a - start).days / total * 100), "width": max(2, round((b - a).days / total * 100))} for i, a, b in spans]
    return {"months": months, "stages": rows, "held": [], "held_by": [], "next_stage": None, "goal": None, "goal_when": "", "maintaining": False,
            "unset": unset, "program": data["name"], "until": f"{_when(last)} {last.year}", "days": len(profile.strength_day_list)}


def own_row(x):
    """One exercise of a program file in words: "Bodyweight squat 2 × 8, up to 12"."""
    from . import program_file as F
    unit = F.unit_of(x["id"])
    s = "s" if unit == "seconds" else ""
    side = " each side" if engine.EXERCISES[x["id"]].get("per_side") else ""
    more = {"add_reps": f", up to {x.get('up_to')}{s}", "add_time": f", up to {x.get('up_to')}{s}",
            "add_weight": f", up to {x.get('up_to')}, then the next weight", "add_sets": f", up to {x.get('up_to')}{s}, then another set"}
    return f"{_name(x['id'])} {x['sets']} × {x[unit]}{s}{side}{more.get(x['progress'], '')}"


def _stages_in(month):
    out = []
    for s in month:
        label = "Keeping your goal" if s["mode"] == "maintain" else f"Stage {s['stage']} · {S.stage(s['stage'])['name']}"
        if label not in out:
            out.append(label)
    return out


def _main_lift(month):
    """The key lift of each stage in the month (apart from keeping a goal), from its first numbers to its last."""
    runs = {}
    for s in month:
        for i in s["items"]:
            if i.get("main"):
                runs.setdefault((i["exercise"], s["mode"]), []).append(_dose(i))
    return [{"name": _name(slug), "text": doses[0] if doses[0] == doses[-1] else f"{doses[0]} to {doses[-1]}"}
            for (slug, _), doses in runs.items()]


def _week(month, rotation):
    """The last week's workouts of the month, each once, oldest first."""
    return [{"title": s["title"], "minutes": -(-engine.day_seconds(s["items"]) // 60),
             "rows": [f"{_name(i['exercise'])} {_dose(i)}" for i in s["items"]]} for s in month[-rotation:]]


def _stage_rows(f, last):
    """One row per stage still ahead, with its place on a line from now to the end of the year ahead."""
    span = max(1, (last - f.start).days)
    dates = sorted(f.stage_dates.items())
    rows = []
    for i, (n, begins) in enumerate(dates):
        ends = dates[i + 1][1] if i + 1 < len(dates) else f.goal_day or last
        rows.append({"n": n, "name": S.stage(n)["name"], "now": n == f.first_stage, "when": "" if n == f.first_stage else _when(begins),
                     "left": round((begins - f.start).days / span * 100), "width": max(2, round((ends - begins).days / span * 100))})
    if f.goal_day:
        rows.append({"n": None, "name": f"{f.inputs['goal']} pull-ups, then keeping them", "when": _when(f.goal_day), "goal": True,
                     "left": round((f.goal_day - f.start).days / span * 100), "width": max(2, round((last - f.goal_day).days / span * 100))})
    else:
        rows += [{"n": n, "name": S.stage(n)["name"], "later": True} for n in range(dates[-1][0] + 1, 6)]
    return rows
