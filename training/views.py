import datetime as dt
import functools
import zoneinfo
from urllib.parse import quote


from core.context import support_link
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import F
from django.http import Http404, HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from accounts import terms
from accounts.models import EQUIPMENT_CHOICES, EQUIPMENT_LABELS, EXPERIENCE_CHOICES, WEEKDAY_CODES, WEEKDAYS
from coach import hooks as coach_hooks
from community import services as community
from wellness import services as wellness

from . import adjust, catalog, engine, indoor, planner, programs, stages, workouts, year
from .models import (Exercise, ExerciseVideo, PlanVersion, PullupTest, ScheduledSession, SessionExercise, SetResult,
                     UserVideoChoice, VideoReport)
from .presenters import (calendar_label, calendar_status, exercise_view, fmt_seconds, results_display,
                         target_text, weights_used)


# ---- gate ---------------------------------------------------------------------------------------------------------

def app_view(onboarded=True):
    """Signed in, email confirmed and (by default) onboarded. Every app view filters by request.user."""
    def deco(view):
        @functools.wraps(view)
        @login_required
        def wrapper(request, *args, **kwargs):
            user = request.user
            if not user.email_verified_at and not user.is_staff:
                return redirect("verify_sent")
            if not terms.accepted(user):
                return redirect(f"{reverse('accept_terms')}?next={quote(request.get_full_path())}")
            if onboarded and not user.profile.onboarded_at:
                return redirect("onboarding")
            if onboarded:
                planner.withdraw_full_body(user)
            return view(request, *args, **kwargs)
        return wrapper
    return deco


def wants_json(request):
    return "application/json" in request.headers.get("Accept", "")


# ---- onboarding ---------------------------------------------------------------------------------------------------

MINUTE_CHOICES = [(10, "Short: the essentials only."), (15, "Recommended for most people."), (20, "Unhurried, with longer rests.")]
YES_NO = [("yes", "Yes"), ("no", "No")]
# (code, question, answers). "yes" rules out hanging and overhead work until the member changes it; nothing else does.
SAFETY_QUESTIONS = [
    ("injury", "Have you had a shoulder, elbow or back injury?",
     [("no", "No"), ("recovered", "Yes, fully recovered"), ("yes", "Yes, not fully recovered")]),
    ("overhead", "Do you have pain, weakness or restricted movement lifting your arms overhead?", YES_NO),
    ("advised", "Has a clinician advised you to avoid hanging or overhead exercise?", YES_NO),
]


def read_safety(post):
    """The answered safety questions in a form. Anything that isn't one of the answers counts as not answered."""
    return {code: post[f"safety_{code}"] for code, _, answers in SAFETY_QUESTIONS if post.get(f"safety_{code}") in dict(answers)}


def rules_out_overhead(answers):
    return "yes" in answers.values()
TOTAL_STEPS = 7


def _int(value, default, lo, hi):
    try:
        return max(lo, min(hi, int(value)))
    except (TypeError, ValueError):
        return default


def _date(value):
    try:
        return dt.date.fromisoformat(value) if value else None
    except ValueError:
        return None


def _valid_tz(name):
    try:
        zoneinfo.ZoneInfo(name)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError, TypeError):
        return False
    return True


def _days_label(codes):
    return ", ".join(label for code, label in WEEKDAYS if code in codes)


def _onboarding_inputs(v):
    return {"baseline": v["current_pullups"] if v.get("pullups_known", True) else None, "goal": v["goal_pullups"],
            "aspiration_date": v.get("target_date") or None, "experience": v.get("experience", "new"),
            "days": v["strength_days"], "minutes": v["session_minutes"], "equipment": sorted(v.get("equipment", [])),
            "overhead_restricted": bool(v.get("gentle_start"))}


def _onboarding_summary(v):
    goal = f"{v['goal_pullups']} strict pull-ups"
    if v.get("target_mode") == "date" and v.get("target_date"):
        goal += f" · check in {dt.date.fromisoformat(v['target_date']).strftime('%-d %b %Y')}"
    eq = [EQUIPMENT_LABELS[c] for c in v.get("equipment", []) if c in EQUIPMENT_LABELS]
    template = engine.build(_onboarding_inputs(v))
    m = template["meta"]
    stage = f"Stage {m['stage']} · {stages.stage(m['stage'])['name']}" + (" · maintenance" if m["mode"] == "maintain" else "") + \
        (" · gentle start, no hanging" if v.get("gentle_start") else "")
    known = v.get("pullups_known", True)
    rows = [("Pull-ups today", v["current_pullups"] if known else "Not sure"), ("Goal", goal),
            ("Sessions", f"{v['session_minutes']} minutes"), ("Strength days", _days_label(v["strength_days"])),
            ("Equipment", ", ".join(eq) or "None: floor, wall and countertop"), ("Starting with", stage)]
    return rows, engine.rationale(template), engine.describe(template)


