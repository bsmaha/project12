import datetime as dt

from django.contrib import messages
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from django.http import HttpResponseForbidden

from accounts.models import EQUIPMENT_CHOICES, EQUIPMENT_LABELS, WEEKDAY_CODES, WEEKDAYS

from community import services as community
from wellness import services as wellness
from wellness.modules import BY_CODE

from . import engine, indoor, loads, planner, programs, stages
from .views import (MINUTE_CHOICES, SAFETY_QUESTIONS, _date, _days_label, _int, app_view, read_safety,
                    rules_out_overhead)

TIME_CHOICES = [(f"{h:02d}:{m:02d}", f"{h:02d}:{m:02d}") for h in range(5, 22) for m in (0, 30)]


class Bound(dict):
    """Minimal stand-in for a bound form: templates read form.<field>.value and form.<field>.errors."""

    def __init__(self, **values):
        super().__init__({k: {"value": v, "errors": []} for k, v in values.items()})
        self.non_field_errors = []

    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError as e:
            raise AttributeError(name) from e


@app_view()
def profile(request):
    user = request.user
    p = user.profile
    goal = f"{p.goal_pullups} strict pull-ups" + (f" · check in {p.target_date.strftime('%-d %b %Y')}" if p.target_date else "")
    eq = ", ".join(EQUIPMENT_LABELS[c] for c in p.equipment if c in EQUIPMENT_LABELS) or "Floor, wall and countertop"
    own = programs.current(user)
    groups = [
        {"title": "Goal", "rows": ([{"label": "Your program", "value": own.data["name"], "url": reverse("own_program")}] if own else []) + [{"label": "Pull-up goal", "value": goal, "url": reverse("settings_goal")}]},
        {"title": "Training", "rows": [
            {"label": "Days and session length", "value": f"{_days_label(p.strength_day_list)} · {p.session_minutes} min",
             "url": reverse("settings_schedule")},
            {"label": "Equipment", "value": eq, "url": reverse("settings_equipment")},
            {"label": "Indoor equipment", "value": _indoor_note(p), "url": reverse("settings_indoor")},
            {"label": "Safety answers", "value": "No hanging or overhead pulling for now" if p.gentle_start else "Nothing ruled out",
             "url": reverse("settings_safety")}]},
        {"title": "Reminders", "rows": [{"label": "Email reminder",
                                         "value": f"On · {p.reminder_time.strftime('%H:%M')}"
                                         if p.reminder_enabled or wellness.reminder_modules(user) else "Off",
                                         "url": reverse("settings_reminders")}]},
        {"title": "Your data", "rows": [{"label": "Export and import", "value": "JSON or CSV, plan revisions", "url": reverse("data:home")},
                                        {"label": "Delete account", "value": "", "url": reverse("delete_account"), "danger": True}]},
    ]
    on = [BY_CODE[c].label for c in wellness.enabled(user)]
    groups.insert(3, {"title": "Optional features", "rows": [
        {"label": "Nutrition, supplements, measurements and more", "value": ", ".join(on) or "Off", "url": reverse("settings_features")}, *wellness.links(user)]})
    if own:
        groups[1]["rows"].append({"label": "Weights", "url": reverse("settings_full_body"), "value": _gear_note(p.strength_gear)[3:] or "None listed"})
    elif "strength" in wellness.enabled(user):
        groups[1]["rows"].append({"label": "Full-body training", "url": reverse("settings_full_body"),
                                  "value": ("On" if p.full_body else "Chosen, not available yet" if p.training_focus == "full_body"
                                            else "Off: pull-up plan only") + _gear_note(p.strength_gear)})
    from coach.hooks import profile_group
    groups.insert(4, profile_group(user))  # between Optional features and Your data
    if place := community.link(request):
        value = "Not joined" if not place["joined"] else f"{place['unseen']} new" if place["unseen"] else "Joined"
        groups.insert(4, {"title": "Community", "rows": [{"label": place["label"], "value": value, "url": reverse("community:index")}]})
    return render(request, "project12/app/profile.html", {"settings_groups": groups})


def _indoor_note(p):
    if p.indoor_equipment is None:
        return "Not set up"
    names = [EQUIPMENT_LABELS[c] for c in p.indoor_equipment if c in EQUIPMENT_LABELS]
    if p.indoor_weights and indoor.may_use_weights(p):
        names.append("Listed weights")
    return ", ".join(names) or "Floor, wall and countertop"


def _gear_note(gear):
    n = sum(len((gear or {}).get(k) or []) for k in loads.KINDS)
    return f" · {n} {'weight' if n == 1 else 'weights'} listed" if n else ""


# ---- plan-affecting settings: preview first, apply only on approval (#12) -------------------------------------------

PENDING = "p12_pending_settings"
PLAN_FIELDS = {"goal_pullups", "target_date", "strength_days", "session_minutes", "equipment", "training_focus", "strength_gear",
               "safety_answers", "gentle_start"}


