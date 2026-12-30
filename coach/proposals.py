"""Plan-change proposals from any AI (the in-site coach or a connected assistant). The AI's output is untrusted data:
`create()` checks every operation against the member's current plan, keeps only the allowed ones, and stores them as a
pending proposal. Nothing changes until the member presses Apply on the website; `apply()` then re-checks everything
under a lock and either applies all of it or nothing.

Allowed operations, each reusing the app's own rule so no AI path can do what the member could not do by hand:
- shorten   -> planner.shorten   (the approved one-set variant)
- postpone  -> planner.postpone  (moves the chain of sessions, keeps rest days)
- swap      -> an approved alternative the member's equipment and gentle-start setting allow
- recovery  -> planner.recover   (the plan's own mobility day instead of a strength session)
- accept_suggestion -> adjust.decide, only for an open suggestion that eases the plan (adjust.ai_may_accept:
  reduce, easier variant, restart, previous stage, fewer days, maintenance)
There is no operation that increases sets, reps or seconds, resumes a paused plan, or touches a started session.
A pause stops training, not planning: all of them work on a paused plan, which stays paused when one is applied.

A draft for an optional feature (`create_feature`, #27) is stored, reviewed and applied the same way. What it may do is in
`wellness/ai.py`. It never mixes with the workout plan, so a paused or changed plan doesn't affect it, and the other way round."""
import re

from django.core.exceptions import ObjectDoesNotExist
from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts.models import Profile
from training import adjust, planner, safety, workouts
from training.models import ScheduledSession

from .models import CoachProposal

SCHEMA = "project12.plan_proposal.v1"
MAX_OPS = 5
MAX_RATIONALE = 1000
KEY_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
OPS = {"shorten", "postpone", "swap", "recovery", "accept_suggestion"}

# JSON schema handed to providers (strict structured output) and published for MCP clients. Limits such as MAX_OPS
# are enforced by validate(), not by the schema, because strict mode does not accept every keyword.
JSON_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["plan_version", "rationale", "operations"],
    "properties": {
        "plan_version": {"type": "integer"},
        "rationale": {"type": "string"},
        "operations": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["op", "session_id", "exercise", "alternative", "suggestion_key"],
            "properties": {
                "op": {"type": "string", "enum": sorted(OPS)},
                "session_id": {"type": ["integer", "null"]},
                "exercise": {"type": ["string", "null"]},
                "alternative": {"type": ["string", "null"]},
                "suggestion_key": {"type": ["string", "null"]},
            }}},
    },
}


class Invalid(Exception):
    """The proposal as a whole cannot be offered. The message is safe to show."""


class Stale(Exception):
    """The plan changed since the proposal was made. Nothing was applied."""


def _session(user, pk, today):
    if not isinstance(pk, int) or isinstance(pk, bool):
        return None, "Needs a session id."
    s = ScheduledSession.objects.filter(user=user, pk=pk).first()  # another member's id looks the same as a missing one
    if s is None:
        return None, "No such session in your plan."
    if s.date < today:
        return None, "That session is in the past."
    if s.status != "planned" or s.started_at is not None:
        return None, "That session has already started or is closed."
    return s, None


