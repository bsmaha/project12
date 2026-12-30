"""Turn coach records into the template contexts of Claudia D's design (PR #9, docs/AI-COACH-DESIGN.md). Model text
is passed through only as plain strings; dates, links, checks and refusal reasons come from Project12."""
import datetime as dt

from django.conf import settings
from django.urls import reverse
from django.utils import timezone

from training import adjust, planner
from training.models import ScheduledSession
from wellness.modules import BY_CODE

from .models import CoachAnswer, CoachProposal

ANSWER_TTL = dt.timedelta(hours=2)
EXAMPLES = ["How am I progressing toward my pull-up goal?", "What did I manage this week?",
            "How do sleep and workout performance compare?", "Can I make next week's plan easier?"]
FEATURE_EXAMPLES = {"nutrition:draft": "Suggest three simple dinners for the coming days.",
                    "supplements:draft": "Do the times I take my supplements fit their instructions?"}
SAFETY_NOTE = ("You mentioned pain or feeling unwell. Stop that exercise and check with a doctor or physiotherapist "
               "before continuing.")
DOW = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
SOURCE_LABELS = {"byok": "Coach", "mcp": "ChatGPT"}
STATUS = {"pending": "open", "applied": "approved", "rejected": "rejected", "stale": "stale"}
CHECKS = {
    "base": ["Only future sessions you haven't started can change; your history stays as logged",
             "Nothing gets harder: no extra sets, reps or seconds"],
    "postpone": "Postponed sessions keep their order and your rest days",
    "swap": "Swaps use approved alternatives your equipment and gentle-start setting allow",
    "shorten": "A shorter session uses the approved one-set variant",
    "recovery": "A recovery day uses your plan's own mobility exercises",
    "accept_suggestion": "Uses Project12's own suggestion, worked out from your logged sessions",
}


FEATURE_CHECKS = {
    "nutrition": ["Only adds these meals. Nothing you planned or recorded changes",
                  "None of the foods you said you avoid is named. Project12 can't know what a product contains, so check it yourself",
                  "No calorie targets, fasting or skipped meals"],
    "supplements": ["Only the times of day change, as many as now. Products and amounts stay as you entered them",
                    "What you recorded stays. The new times start today, or tomorrow if something is already recorded today",
                    "Project12 looks for common words about timing in your directions, but can't understand them all. Check that the new times follow them",
                    "Project12 doesn't check supplements. Follow the label, or ask a pharmacist or doctor"],
    "meal_photos": ["Only records what you ate at this meal. What you planned stays as it was",
                    "Portions and nutrition figures from a photo are guesses. They stay marked as an estimate until you say otherwise",
                    "Nothing is saved until you approve it, and then exactly what you see in the boxes"],
}


def examples(features):
    return EXAMPLES + [text for code, text in FEATURE_EXAMPLES.items() if code in features]


def reachable_answers(user):
    """Saved answers, and unsaved ones still inside their short life."""
    from django.db.models import Q
    return CoachAnswer.objects.filter(user=user).filter(
        Q(saved_at__isnull=False) | Q(created_at__gte=timezone.now() - ANSWER_TTL))


def answer_context(a):
    r = a.result or {}
    sessions = {s.pk: s for s in ScheduledSession.objects.filter(
        user=a.user, pk__in=[e.get("session_id") for e in r.get("evidence", [])])}
    evidence = []
    for e in r.get("evidence", []):
        s = sessions.get(e.get("session_id"))
        if s is None:  # the model cited something that isn't this member's record: drop it
            continue
        evidence.append({"when": s.date.strftime("%a %-d %b"), "text": e.get("text", ""), "url": reverse("history"),
                         "link_label": "Session"})
    return {"pk": a.pk, "kind": a.kind, "title": r.get("title") or "Coach answer", "question": a.question,
            "created_at": a.created_at, "provider_label": "OpenAI", "evidence": evidence,
            "went_well": r.get("went_well", []), "cant_tell": r.get("cant_tell", []),
            "suggestions": r.get("suggestions", []), "safety_note": SAFETY_NOTE if r.get("safety") else None,
            "saved": a.saved_at is not None, "limited_data": a.limited_data}