@app_view(onboarded=False)
def onboarding(request):
    v = request.session.get("onboarding") or {"current_pullups": 0, "goal_pullups": 12, "target_mode": "none",
                                              "target_date": "", "session_minutes": 15,
                                              "strength_days": ["mon", "wed", "fri"], "equipment": [], "safety": {}}
    step = _int(request.POST.get("step") if request.method == "POST" else request.GET.get("step"), 1, 1, TOTAL_STEPS)
    ctx = {}
    if request.method == "POST":
        p = request.POST
        if p.get("tz") and _valid_tz(p["tz"]):  # an unknown timezone from the phone is ignored; the default stays
            v["tz"] = p["tz"]
        if "back" in p:
            step = max(1, step - 1)
        else:
            ok = True
            if step == 1:
                v["current_pullups"] = _int(p.get("current_pullups"), 0, 0, 99)
                v["pullups_known"] = p.get("pullups_unknown") != "1"
                v["experience"] = p.get("experience") if p.get("experience") in dict(EXPERIENCE_CHOICES) else "new"
            elif step == 2:
                v["goal_pullups"] = _int(p.get("goal_pullups"), 12, 1, 99)
                v["target_mode"] = "date" if p.get("target_mode") == "date" else "none"
                d = _date(p.get("target_date"))
                v["target_date"] = d.isoformat() if d and v["target_mode"] == "date" else ""
            elif step == 3:
                v["session_minutes"] = _int(p.get("session_minutes"), 15, 10, 20)
                if v["session_minutes"] not in (10, 15, 20):
                    v["session_minutes"] = 15
            elif step == 4:
                days = [d for d in WEEKDAY_CODES if d in p.getlist("strength_days")]
                v["strength_days"] = days
                if not stages.MIN_DAYS <= len(days) <= stages.MAX_DAYS or planner.back_to_back(days):
                    ok = False
                    ctx["back_to_back"] = planner.back_to_back(days)
                    ctx["days_error"] = not stages.MIN_DAYS <= len(days) <= stages.MAX_DAYS
            elif step == 5:
                v["equipment"] = [c for c, _ in EQUIPMENT_CHOICES if c in p.getlist("equipment")]
            elif step == 6:
                v["safety"] = read_safety(p)
                v["gentle_start"] = rules_out_overhead(v["safety"])
            elif step == 7:
                return _finish_onboarding(request, v, _date(p.get("start_date")))
            if ok:
                step += 1
        request.session["onboarding"] = v
    if step == 6:
        ctx["gentle_start"] = v.get("gentle_start", False)
    ctx.update(step=step, total=TOTAL_STEPS, step_range=range(1, TOTAL_STEPS + 1), values=v,
               minute_choices=MINUTE_CHOICES, weekdays=WEEKDAYS, equipment_choices=EQUIPMENT_CHOICES,
               safety_questions=SAFETY_QUESTIONS, today=request.user.profile.today(), experience_choices=EXPERIENCE_CHOICES)
    ctx["own_program"] = programs.released()
    if step == TOTAL_STEPS:
        ctx["summary"], ctx["why"], ctx["week"] = _onboarding_summary(v)
    return render(request, "project12/app/onboarding.html", ctx)


def _finish_onboarding(request, v, start_date):
    user = request.user
    profile = user.profile
    if profile.onboarded_at:
        return redirect("today")
    if v.get("tz"):
        profile.timezone = v["tz"]
    today = profile.today()
    if not start_date or start_date < today or start_date > today + dt.timedelta(days=28):
        start_date = today
    profile.current_pullups = v["current_pullups"]
    profile.pullups_known = v.get("pullups_known", True)
    profile.experience = v.get("experience", "new")
    profile.goal_pullups = v["goal_pullups"]
    profile.target_date = _date(v.get("target_date"))
    profile.session_minutes = v["session_minutes"]
    profile.strength_days = ",".join(v["strength_days"]) or "mon,wed,fri"
    profile.equipment = v["equipment"]
    profile.safety_answers = v.get("safety", {})
    profile.gentle_start = bool(v.get("gentle_start"))
    profile.save()
    if profile.pullups_known:
        PullupTest.objects.create(user=user, date=today, count=v["current_pullups"], note="Starting estimate")
    planner.start_plan(user, start_date)
    request.session.pop("onboarding", None)
    return redirect("own_program" if "own" in request.POST and programs.released() else "today")


# ---- Today ----------------------------------------------------------------------------------------------------------

def _attempt_rows(session):
    rows = []
    for a in session.attempts.select_related("exercise").prefetch_related("sets"):
        rows.append({"name": a.exercise.name, "target_text": target_text(a), "done": a.status not in ("pending", "partial"),
                     "url": reverse("workouts:attempt", args=[a.pk])})
    return rows


@app_view()
def today(request):
    user = request.user
    profile = user.profile
    now_local = profile.local_now()
    today_d = now_local.date()
    workouts.close_stale(user)
    planner.ensure_horizon(user)
    agenda = wellness.agenda(user, today_d)  # None unless the member turned an optional module on
    if profile.paused_at:
        return render(request, "project12/app/today.html", {"day": {"date": today_d, "state": "paused", "reason": profile.pause_reason},
                                                            "agenda": agenda, "community": community.link(request)})
    s, overdue = workouts.todays_session(user, today_d)
    state = "overdue" if overdue and s.started_at is None else None  # started: resumed or done, like any other
    checkin = _checkin_session(user, today_d)
    if s is None:
        return render(request, "project12/app/today.html", {"day": {"date": today_d, "state": "rest"}, "checkin": checkin,
                                                            "agenda": agenda, "community": community.link(request)})
    if state is None:
        if s.status in ("completed", "partial"):
            state = "done"
        elif s.status == "skipped":
            state = "skipped"
        elif s.started_at:
            state = "resumed"
        else:
            state = "planned"
    rows = _attempt_rows(s)
    nxt = workouts.next_open_attempt(s)
    day = {"pk": s.pk, "date": today_d, "state": state, "kind": s.get_kind_display(), "week": s.week, "number": s.day_number,
           "title": s.title, "minutes": s.minutes, "exercise_count": len(rows), "done_count": sum(r["done"] for r in rows),
           "started_at": s.started_at.astimezone(profile.tz) if s.started_at else None,
           "session_pk": s.pk, "next_exercise_name": nxt.exercise.name if nxt else "", "overdue_from": s.date,
           "status": s.status, "place": indoor.summary(s),
           "can_switch": s.kind == "strength" and s.status == "planned" and s.started_at is None}
    return render(request, "project12/app/today.html", {"day": day, "exercises": rows, "checkin": checkin, "agenda": agenda, "community": community.link(request),
                                                        "ai_links": coach_hooks.today_links(request.user)})