def propose(request, changes, reason, force=False, note=""):
    """Hold the changed settings in the session and show what they would do to the plan. Nothing is saved yet."""
    p = request.user.profile
    current = {"goal_pullups": p.goal_pullups, "target_date": p.target_date.isoformat() if p.target_date else None,
               "strength_days": p.strength_days, "session_minutes": p.session_minutes, "equipment": sorted(p.equipment or []),
               "training_focus": p.training_focus, "strength_gear": p.strength_gear or {},
               "safety_answers": p.safety_answers or {}, "gentle_start": p.gentle_start}
    changes = {k: v for k, v in changes.items() if k in PLAN_FIELDS and current.get(k) != v}
    if not changes and not force:
        return redirect("profile")
    request.session[PENDING] = {"changes": changes, "reason": reason, "base": planner.latest_version(request.user).number,
                                "gear": p.strength_gear or {}, "answers": p.safety_answers or {}, "note": note}
    return redirect("settings_review")


def _apply_to(profile, changes):
    for k, v in changes.items():
        setattr(profile, k, dt.date.fromisoformat(v) if k == "target_date" and v else v)


@app_view()
def review(request):
    """Before/after for a pending settings change. Apply saves the settings and replaces future, unstarted sessions;
    Keep my plan discards the change."""
    pending = request.session.get(PENDING)
    if not pending:
        return redirect("profile")
    user = request.user
    latest = planner.latest_version(user)
    preview_profile = type(user.profile).objects.get(pk=user.profile.pk)
    _apply_to(preview_profile, pending["changes"])
    after = planner.rebuilt_template(user, profile=preview_profile)
    before_rows, after_rows = engine.describe(latest.template), engine.describe(after)
    return render(request, "project12/app/settings/review.html", {
        "reason": pending["reason"], "note": pending.get("note", ""), "before": before_rows, "after": after_rows, "unchanged": before_rows == after_rows,
        "why": engine.rationale(after), "stale": latest.number != pending["base"]})


@require_POST
@app_view()
def review_decide(request):
    pending = request.session.pop(PENDING, None)
    if not pending or request.POST.get("decision") != "apply":
        messages.info(request, "Kept your plan and settings as they were.")
        return redirect("profile")
    user = request.user
    try:
        version = planner.apply_settings(user, pending["changes"], pending["base"], pending["reason"],
                                         pending.get("gear"), pending.get("answers"))
    except planner.Refused as e:
        messages.error(request, str(e))
        return redirect("profile")
    if version is None:
        messages.info(request, "Saved. Your plan stays as it is.")
        return redirect("profile")
    messages.info(request, "Saved. Your plan is updated from today; past sessions are unchanged.")
    return redirect("plan")


@app_view()
def goal(request):
    p = request.user.profile
    if request.method == "POST":
        d = _date(request.POST.get("target_date"))
        return propose(request, {"goal_pullups": _int(request.POST.get("goal_pullups"), p.goal_pullups, 1, 99),
                                  "target_date": d.isoformat() if d else None}, "Goal changed")
    return render(request, "project12/app/settings/goal.html", {"form": Bound(goal_pullups=p.goal_pullups, target_date=p.target_date)})


@app_view()
def equipment(request):
    p = request.user.profile
    if request.method == "POST":
        selected = sorted(c for c, _ in EQUIPMENT_CHOICES if c in request.POST.getlist("equipment"))
        return propose(request, {"equipment": selected}, "Equipment changed")
    return render(request, "project12/app/settings/equipment.html", {
        "form": Bound(), "equipment_choices": EQUIPMENT_CHOICES, "selected": p.equipment, "no_high_bar": "high_bar" not in p.equipment})


@app_view()
def indoor_equipment(request):
    """What the member has indoors, for alternatives to single sessions (#44). Saved at once: the plan doesn't use it."""
    p = request.user.profile
    ask_weights = indoor.may_use_weights(p)
    session = request.GET.get("session", "")
    if request.method == "POST":
        codes = [c for c, _ in EQUIPMENT_CHOICES if c in request.POST.getlist("equipment")]
        back = indoor.save_equipment(request.user, codes, bool(request.POST.get("weights")) if ask_weights else p.indoor_weights)
        messages.info(request, "Saved. Your plan stays as it is." + (
            f" {back} indoor session{'s' if back > 1 else ''} had nothing left to do, so the planned version is back." if back else ""))
        if session.isdigit():
            return redirect(f"{reverse('schedule:indoor', args=[int(session)])}?place=indoor")
        return redirect("profile")
    return render(request, "project12/app/settings/indoor.html", {
        "form": Bound(), "equipment_choices": EQUIPMENT_CHOICES, "selected": p.indoor_equipment or [],
        "ask_weights": ask_weights, "weights": p.indoor_weights})


FOCUS_OPTIONS = [("pullups", "Pull-ups only", "The original plan."),
                 ("full_body", "Pull-ups and full body", "The same pull-up stages, plus squats, hinges, presses, rows and core.")]