def used_context(used):
    """JSON-stored `used` back to dates for the template."""
    out = dict(used or {})
    for k in ("date_from", "date_to"):
        if isinstance(out.get(k), str):
            out[k] = dt.date.fromisoformat(out[k])
    return out


def proposal_summary(p):
    return {"pk": p.pk, "title": proposal_title(p), "module": p.module, "summary": "; ".join(o["summary" if p.module else "label"] for o in p.operations[:2]),
            "source_label": SOURCE_LABELS.get(p.source, "AI"), "created_at": p.created_at}


def proposal_title(p):
    ops = p.operations
    if p.module:
        return ops[0]["summary"] if len(ops) == 1 else f"{len(ops)} meals" if p.module == "nutrition" else f"Other times for {len(ops)} supplements"
    if len(ops) == 1:
        return ops[0]["label"].split(": ", 1)[-1][:1].upper() + ops[0]["label"].split(": ", 1)[-1][1:]
    return f"{len(ops)} changes to your plan"


def _kind_label(s, short=False, recovery=False):
    if s is None:
        return "Rest"
    if s.status == "skipped":
        return "Skipped"
    label = "Train" if s.kind == "strength" and not recovery else "Mobility"
    return label + (" · short" if short else "")


def _rows(p):
    """Now / After for one week, from the member's real sessions and the proposal's operations."""
    user = p.user
    today = user.profile.today()
    ids = [o["session_id"] for o in p.operations if o.get("session_id")]
    first = ScheduledSession.objects.filter(user=user, pk__in=ids).order_by("date").first()
    start_day = first.date if first else today
    start = start_day - dt.timedelta(days=start_day.weekday())
    days = [start + dt.timedelta(days=i) for i in range(7)]
    sessions = list(ScheduledSession.objects.filter(user=user, date__gte=start, date__lt=start + dt.timedelta(days=21)))
    now = {s.date: s for s in sessions if s.date in days}
    moved, changed_pk, short, recovery = {}, set(), set(), set()
    for o in p.operations:
        if o["op"] == "postpone":
            s = next((x for x in sessions if x.pk == o["session_id"]), None)
            if s:
                for chained, new_date in planner.postpone_plan(s):
                    moved[chained.pk] = new_date
        elif o["op"] in ("shorten", "swap", "recovery"):
            changed_pk.add(o["session_id"])
            if o["op"] == "recovery":
                recovery.add(o["session_id"])
            if o["op"] == "shorten":
                short.add(o["session_id"])
        elif o["op"] == "accept_suggestion":
            s = next((x for x in adjust.suggestions(user) if x["key"] == o["suggestion_key"]), None)
            if s and s["kind"] == "restart":
                for x in planner.future_unstarted(user, today).filter(kind="strength").order_by("date")[:3]:
                    changed_pk.add(x.pk)
                    short.add(x.pk)
            elif s:
                for x in planner.future_unstarted(user, today).filter(attempts__exercise__slug=s.get("slug")):
                    changed_pk.add(x.pk)
    after = {}
    for s in sessions:
        d = moved.get(s.pk, s.date)
        if d in days:
            after[d] = s
    now_row = [{"dow": DOW[i], "kind": _kind_label(now.get(d)), "changed": False, "rest": now.get(d) is None}
               for i, d in enumerate(days)]
    after_row = []
    for i, d in enumerate(days):
        s = after.get(d)
        before = now.get(d)
        changed = (s is not None and (s.pk in changed_pk or moved.get(s.pk) is not None)) or \
                  (before is not None and before.pk in moved and s is not before)
        after_row.append({"dow": DOW[i], "kind": _kind_label(s, short=s is not None and s.pk in short,
                                                                  recovery=s is not None and s.pk in recovery),
                          "changed": changed, "rest": s is None})
    return start, [{"label": "Now", "days": now_row}, {"label": "After", "days": after_row}], \
        len({*changed_pk, *moved})