CHECKIN_CHOICES = [("fine", "Fine"), ("sore", "A bit sore"), ("pain", "Pain")]


def _checkin_session(user, today_d):
    """Yesterday's (or the day before's) finished strength session without a next-day answer. Optional: skipping it
    never counts against anyone; it only lets a "sore" or "pain" hold a step up."""
    return (ScheduledSession.objects.filter(user=user, kind="strength", finished_at__isnull=False, next_day_feeling="",
                                            date__gte=today_d - dt.timedelta(days=2), date__lt=today_d)
            .order_by("-date").first())


@require_POST
@app_view()
def checkin(request, pk):
    s = get_object_or_404(ScheduledSession, pk=pk, user=request.user, finished_at__isnull=False)
    value = request.POST.get("feeling")
    if value in dict(CHECKIN_CHOICES) and not s.next_day_feeling:
        s.next_day_feeling = value
        s.save(update_fields=["next_day_feeling"])
        if value == "pain":
            messages.info(request, "Noted: no step-ups until this settles. If something hurts, use Can't train today → "
                                   "Pain to pause your plan.")
    return redirect("today")


# ---- workout ---------------------------------------------------------------------------------------------------------

def _session_ctx(session):
    return {"pk": session.pk, "started_at": session.started_at, "week": session.week, "day": session.day_number}


@require_POST
@app_view()
def start(request, pk):
    get_object_or_404(ScheduledSession, pk=pk, user=request.user)
    try:
        session, attempt = workouts.start(request.user, pk)
    except workouts.Refused as e:
        messages.error(request, str(e))
        return redirect("today")
    if attempt is None:
        return redirect("workouts:recap", session.pk)
    return redirect("workouts:attempt", attempt.pk)


@app_view()
def attempt_view(request, pk):
    attempt = get_object_or_404(SessionExercise.objects.select_related("session", "exercise"), pk=pk, session__user=request.user)
    session = attempt.session
    if request.user.profile.paused_at and session.finished_at is None:
        return redirect("workouts:recap", session.pk)  # paused: results can be viewed and finished, not continued
    attempts = list(session.attempts.select_related("exercise").prefetch_related("sets"))
    sets = list(attempt.sets.all())
    current = next((s for s in sets if s.status == "pending"), None)
    weights = workouts.weight_options(attempt, request.user.profile)  # empty unless this exercise takes one
    if current is None:
        phase = "done"
    elif attempt.resting_until is not None:
        phase = "rest"
    elif weights and (not attempt.weight or "weight" in request.GET):
        phase = "weight"
    elif attempt.unit == "seconds":
        phase = "hold"
    else:
        phase = "set"
    steps = []
    for a in attempts:
        st = a.status
        steps.append("current" if a.pk == attempt.pk else ("done" if st not in ("pending", "partial") else "todo"))
    nxt = workouts.next_open_attempt(session, after=attempt) if phase == "done" else None
    if nxt is not None and nxt.pk == attempt.pk:
        nxt = None
    # A set skipped by mistake: do it now while the workout is open, or mark it done (also for a day after finishing).
    withdrawn = attempt.stop_reason == "withdrawn"
    open_now = session.finished_at is None
    skipped_elsewhere = next((a for a in attempts if a.pk != attempt.pk and a.stop_reason != "withdrawn"
                              and any(s.status == "skipped" for s in a.sets.all())), None) if open_now else None
    ctx = {
        "can_reopen": open_now and workouts.can_reopen(attempt, request.user.profile),
        "can_mark_done": not withdrawn and (open_now or timezone.now() - session.finished_at <= dt.timedelta(hours=24)),
        "skipped_elsewhere": skipped_elsewhere,
        "session": _session_ctx(session),
        "attempt": {"pk": attempt.pk, "index": attempts.index(next(a for a in attempts if a.pk == attempt.pk)) + 1,
                    "total": len(attempts), "steps": steps, "exercise": exercise_view(attempt.exercise, request.user),
                    "weight": attempt.weight, "can_change_weight": len(weights) > 1 and phase == "set"},
        "sets": [{"pk": s.pk, "number": s.number, "target": s.target, "actual": s.actual, "status": s.status, "unit": attempt.unit} for s in sets],
        "current_set": {"pk": current.pk, "number": current.number, "target": current.target,
                        "unit": "seconds" if attempt.unit == "seconds" else "reps"} if current else None,
        "next_set": {"number": current.number} if current else None,
        # Offline: after a set is queued on the phone, the form moves to the next pending set (never re-targets one).
        "pending_after": [{"pk": s.pk, "number": s.number} for s in sets if s.status == "pending" and current and s.pk != current.pk],
        "phase": phase,
        "save_state": "saved",
        "finished": session.finished_at is not None,
    }
    if phase == "rest":
        left = (attempt.resting_until - timezone.now()).total_seconds()
        ctx["rest"] = {"ends_at": attempt.resting_until, "seconds": attempt.rest_seconds, "display": fmt_seconds(max(0, left))}
    if phase == "weight":
        last = (SetResult.objects.filter(attempt__session__user=request.user, attempt__exercise=attempt.exercise, load__in=weights)
                .order_by("-logged_at").values_list("load", flat=True).first())
        ctx["weights"] = weights
        ctx["picked"] = attempt.weight if attempt.weight in weights else last or weights[0]
    if phase == "hold":
        ctx["hold"] = {"started_at": current.started_at}
    if nxt is not None:
        ctx["next_attempt"] = {"pk": nxt.pk, "exercise": {"name": nxt.exercise.name}, "summary": target_text(nxt)}
    return render(request, "project12/app/workout.html", ctx)