@app_view()
def full_body(request):
    p = request.user.profile
    if "strength" not in wellness.enabled(request.user) and p.training_focus != "program":
        return HttpResponseForbidden("That feature is off. Turn it on in Profile, under Optional features.", content_type="text/plain")
    own = p.training_focus == "program"
    gear = p.strength_gear or {}
    form = Bound(focus="full_body" if request.GET.get("focus") == "full_body" else p.training_focus, unit=gear.get("unit", "kg"), bench=bool(gear.get("bench")),
                 **{k: loads.show(gear.get(k)) for k in loads.KINDS})
    if request.method == "POST":
        unit = request.POST.get("unit") if request.POST.get("unit") in loads.UNITS else "kg"
        focus = p.training_focus if own else "full_body" if request.POST.get("focus") == "full_body" else "pullups"
        form = Bound(focus=focus, unit=unit, bench=bool(request.POST.get("bench")),
                     **{k: request.POST.get(k, "")[:200] for k in loads.KINDS})
        new, ok = {"unit": unit, "bench": form["bench"]["value"]}, True
        for k in loads.KINDS:
            try:
                new[k] = loads.parse(form[k]["value"], unit)
            except ValueError as e:
                form[k]["errors"], ok = [str(e)], False
        if ok:
            # chosen while it wasn't released: saving the same choice again is how it reaches the plan
            waiting = focus == p.training_focus == "full_body" and p.full_body != planner.is_full_body(planner.latest_version(request.user))
            return propose(request, {"training_focus": focus, "strength_gear": new if loads.count(new) else {}},
                            "Weights changed" if own else "Full-body training changed", force=waiting)
    return render(request, "project12/app/settings/full_body.html", {
        "form": form, "own": own, "focus_choices": FOCUS_OPTIONS, "units": loads.UNITS, "released": stages.full_body_released()})


@app_view()
def safety_answers(request):
    """The onboarding safety questions, to answer again. Only a change to what the plan rules out goes through the
    preview; any other change is just saved."""
    p = request.user.profile
    answers, error = p.safety_answers or {}, ""
    if request.method == "POST":
        answers = read_safety(request.POST)
        ruled_out = rules_out_overhead(answers)
        if not ruled_out and len(answers) < len(SAFETY_QUESTIONS):
            error = "Answer all three questions, so your plan never opens hanging or overhead work by accident."
        elif ruled_out == p.gentle_start:
            # filter: a plan-changing answer applied at the same moment in another tab is not half overwritten
            saved = type(p).objects.filter(pk=p.pk, gentle_start=ruled_out).update(safety_answers=answers)
            messages.info(request, "Saved. Your plan stays as it is." if saved else "Your answers changed in the meantime. Nothing was saved; try again.")
            return redirect("profile")
        else:
            return propose(request, {"safety_answers": answers, "gentle_start": ruled_out}, "Safety answers changed", note=(
                "Hanging and overhead pulling are left out from now on, also from a workout you already started, "
                "and so are the stages that need them. Sets you logged stay." if ruled_out else
                "Hanging and overhead pulling are possible again. You keep your current stage, and later stages open when your results are ready."))
    return render(request, "project12/app/settings/safety.html", {
        "questions": [(code, text, choices, answers.get(code)) for code, text, choices in SAFETY_QUESTIONS],
        "ruled_out": p.gentle_start, "error": error})


@app_view()
def schedule_settings(request):
    p = request.user.profile
    if p.training_focus == "program":
        messages.info(request, "Your own program sets your training days and length. Load a new version to change them, or go back to the Project12 plan.")
        return redirect("own_program")
    form = Bound(strength_days=p.strength_day_list, session_minutes=p.session_minutes)
    if request.method == "POST":
        days = [d for d in WEEKDAY_CODES if d in request.POST.getlist("strength_days")]
        minutes = _int(request.POST.get("session_minutes"), p.session_minutes, 10, 20)
        if minutes not in (10, 15, 20):
            minutes = 15
        form = Bound(strength_days=days, session_minutes=minutes)
        if not stages.MIN_DAYS <= len(days) <= stages.MAX_DAYS:
            form.non_field_errors = ["Pick 2 or 3 strength days."]
        elif planner.back_to_back(days):
            form.non_field_errors = ["Two strength days in a row. Leave a day between them."]
        else:
            return propose(request, {"strength_days": ",".join(days), "session_minutes": minutes},
                            "Training days or session length changed")
    return render(request, "project12/app/settings/schedule.html", {
        "form": form, "weekdays": WEEKDAYS, "minute_choices": MINUTE_CHOICES})


@app_view()
def reminders(request):
    p = request.user.profile
    if request.method == "POST":
        p.reminder_enabled = bool(request.POST.get("email_enabled"))
        value = request.POST.get("send_time", "")
        if value in dict(TIME_CHOICES):
            p.reminder_time = dt.time.fromisoformat(value)
        p.save(update_fields=["reminder_enabled", "reminder_time"])
        wellness.set_reminders(request.user, request.POST.getlist("modules"))
        return redirect("profile")
    chosen = wellness.reminder_modules(request.user)
    return render(request, "project12/app/settings/reminders.html", {
        "modules": [{"code": c, "label": BY_CODE[c].label, "on": c in chosen} for c in wellness.remindable(request.user)],
        "form": Bound(email_enabled=p.reminder_enabled, send_time=p.reminder_time.strftime("%H:%M")), "time_choices": TIME_CHOICES})