def _check(user, profile, op, today, suggestions):
    """(normalized op with a server-written label, None) or (None, reason)."""
    if not isinstance(op, dict) or op.get("op") not in OPS:
        return None, "Unknown change."
    kind = op["op"]
    if kind == "accept_suggestion":
        key = op.get("suggestion_key")
        s = suggestions.get(key) if isinstance(key, str) else None
        if s is None:
            return None, "No such open suggestion."
        if not adjust.ai_may_accept(s):
            return None, "An AI cannot accept a step up; progression follows the app's own criteria."
        return {"op": kind, "suggestion_key": key, "label": f"Accept suggestion: {s['text']}"}, None
    session, why = _session(user, op.get("session_id"), today)
    if session is None:
        return None, why
    when = session.date.strftime("%a %-d %b")
    if kind == "shorten":
        if session.short:
            return None, "That session is already the short version."
        return {"op": kind, "session_id": session.pk, "label": f"{when}: do the short version (one set of each)"}, None
    if kind == "postpone":
        if not planner.postpone_plan(session):
            return None, "That session cannot be postponed."
        return {"op": kind, "session_id": session.pk,
                "label": f"{when}: postpone {session.get_kind_display().lower()} to the next free training day"}, None
    if kind == "recovery":
        if session.kind != "strength":
            return None, "That session is already a recovery day."
        if planner.recovery(session) is None:
            return None, "Your plan has no recovery day to use instead."
        return {"op": kind, "session_id": session.pk, "label": f"{when}: a recovery day with easy mobility instead of strength"}, None
    # swap
    slug, alt_slug = op.get("exercise"), op.get("alternative")
    attempt = next((a for a in session.attempts.select_related("exercise") if a.exercise.slug == slug), None)
    if attempt is None:
        return None, "That exercise is not in that session."
    link = (attempt.exercise.approved_alternatives().filter(alternative__slug=alt_slug).first()
            if isinstance(alt_slug, str) else None)
    if link is None:
        return None, "Not an approved alternative for that exercise."
    alt = link.alternative
    why = safety.swap_error(attempt, alt)
    if why:
        return None, why
    if not alt.usable_with(profile.has_at(session.place)):
        return None, "You don't have the equipment for that alternative."
    if profile.gentle_start and alt.overhead:
        return None, "Gentle start excludes overhead and hanging exercises."
    return {"op": kind, "session_id": session.pk, "exercise": slug, "alternative": alt.slug,
            "label": f"{when}: {alt.name} instead of {attempt.exercise.name}"}, None


def validate(user, payload):
    """(operations, refused). Raises Invalid when nothing in it can be offered."""
    if not isinstance(payload, dict):
        raise Invalid("The coach's answer was not a proposal.")
    profile = Profile.objects.get(user=user)
    version = planner.latest_version(user)
    if version is None or payload.get("plan_version") != version.number:
        raise Invalid("Your plan changed since this was suggested. Ask again for an up-to-date suggestion.")
    rationale = payload.get("rationale")
    if not isinstance(rationale, str) or not rationale.strip() or len(rationale) > MAX_RATIONALE:
        raise Invalid("The proposal had no usable explanation.")
    ops = payload.get("operations")
    if not isinstance(ops, list) or not ops:
        raise Invalid("The proposal contained no changes.")
    if len(ops) > MAX_OPS:
        raise Invalid(f"Too many changes at once (at most {MAX_OPS}).")
    today = profile.today()
    suggestions = {s["key"]: s for s in adjust.suggestions(user)}
    good, refused, seen = [], [], set()
    for op in ops:
        checked, why = _check(user, profile, op, today, suggestions)
        if checked is not None and checked.get("session_id") in seen:
            checked, why = None, "Only one change per session in one proposal."
        if checked is None:
            refused.append({"op": op.get("op") if isinstance(op, dict) else None, "reason": why})
            continue
        if "session_id" in checked:
            seen.add(checked["session_id"])
        good.append(checked)
    # accepting a suggestion rebuilds future sessions, so it cannot share a proposal with per-session changes
    if any(o["op"] == "accept_suggestion" for o in good) and len(good) > 1:
        raise Invalid("Accepting a suggestion has to be proposed on its own.")
    if not good:
        raise Invalid("None of the suggested changes are allowed: " + "; ".join(r["reason"] for r in refused))
    return good, refused