def _parse_actual(value):
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValueError("actual must be a whole number")


@require_POST
@app_view()
def log_set(request, pk):
    as_json = wants_json(request)
    client_id = request.POST.get("client_id", "")
    try:
        actual = _parse_actual(request.POST.get("actual"))
        result, _dup = workouts.log_set(request.user, pk, actual=actual, skipped=request.POST.get("status") == "skipped",
                                        client_id=client_id)
    except SetResult.DoesNotExist:
        if as_json:
            return JsonResponse({"saved": False, "error": "forbidden"}, status=403)
        raise Http404
    except workouts.Conflict as e:
        if as_json:
            return JsonResponse({"saved": False, "conflict": True, "error": str(e), "client_id": client_id,
                                 "recorded": e.recorded}, status=409)
        messages.error(request, f"{e} Nothing was changed.")
        return redirect("workouts:attempt", SetResult.objects.get(pk=pk).attempt_id)
    except workouts.Refused as e:
        if as_json:
            return JsonResponse({"saved": False, "conflict": True, "error": str(e), "client_id": client_id}, status=409)
        messages.error(request, str(e))
        return redirect("workouts:recap", SetResult.objects.get(pk=pk).attempt.session_id)
    except ValueError as e:
        if as_json:
            return JsonResponse({"saved": False, "error": str(e)}, status=400)
        return HttpResponseBadRequest("Enter a whole number.")
    # Only reached after the transaction committed.
    if as_json:
        return JsonResponse({"saved": True, "client_id": client_id})
    return redirect("workouts:attempt", SetResult.objects.get(pk=pk).attempt_id)


@require_POST
@app_view()
def choose_weight(request, pk):
    try:
        workouts.choose_weight(request.user, pk, request.POST.get("weight", ""))
    except SessionExercise.DoesNotExist:
        raise Http404
    except workouts.Refused as e:
        messages.error(request, str(e))
    return redirect("workouts:attempt", pk)


@require_POST
@app_view()
def start_hold(request, pk):
    try:
        s = workouts.start_hold(request.user, pk)
    except SetResult.DoesNotExist:
        raise Http404
    except workouts.Refused as e:
        messages.error(request, str(e))
        return redirect("today")
    return redirect("workouts:attempt", s.attempt_id)


@require_POST
@app_view()
def next_set(request, pk):
    try:
        a = workouts.next_set(request.user, pk)
    except SessionExercise.DoesNotExist:
        raise Http404
    except workouts.Refused as e:
        messages.error(request, str(e))
        return redirect("today")
    return redirect("workouts:attempt", a.pk)


@require_POST
@app_view()
def undo_set(request, pk):
    try:
        a = workouts.undo_last(request.user, pk)
    except SessionExercise.DoesNotExist:
        raise Http404
    except workouts.Refused:
        return redirect("today")
    return redirect("workouts:attempt", a.pk)


def _change_skipped(request, pk, change):
    s = get_object_or_404(SetResult, pk=pk, attempt__session__user=request.user)
    try:
        change(request.user, s.pk)
    except workouts.Refused as e:
        messages.error(request, str(e))
    return redirect("workouts:attempt", s.attempt_id)


@require_POST
@app_view()
def reopen_set(request, pk):
    return _change_skipped(request, pk, workouts.reopen_set)


@require_POST
@app_view()
def mark_done(request, pk):
    return _change_skipped(request, pk, workouts.mark_done)


SWAP_REASONS = SessionExercise.REASONS


@app_view()
def swap(request, pk):
    attempt = get_object_or_404(SessionExercise.objects.select_related("exercise", "session"), pk=pk, session__user=request.user)
    profile = request.user.profile
    if profile.paused_at:
        return redirect("workouts:recap", attempt.session_id)
    from . import safety
    alts = [link for link in attempt.exercise.approved_alternatives() if not safety.swap_error(attempt, link.alternative)
            if link.alternative.usable_with(profile.has_at(attempt.session.place)) and not (profile.gentle_start and link.alternative.overhead)]
    if request.method == "POST":
        chosen = next((link.alternative for link in alts if str(link.alternative.pk) == request.POST.get("alternative")), None)
        if chosen is None:
            return HttpResponseBadRequest("Choose an approved alternative.")
        reason = request.POST.get("reason", "")
        try:
            new = workouts.swap(request.user, attempt.pk, chosen, reason if reason in dict(SWAP_REASONS) else "")
        except workouts.Refused as e:
            messages.error(request, str(e))
            return redirect("workouts:attempt", attempt.pk)
        return redirect("workouts:attempt", new.pk)
    ctx = {"attempt": {"pk": attempt.pk, "exercise": {"name": attempt.exercise.name}},
           "alternatives": [{"pk": link.alternative.pk, "name": link.alternative.name, "note": link.note} for link in alts],
           "swap_reasons": SWAP_REASONS}
    return render(request, "project12/app/swap.html", ctx)