def _refused(p):
    return [{"what": _what(r.get("op")), "why": r["reason"]} for r in p.refused]


def _feature_page(p, module):
    if p.module != "meal_photos":
        return {"label": module.label, "url": reverse(module.home), "home_label": module.home_label}
    pk = p.operations[0]["meal_id"]
    there = p.user.day_entries.filter(pk=pk).exists()
    return {"label": module.label, "url": reverse("nutrition:meal", args=[pk]) if there else reverse("nutrition:week"), "home_label": "The meal" if there else "Meals"}


def _feature_context(p):
    module = BY_CODE[p.module]
    return {"pk": p.pk, "title": proposal_title(p), "source": p.source, "source_label": SOURCE_LABELS.get(p.source, "AI"),
            "created_at": p.created_at, "rationale": p.rationale, "status": STATUS.get(p.status, "stale"), "refused": _refused(p),
            "checks": FEATURE_CHECKS[p.module], "feature": _feature_page(p, module),
            "changes": [{"what": o["what"], "before": o["before"], "after": o["after"], "directions": o.get("directions")} for o in p.operations]}


def proposal_context(p):
    if p.module:
        return _feature_context(p)
    version = planner.latest_version(p.user)
    start, rows, n = _rows(p)
    kinds = {o["op"] for o in p.operations}
    checks = list(CHECKS["base"]) + [CHECKS[k] for k in ("postpone", "swap", "shorten", "recovery", "accept_suggestion") if k in kinds]
    paused = bool(p.user.profile.paused_at)
    if paused and p.status == "pending":
        checks.append("Your plan stays paused. Approving changes the coming workouts, and only you can resume training")
    if p.status == "pending":
        checks.append(f"Plan version {p.plan_version} is still current" if version and version.number == p.plan_version
                      else "Rechecked when you approve")
    return {"pk": p.pk, "title": proposal_title(p), "source": p.source,
            "source_label": SOURCE_LABELS.get(p.source, "AI"), "created_at": p.created_at,
            "plan_version": p.plan_version, "current_version": version.number if version else None,
            "affects_label": f"affects {n} session{'s' if n != 1 else ''}" if n else "affects future sessions",
            "rationale": p.rationale, "week_label": f"Week of {start.strftime('%-d %b')}", "rows": rows,
            "checks": checks, "refused": _refused(p), "paused": paused,
            "status": STATUS.get(p.status, "stale")}


def _what(op):
    return {"shorten": "Shorten a session", "postpone": "Move a session", "swap": "Swap an exercise", "recovery": "Make it a recovery day",
            "accept_suggestion": "Accept a suggestion", "add_meal": "Add a meal",
            "retime_supplement": "Change when you take a supplement", "log_meal": "Log what you ate"}.get(op, "A change Project12 doesn't support")


def open_proposals(user):
    return [proposal_summary(p) for p in CoachProposal.objects.filter(user=user, status="pending")]


def connector_url():
    """The MCP address, only once the connector exists (#6) and the public origin is configured."""
    from connector import tools
    if not tools.enabled():
        return None
    return settings.PUBLIC_BASE_URL + "/mcp"


MCP_EXAMPLES = [
    "How did my last two weeks go?",
    "Compare my sleep and workout performance without assuming causation.",
    "What does my current stage require?",
    "Suggest a lighter upcoming session for my review.",
]


def mcp_apps(user):
    from connector import tools
    out = []
    for a in tools.connected_apps(user):
        parts = ["training"] + (["drafts"] if a["can_draft"] else []) + (["sleep and heart rate"] if a["can_health"] else []) + \
            [f["label"].lower() for f in a["features"]]
        out.append({**a, "scopes_label": "Reads " + ", ".join(parts[:1]) + (" · " + ", ".join(parts[1:]) if parts[1:] else "")})
    return out


def mcp_drafts(user):
    return [{"pk": p.pk, "title": proposal_summary(p).get("title", "Plan change"), "source_label": "Connected AI",
             "created_at": p.created_at}
            for p in CoachProposal.objects.filter(user=user, status="pending", source="mcp")]