def _once(user, idempotency_key, make, **scope):
    """The proposal this key already created, or the new one from `make()`. A retry never duplicates. A key belongs to its
    `scope` (source, app and feature): used anywhere else it is simply another key, and says nothing about the first."""
    if not isinstance(idempotency_key, str) or not KEY_RE.match(idempotency_key):
        raise Invalid("Missing or malformed idempotency key.")
    mine = {"user": user, "idempotency_key": idempotency_key, **scope}
    existing = CoachProposal.objects.filter(**mine).first()
    if existing:
        return existing
    try:
        with transaction.atomic():
            return CoachProposal.objects.create(**mine, **make())
    except IntegrityError:
        return CoachProposal.objects.get(**mine)


def create(user, source, idempotency_key, payload, app=""):
    """A pending proposal for the workout plan."""
    def make():
        ops, refused = validate(user, payload)
        return {"plan_version": payload["plan_version"], "rationale": payload["rationale"].strip(), "operations": ops, "refused": refused}
    return _once(user, idempotency_key, make, source=source, app=app, module="")


def validate_feature(user, module, payload, stored=False):
    """(operations, refused) for a draft of one optional feature. Raises Invalid when nothing in it can be offered."""
    from wellness import ai
    rationale, ops = payload.get("rationale"), payload.get("operations")
    if not isinstance(rationale, str) or not rationale.strip() or len(rationale) > MAX_RATIONALE or "\x00" in rationale:
        raise Invalid("The draft had no usable explanation.")
    if module == "nutrition" and ai.NOT_A_MEAL.search(rationale):
        raise Invalid("An AI can only suggest meals: no calorie targets, fasting, skipped meals or supplements.")
    if module == "meal_photos" and ai.NOT_A_LOG.search(rationale):
        raise Invalid("An AI can only describe what was eaten: no targets, diets, skipped meals or judgement.")
    if not isinstance(ops, list) or not ops or len(ops) > ai.MAX_OPS:
        raise Invalid(f"A draft needs 1 to {ai.MAX_OPS} changes.")
    good, refused = ai.check(user, module, ops, stored)
    if not good:
        raise Invalid("None of the suggested changes are allowed: " + "; ".join(dict.fromkeys(r["reason"] for r in refused)))
    return good, refused


@transaction.atomic
def create_feature(user, source, idempotency_key, module, payload, app=""):
    """A pending draft for one optional feature. The feature must be on and the member must let AI draft for it, also to get
    back a draft made before. Both stay locked until the draft is saved: taking them back waits, then makes it stale."""
    from wellness import ai
    from wellness.services import ModuleOff

    from . import hooks
    try:
        ai.lock(user, module)
    except ModuleOff:
        raise Invalid("That feature is off.") from None
    if f"{module}:draft" not in hooks.feature_scopes(user, hooks.lock_settings(user)):
        raise Invalid("You haven't let AI draft for that feature.")

    def make():
        ops, refused = validate_feature(user, module, payload)
        return {"plan_version": 0, "rationale": payload["rationale"].strip(), "operations": ops, "refused": refused}
    return _once(user, idempotency_key, make, source=source, app=app, module=module)


def _swap(session, slug, alt_slug):
    a = session.attempts.select_related("exercise").get(exercise__slug=slug)
    alt = a.exercise.approved_alternatives().get(alternative__slug=alt_slug).alternative
    if safety.swap_error(a, alt):
        raise _NoLongerFits
    a.load, a.load_chosen = workouts.carry_weight(a, alt, Profile.objects.get(user=session.user))
    a.substituted_from = a.substituted_from or a.exercise
    a.exercise = alt
    a.unit = alt.unit
    a.substitution_reason = "coach"
    a.save(update_fields=["substituted_from", "exercise", "unit", "substitution_reason", "load", "load_chosen"])


def apply(user, pk, corrected=None):
    """Apply a pending proposal the member owns: all of it, after re-checking each change, or nothing.
    A proposal that no longer fits is marked stale (that is committed) and Stale is raised.
    `corrected`: the member's own version, for a draft they check on the review page (wellness.ai.log_form)."""
    module = CoachProposal.objects.filter(user=user, pk=pk).values_list("module", flat=True).first()
    problem = _apply_feature(user, pk, module, corrected) if module else _apply(user, pk)
    if problem:
        raise Stale(problem)
    return CoachProposal.objects.get(user=user, pk=pk)