@require_POST
@app_view()
def stop(request, pk):
    session = get_object_or_404(ScheduledSession, pk=pk, user=request.user)
    current = None
    if request.POST.get("attempt"):
        current = SessionExercise.objects.filter(pk=request.POST["attempt"], session=session).first()
    try:
        outcome = workouts.stop(request.user, session.pk, request.POST.get("reason", ""), current)
    except workouts.Refused:
        return redirect("workouts:recap", session.pk)
    except ValueError:
        return HttpResponseBadRequest("Unknown reason.")
    if outcome == "today":
        return redirect("today")
    return redirect("workouts:recap", session.pk)


@app_view()
def recap(request, pk):
    session = get_object_or_404(ScheduledSession, pk=pk, user=request.user)
    profile = request.user.profile
    attempts = list(session.attempts.select_related("exercise", "substituted_from").prefetch_related("sets"))
    for a in attempts:
        a.results_display = results_display(a)
        a.weights_used = weights_used(a)
    complete = workouts.is_complete(session)
    duration = ""
    if session.started_at:
        end = session.finished_at or timezone.now()
        duration = f"{max(1, int((end - session.started_at).total_seconds() // 60))} min"
    show_support = False
    if session.status == "completed" and support_link():
        seen = profile.support_seen_at
        if seen is None or timezone.now() - seen > dt.timedelta(days=30):
            show_support = True
            profile.support_seen_at = timezone.now()
            profile.save(update_fields=["support_seen_at"])
    paused = bool(profile.paused_at)
    nxt = (workouts.next_open_attempt(session)
           if session.finished_at is None and session.status != "skipped" and not paused else None)
    ctx = {
        "session": {"pk": session.pk, "is_complete": complete, "done_count": sum(a.status not in ("pending",) for a in attempts),
                    "exercise_count": len(attempts), "duration_display": duration or "Not started", "week": session.week,
                    "day": session.day_number, "difficulty": session.difficulty, "discomfort": session.discomfort,
                    "note": session.note, "finished": session.finished_at is not None, "status": session.status,
                    "place": indoor.summary(session), "plan_paused": paused, "can_finish": session.finished_at is None and session.started_at is not None},
        "attempts": attempts, "save_state": "saved", "show_support": show_support,
        "difficulty_choices": ScheduledSession.DIFFICULTY, "discomfort_choices": ScheduledSession.DISCOMFORT,
        "next_attempt": {"pk": nxt.pk, "exercise": {"name": nxt.exercise.name}} if nxt else None,
    }
    return render(request, "project12/app/recap.html", ctx)


@require_POST
@app_view()
def finish(request, pk):
    get_object_or_404(ScheduledSession, pk=pk, user=request.user)
    try:
        workouts.finish(request.user, pk, request.POST.get("difficulty", ""), request.POST.get("discomfort", ""),
                        request.POST.get("note", ""))
    except workouts.Refused as e:
        messages.error(request, str(e))
    return redirect("today")


@app_view()
def edit_attempt(request, pk):
    attempt = get_object_or_404(SessionExercise.objects.select_related("exercise", "session"), pk=pk, session__user=request.user)
    fixable = ("completed", "partial") if attempt.stop_reason == "withdrawn" else ("completed", "partial", "skipped")
    sets = [s for s in attempt.sets.all() if s.status in fixable]
    for s in sets:
        s.field = f"set_{s.pk}"
        s.shown = s.target if s.status == "skipped" else s.actual
    error = ""
    if request.method == "POST":
        try:
            for s in sets:
                if s.status == "skipped" and f"did_{s.pk}" not in request.POST:
                    continue
                value = request.POST.get(f"set_{s.pk}")
                if value not in (None, "") and int(value) != s.actual:
                    workouts.edit_set(request.user, s.pk, int(value))
            return redirect("workouts:recap", attempt.session_id)
        except (ValueError, workouts.Refused) as e:
            error = str(e) if isinstance(e, workouts.Refused) else "Enter whole numbers."
    return render(request, "project12/app/edit_attempt.html", {"attempt": attempt, "sets": sets, "error": error})


# ---- can't train today ----------------------------------------------------------------------------------------------

CANT_REASONS = [("busy", "Busy"), ("tired", "Tired"), ("pain", "Pain"), ("unwell", "Unwell"), ("equipment", "Equipment"), ("other", "Other")]
CANT_OPTIONS = [("postpone", "Postpone", "Move this and later sessions along. Rest days stay where they are."),
                ("skip", "Skip it", "Keep it as missed and carry on with the plan."),
                ("shorter", "Shorter session", "One set of each exercise today.")]
CONFIRM_LABELS = {"postpone": "Postpone", "skip": "Skip this session", "shorter": "Use the shorter session"}


@app_view()
def cant_train(request, pk):
    session = get_object_or_404(ScheduledSession, pk=pk, user=request.user)
    reason = request.POST.get("reason", "") if request.method == "POST" else ""
    action = request.POST.get("action", "postpone") if request.method == "POST" else "postpone"
    if reason not in dict(CANT_REASONS):
        reason = ""
    if action not in CONFIRM_LABELS:
        action = "postpone"
    if action == "shorter" and session.started_at:
        action = "postpone"
    editable = session.status == "planned" and not session.started_at
    ctx = {"day": {"pk": session.pk}, "reasons": CANT_REASONS, "options": CANT_OPTIONS,
           "form": {"reason": {"value": reason}, "action": {"value": action}}, "confirm_label": CONFIRM_LABELS[action]}
    if reason in ("pain", "unwell"):
        ctx["confirm_label"] = "Pause my plan"
    if request.method == "POST" and request.POST.get("confirm"):
        if reason in ("pain", "unwell"):
            planner.pause(request.user, reason, session if editable else None)
        elif editable:
            {"postpone": planner.postpone, "skip": lambda s: planner.skip(s, reason or "other"), "shorter": planner.shorten}[action](session)
        return redirect("today")
    if request.method == "POST" and editable and reason not in ("pain", "unwell"):
        ctx["preview_days"] = planner.preview(session, action)
    if not editable and reason not in ("pain", "unwell"):
        ctx["locked"] = True
    ctx["can_switch"] = editable and session.kind == "strength"
    return render(request, "project12/app/cant_train.html", ctx)


