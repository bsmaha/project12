"""Criteria-based plan adjustments (docs/WORKOUTS.md, Adaptation). Nothing here changes a plan by itself:
`suggestions()` only reads, and `apply()` runs only when the user accepts one suggestion.

- Comfortable completion twice in a row (every set met its target, session easy or moderate, no discomfort):
  suggest one small step up for that exercise.
- Short twice in a row (any set below target): suggest one small step down.
- Hard, mixed or single results: keep the plan as it is (no suggestion: repeating is the default).
- Plan paused (pain or illness), or any pain stop or "had to stop" in the evidence: no step up, ever.
- Two weeks or more without training: offer a reduced restart.
Accepted changes create a new plan version and replace only future, unstarted sessions.
"""
import copy
import datetime as dt

from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts.models import Profile

from . import planner
from .models import AdjustmentDecision, ScheduledSession, SessionExercise

WINDOW_DAYS = 21
ABSENCE_DAYS = 14
MAX_REPS, MAX_SECONDS, MAX_SETS = 15, 60, 3
MIN_REPS, MIN_SECONDS = 1, 10


class Stale(Exception):
    """The suggestion no longer matches the plan or the evidence; nothing was changed."""


def _step(target, unit, up):
    if unit == "seconds":
        return min(MAX_SECONDS, target + 5) if up else max(MIN_SECONDS, target - 5)
    return min(MAX_REPS, target + 1) if up else max(MIN_REPS, target - 1)


def _template_items(template, slug):
    return [it for kind in ("strength", "mobility") for day in template.get(kind, []) for it in day.get("items", [])
            if it.get("exercise") == slug]


def _evidence(user, today):
    """{slug: [attempt, attempt]} the two most recent finished attempts of each prescribed exercise (not swaps)."""
    attempts = (SessionExercise.objects.filter(session__user=user, session__finished_at__isnull=False,
                                               session__date__gte=today - dt.timedelta(days=WINDOW_DAYS),
                                               substituted_from__isnull=True)
                .select_related("session", "exercise").prefetch_related("sets").order_by("-session__date", "order"))
    out = {}
    for a in attempts:
        out.setdefault(a.exercise.slug, [])
        if len(out[a.exercise.slug]) < 2:
            out[a.exercise.slug].append(a)
    return out


def _comfortable(a):
    s = a.session
    sets = list(a.sets.all())
    return (sets and all(x.status == "completed" for x in sets) and not a.stop_reason
            and s.difficulty in ("easy", "moderate") and s.discomfort in ("", "none"))


def _short(a):
    sets = [x for x in a.sets.all() if x.status in ("completed", "partial")]
    return bool(sets) and any(x.status == "partial" for x in sets) and not a.stop_reason


def _pain(a):
    return a.stop_reason == "pain" or a.session.discomfort == "stopped" or a.session.status_reason in ("pain", "unwell")


def suggestions(user):
    profile = Profile.objects.get(user=user)
    if profile.paused_at or not profile.onboarded_at:
        return []
    version = planner.latest_version(user)
    if version is None:
        return []
    today = profile.today()
    answered = set(AdjustmentDecision.objects.filter(user=user).values_list("key", flat=True))
    out = []
    last_trained = (ScheduledSession.objects.filter(user=user, started_at__isnull=False)
                    .order_by("-date").values_list("date", flat=True).first())
    if last_trained and (today - last_trained).days >= ABSENCE_DAYS:
        key = f"restart:{last_trained.isoformat()}"
        if key not in answered:
            out.append({"key": key, "kind": "restart", "title": "Restart gently",
                        "text": f"It's been {(today - last_trained).days} days since your last session. Missed days stay "
                                "in your history as skipped; your next three strength sessions are one set of each exercise.",
                        "base": version.number})
    for slug, pair in _evidence(user, today).items():
        if len(pair) < 2 or any(_pain(a) for a in pair):
            continue
        items = _template_items(version.template, slug)
        if not items:
            continue
        unit = pair[0].unit
        target = int(items[0]["target"])
        evidence = ",".join(str(a.session_id) for a in pair)
        name = pair[0].exercise.name
        if all(_comfortable(a) for a in pair):
            new = _step(target, unit, up=True)
            sets = int(items[0]["sets"])
            if new == target and sets < MAX_SETS:
                change = {"sets": sets + 1}
                text = f"Both recent {name.lower()} sessions felt comfortable. Add a set: {sets + 1} × {target}."
            elif new != target:
                change = {"target": new}
                text = f"Both recent {name.lower()} sessions felt comfortable. Next target: {new}{'s' if unit == 'seconds' else ''} (was {target})."
            else:
                continue
            kind = "progress"
        elif all(_short(a) for a in pair):
            new = _step(target, unit, up=False)
            if new == target:
                continue
            change, kind = {"target": new}, "reduce"
            text = f"The last two {name.lower()} sessions came in under target. Next target: {new}{'s' if unit == 'seconds' else ''} (was {target})."
        else:
            continue
        key = f"{kind}:{slug}:{evidence}"
        if key not in answered:
            out.append({"key": key, "kind": kind, "title": name, "text": text, "slug": slug, "change": change,
                        "base": version.number})
    return out


@transaction.atomic
def decide(user, key, accept):
    """Accept or dismiss one current suggestion. Re-checks it under a lock; a stale or answered one changes nothing."""
    Profile.objects.select_for_update().get(user=user)
    current = {s["key"]: s for s in suggestions(user)}
    s = current.get(key)
    if s is None:
        raise Stale("This suggestion no longer applies. Nothing was changed.")
    version = None
    if accept:
        today = Profile.objects.get(user=user).today()
        if s["kind"] == "restart":
            planner.restart(user, reduced=True, reason="absence")
        else:
            template = copy.deepcopy(planner.latest_version(user).template)
            for it in _template_items(template, s["slug"]):
                it.update({k: v for k, v in s["change"].items()})
            version = planner.new_version(user, template, "adjust", today, rationale=s["text"])
            planner.regenerate(user, version, today)
    try:
        with transaction.atomic():
            AdjustmentDecision.objects.create(user=user, key=key, decision="accepted" if accept else "dismissed",
                                              plan_version=version)
    except IntegrityError:
        raise Stale("Already answered. Nothing was changed.")
    return version