@transaction.atomic
def _apply(user, pk):
    """None when applied, else the reason nothing was applied (no exception inside, so marking stale commits)."""
    Profile.objects.select_for_update().get(user=user)
    p = CoachProposal.objects.select_for_update().filter(user=user, pk=pk).first()
    if p is None:
        raise CoachProposal.DoesNotExist
    if p.status != "pending":
        return "This proposal was already answered."
    # Lock the sessions it touches before checking them: starting a workout locks the same row, so a workout cannot
    # start between this check and the change.
    ids = sorted({o["session_id"] for o in p.operations if isinstance(o, dict) and type(o.get("session_id")) is int})
    list(ScheduledSession.objects.select_for_update().filter(user=user, pk__in=ids).order_by("pk"))
    try:
        ops, _ = validate(user, {"plan_version": p.plan_version, "rationale": p.rationale, "operations": p.operations})
    except Invalid as e:
        _close(p, "stale")
        return f"{e} Nothing was changed."
    if len(ops) != len(p.operations):
        _close(p, "stale")
        return "Part of this proposal no longer fits your plan, so none of it was applied. Ask again."
    try:
        with transaction.atomic():  # all of it or none of it; a failure part-way undoes the earlier changes
            for op in ops:
                _apply_op(user, op)
    except (_NoLongerFits, adjust.Stale, ValueError, ObjectDoesNotExist):
        _close(p, "stale")
        return "Part of this proposal no longer fits your plan, so none of it was applied. Ask again."
    _close(p, "applied")
    return None


@transaction.atomic
def _apply_feature(user, pk, module, corrected):
    """As _apply, for a draft of an optional feature. Locks in the order of hooks.lock_settings."""
    from wellness import ai
    from wellness.services import ModuleOff

    from . import hooks
    try:
        ai.lock(user, module)
    except ModuleOff:
        return "That feature is off. Nothing was changed."
    cs = hooks.lock_settings(user)
    p = CoachProposal.objects.select_for_update().get(user=user, pk=pk)
    if p.status != "pending":
        return "This proposal was already answered."
    gone = "Part of this draft no longer fits, so nothing was changed. Ask again."
    try:
        ops, refused = validate_feature(user, module, {"rationale": p.rationale, "operations": p.operations}, stored=True)
    except Invalid:
        ops, refused = [], True
    if refused or f"{module}:draft" not in hooks.feature_scopes(user, cs):
        _close(p, "stale")
        return gone
    ai.write(user, module, ops, corrected)
    _close(p, "applied")
    return None


class _NoLongerFits(Exception):
    pass


def _apply_op(user, op):
    if op["op"] == "accept_suggestion":
        adjust.decide(user, op["suggestion_key"], accept=True)
        return
    session = ScheduledSession.objects.select_for_update().get(user=user, pk=op["session_id"])
    if _session(user, session.pk, Profile.objects.get(user=user).today())[0] is None:
        raise _NoLongerFits
    if op["op"] == "shorten":
        planner.shorten(session)
    elif op["op"] == "postpone":
        planner.postpone(session)
    elif op["op"] == "recovery":
        planner.recover(session)
    else:
        _swap(session, op["exercise"], op["alternative"])


def reject(user, pk):
    with transaction.atomic():
        p = CoachProposal.objects.select_for_update().get(user=user, pk=pk)
        if p.status == "pending":
            _close(p, "rejected")
    return p


def expire_pending(user, source=None, module=None):
    qs = CoachProposal.objects.filter(user=user, status="pending")
    if module:
        qs = qs.filter(module=module)
    if source:
        qs = qs.filter(source=source)
    return qs.update(status="stale", decided_at=timezone.now())


def _close(p, status):
    p.status = status
    p.decided_at = timezone.now()
    p.save(update_fields=["status", "decided_at"])