@app_view()
def indoor_view(request, pk):
    """Preview and use an indoor or bodyweight-only alternative for one session, or go back to the planned one (#44)."""
    session = get_object_or_404(ScheduledSession.objects.select_related("plan_version"), pk=pk, user=request.user)
    profile = request.user.profile
    back = "today" if session.date <= profile.today() else "plan"
    if request.method == "POST":
        place = request.POST.get("place", "")
        try:
            indoor.switch(request.user, pk, place, request.POST.get("seen", ""))
        except workouts.Refused as e:
            messages.error(request, str(e))
            again = ScheduledSession.objects.filter(pk=pk, user=request.user).exists() and place in indoor.PLACES
            return redirect(f"{reverse('schedule:indoor', args=[pk])}?place={place}" if again else "today")
        messages.info(request, "Switched for this session only. Your plan hasn't changed." if place else "Back to the planned session.")
        return redirect(back)
    why = indoor.refusal(session, profile)
    if why:
        messages.error(request, why)
        return redirect(back)
    place = request.GET.get("place", "")
    if place not in indoor.PLACES:
        place = session.place or ("bodyweight" if profile.indoor_equipment is None else "indoor")
    ctx = {"session": session, "back": reverse(back), "place": place, "missing_list": profile.indoor_equipment is None,
           "places": [("indoor", "My indoor equipment"), ("bodyweight", "Bodyweight only")]}
    try:
        ctx["new"] = indoor.build(session, profile, place)
    except workouts.Refused as e:
        ctx["problem"], ctx["can_move"] = str(e), place != "indoor" or profile.indoor_equipment is not None
    return render(request, "project12/app/indoor.html", ctx)


@require_POST
@app_view()
def resume_plan(request):
    profile = request.user.profile
    if profile.paused_at:
        reduced = request.POST.get("reduced") == "1"
        planner.resume(request.user, reduced=reduced)
    return redirect("today")


# ---- plan, history, progress ------------------------------------------------------------------------------------------

def calendar_days(user, start, end):
    """The training side of each day from start up to end: one dict per day, as the Plan calendar shows it."""
    profile = user.profile
    today_d = profile.today()
    by_date = {s.date: s for s in ScheduledSession.objects.filter(user=user, date__gte=start, date__lt=end)}
    moved = {s.original_date: s for s in ScheduledSession.objects.filter(user=user, original_date__gte=start, original_date__lt=end)}
    days = []
    for i in range((end - start).days):
        d = start + dt.timedelta(days=i)
        s = by_date.get(d)
        if s is not None:
            status = calendar_status(s, today_d)
            label = calendar_label(status, s, profile)
            url = reverse("workouts:recap", args=[s.pk]) if (s.started_at or s.status == "skipped" or d < today_d) else (
                reverse("today") if d == today_d else
                reverse("schedule:indoor", args=[s.pk]) if s.kind == "strength" else f"#d{s.pk}")
            days.append({"date": d, "kind_label": s.get_kind_display() + (f" · {s.get_place_display()}" if s.place else ""), "status": status,
                         "status_label": label, "is_today": d == today_d, "url": url, "session": s})
        elif d in moved:
            days.append({"date": d, "kind_label": moved[d].get_kind_display(), "status": "postponed", "status_label": "Postponed",
                         "is_today": d == today_d, "url": "#"})
        else:
            days.append({"date": d, "kind_label": "Rest" if planner.slot_kind(profile, d) == "rest" else "Free",
                         "status": "rest", "status_label": "Rest", "is_today": d == today_d, "url": "#"})
    return days


@app_view()
def plan(request):
    user = request.user
    profile = user.profile
    today_d = profile.today()
    planner.ensure_horizon(user)
    start = today_d - dt.timedelta(days=today_d.weekday() + 7)
    end = start + dt.timedelta(days=35)
    all_days = calendar_days(user, start, end)
    notes = wellness.calendar_notes(user, start, end - dt.timedelta(days=1))
    if notes is not None:  # an optional module is on: a day opens with everything planned on it
        for d in all_days:
            d["note"] = notes.get(d["date"], "")
            d["url"] = reverse("wellness:day", args=[d["date"].isoformat()])
    weeks = []
    for w in range(5):
        label = "This week" if start + dt.timedelta(days=w * 7) <= today_d < start + dt.timedelta(days=w * 7 + 7) else \
            f"Week of {(start + dt.timedelta(days=w * 7)).strftime('%-d %b')}"
        weeks.append({"label": label, "days": all_days[w * 7:w * 7 + 7]})
    version = planner.latest_version(user)
    n = engine.meta_of(version.template, version.stage)["stage"] if version else 1
    stage = catalog.STAGES[n - 1]
    today_s = next((d.get("session") for d in all_days if d["is_today"]), None)
    sugg = adjust.suggestions(user)
    for sg in sugg:
        if sg["kind"] != "restart":
            sg["before"], sg["after"] = adjust.preview(user, sg)
    status = engine.stage_status(user, today_d) if version else None
    if status:
        if status["decision"] in ("top", "not_yet") and any(x["kind"] in ("progress", "reduce", "variant", "load") for x in sugg):
            status["decision"] = "adjust"
        status["decision_label"] = engine.DECISION_LABELS[status["decision"]]
        for c in status["checks"]:
            c["status_label"] = {"met": "Met", "blocked": "Blocked", "missing": "Missing"}.get(c["status"], "Not yet")
    ctx = {"weeks": weeks, "today_pk": today_s.pk if today_s and today_s.status == "planned" else None,
           "plan": {"stage_label": f"Stage {stage['n']} · {stage['name']}",
                    "summary": f"{len(profile.strength_day_list)} strength days · {profile.session_minutes} min · plan v{version.number if version else 1}",
                    "paused": bool(profile.paused_at)},
           "suggestions": sugg, "stage": status, "why": engine.rationale(version.template) if version else []}
    own = engine.own_program(version.template) if version else None
    if own:
        ctx["plan"]["stage_label"] = f"{own['name']} · Stage {own['stage']} of {own['of']}, {own['stage_name']}"
    ctx["ai_proposals"] = coach_hooks.plan_proposals(request.user)
    ctx["tiles"] = [{"tile": "Your whole year", "icon": "calendar", "url": reverse("year")}]
    if own or programs.released():
        ctx["tiles"].append({"tile": "Your program" if own else "Build your own program", "icon": "clipboard", "url": reverse("own_program")})
    ctx["tiles"] += wellness.links(user)
    return render(request, "project12/app/plan.html", ctx)


@app_view()
def year_ahead(request):
    return render(request, "project12/app/year.html", {"year": year.outlook(request.user), "paused": bool(request.user.profile.paused_at)})


@require_POST
@app_view()
def plan_adjust(request):
    try:
        adjust.decide(request.user, request.POST.get("key", ""), accept=request.POST.get("decision") == "accept")
    except adjust.Stale as e:
        messages.error(request, str(e))
    else:
        messages.info(request, "Plan updated from today. Past sessions are unchanged." if request.POST.get("decision") == "accept"
                      else "Kept your plan as it is.")
    return redirect("plan")


HISTORY_FILTERS = [("completed", "Done"), ("partial", "Partial"), ("skipped", "Skipped")]


@app_view()
def history(request):
    user = request.user
    profile = user.profile
    today_d = profile.today()
    qs = ScheduledSession.objects.filter(user=user, date__lte=today_d).exclude(status="planned", date=today_d)
    current = request.GET.get("status", "")
    if current in dict(HISTORY_FILTERS):
        qs = qs.filter(status=current) if current != "skipped" else qs.filter(status__in=["skipped", "planned"])
    else:
        current = ""
    before = _date(request.GET.get("before"))
    if before:
        qs = qs.filter(date__lt=before)
    rows = list(qs.order_by("-date")[:40])
    groups = {}
    for s in rows:
        status = calendar_status(s, today_d)
        sets = SetResult.objects.filter(attempt__session=s)
        logged = sets.exclude(status="pending").count()
        meta = f"{s.get_kind_display()} · {logged} of {sets.count()} sets logged" if s.started_at else ("Not started" if s.status_reason in ("", "paused", "missed") else s.status_reason).capitalize()
        groups.setdefault(s.date.strftime("%B %Y"), []).append({
            "pk": s.pk, "dow": s.date.strftime("%a"), "day": s.date.day, "title": s.title,
            "meta": f"{s.get_place_display()} · {meta}" if s.place else meta,
            "status": status, "status_label": calendar_label(status, s, profile)})
    older = None
    if len(rows) == 40:
        older = f"{reverse('history')}?before={rows[-1].date.isoformat()}" + (f"&status={current}" if current else "")
    return render(request, "project12/app/history.html", {
        "groups": [{"title": k, "sessions": v} for k, v in groups.items()], "filters": HISTORY_FILTERS,
        "current_filter": current, "older_url": older})


@app_view()
def progress(request):
    user = request.user
    profile = user.profile
    today_d = profile.today()
    finished = ScheduledSession.objects.filter(user=user, status__in=["completed", "partial"])
    tests = list(PullupTest.objects.filter(user=user))
    has_data = finished.exists() or len(tests) > 1
    ctx = {"has_data": has_data, "test_value": tests[-1].count if tests else 0}
    if has_data:
        target = max(1, profile.goal_pullups)
        last = tests[-1].count if tests else 0
        first = tests[0].count if tests else 0
        delta = last - first
        ctx["goal"] = {"last_test": last, "target": target, "delta_text": f"+{delta} since start" if delta > 0 else "",
                       "next_test_text": "Test when you feel recovered, not on a schedule." +
                       (f" Check-in date: {profile.target_date.strftime('%-d %b %Y')}." if profile.target_date else "")}
        ctx["goal_ticks"] = [i < last for i in range(min(target, 30))]
        top = max([target] + [t.count for t in tests])
        n = len(tests)
        pts = []
        for i, t in enumerate(tests):
            x = 44 + (272 * i / (n - 1) if n > 1 else 136)
            y = 170 - t.count / top * 150
            pts.append({"date_label": t.date.strftime("%-d %b %Y"), "short_label": t.date.strftime("%b"), "value": t.count,
                        "x": round(x, 1), "y": round(y, 1)})
        ctx["tests"] = pts
        ctx["tests_points"] = " ".join(f"{p['x']},{p['y']}" for p in pts)
        week0 = today_d - dt.timedelta(days=today_d.weekday())
        weeks = []
        for w in range(7, -1, -1):
            ws = week0 - dt.timedelta(days=7 * w)
            wk = finished.filter(date__gte=ws, date__lt=ws + dt.timedelta(days=7))
            weeks.append({"label": ws.strftime("%-d %b"), "completed": wk.filter(status="completed").count(),
                          "partial": wk.filter(status="partial").count()})
        planned_per_week = 7 - 1
        scale = max([planned_per_week] + [w["completed"] + w["partial"] for w in weeks])
        for w in weeks:
            w["done_pct"] = round(w["completed"] / scale * 100)
            w["part_pct"] = round((w["completed"] + w["partial"]) / scale * 100)
        ctx["weeks"] = weeks
        ctx["plan_pct"] = round(planned_per_week / scale * 100)
        sets_logged = SetResult.objects.filter(attempt__session__user=user, status__in=["completed", "partial"])
        this_week = ScheduledSession.objects.filter(user=user, date__gte=week0, date__lt=week0 + dt.timedelta(days=7))
        ctx["stats"] = [("Sessions", finished.count(), "completed or partial"),
                        ("This week", this_week.filter(status__in=["completed", "partial"]).count(), f"of {this_week.count()} planned"),
                        ("Sets logged", sets_logged.count(), "all time")]
        best = []
        # pulling done in an indoor alternative is not a pull-up result (#44)
        sets_logged = sets_logged.exclude(attempt__exercise__pattern=engine.PULL, attempt__session__in=finished.exclude(place=""))
        for ex in Exercise.every.filter(unit="reps", takes=[], pk__in=sets_logged.values("attempt__exercise")).exclude(slug__in=catalog.LOADED):
            ex_sets = sets_logged.filter(attempt__exercise=ex).order_by("logged_at")
            firsts = ex_sets[:1]
            top_set = ex_sets.order_by("-actual").first()
            if top_set and firsts:
                best.append({"name": ex.name, "was": f"first {firsts[0].actual}", "now": top_set.actual})
        ctx["best_sets"] = best[:6]
    ctx["journey"] = _journey(request.user)
    ctx["own_program"] = profile.training_focus == "program"  # its goal isn't a number of pull-ups
    ctx["ai_links"] = coach_hooks.progress_links(request.user)
    ctx["measurements_on"] = "measurements" in wellness.enabled(user)
    ctx["photos_on"] = "photos" in wellness.enabled(user)
    return render(request, "project12/app/progress.html", ctx)


def _journey(user):
    """Stage and goal over time, from plan versions: one row per change, newest first."""
    out, prev = [], None
    for v in PlanVersion.objects.filter(user=user).order_by("number"):
        m = engine.meta_of(v.template, v.stage)
        own = engine.own_program(v.template)
        if own:
            if (own["id"], own["stage"]) != prev:
                out.append({"date": max(v.effective_date, dt.date.fromisoformat(own["starts"])), "stage": own["stage"],
                            "name": f"{own['stage_name']} ({own['name']})", "source": v.get_source_display()})
                prev = (own["id"], own["stage"])
            continue
        goal = (m.get("inputs") or {}).get("goal")
        key = (m["stage"], m["mode"], goal)
        if key != prev:
            out.append({"date": v.effective_date, "stage": m["stage"], "name": stages.stage(m["stage"])["name"],
                        "maintain": m["mode"] == "maintain", "goal": goal, "source": v.get_source_display()})
            prev = key
    return out[::-1]


@require_POST
@app_view()
def log_test(request):
    count = _int(request.POST.get("count"), None, 0, 99)
    if count is None:
        return HttpResponseBadRequest("Enter a whole number.")
    PullupTest.objects.create(user=request.user, date=request.user.profile.today(), count=count)
    return redirect("progress")


# ---- videos and support -------------------------------------------------------------------------------------------------

@require_POST
@app_view()
def video_skip(request, pk):
    exercise = get_object_or_404(Exercise, pk=pk)
    approved = ExerciseVideo.objects.filter(exercise=exercise, review_state="approved", available=True)
    chosen = approved.filter(provider_id=request.POST.get("chosen", "")).first()
    if chosen is None:
        return HttpResponse(status=400)
    approved.filter(provider_id=request.POST.get("skipped", "")).update(skip_count=F("skip_count") + 1)
    UserVideoChoice.objects.update_or_create(user=request.user, exercise=exercise, defaults={"video": chosen})
    return HttpResponse(status=204)


@require_POST
@app_view()
def video_report(request, pk):
    """Report an approved video as unsuitable. Only admins act on it; nothing changes for others automatically."""
    exercise = get_object_or_404(Exercise, pk=pk)
    video = ExerciseVideo.objects.filter(exercise=exercise, review_state="approved",
                                         provider_id=request.POST.get("video", "")).first()
    if video is None:
        return HttpResponse(status=400)
    reason = request.POST.get("reason", "other")
    VideoReport.objects.get_or_create(user=request.user, video=video,
                                      defaults={"reason": reason if reason in dict(VideoReport.REASONS) else "other"})
    if wants_json(request):
        return JsonResponse({"reported": True})
    messages.info(request, "Thanks. We'll review that video.")
    return redirect(request.POST.get("next") if url_has_allowed_host_and_scheme(request.POST.get("next"), {request.get_host()}) else "today")


@require_POST
@app_view()
def support_dismiss(request):
    profile = request.user.profile
    profile.support_seen_at = timezone.now()
    profile.save(update_fields=["support_seen_at"])
    back = request.META.get("HTTP_REFERER", "")
    if url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return redirect(back)
    return redirect("today")
