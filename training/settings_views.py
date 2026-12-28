import datetime as dt

from django.contrib import messages
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from accounts.models import EQUIPMENT_CHOICES, EQUIPMENT_LABELS, WEEKDAY_CODES, WEEKDAYS

from wellness import services as wellness
from wellness.modules import BY_CODE

from . import engine, planner, stages
from .views import MINUTE_CHOICES, _date, _days_label, _int, app_view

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
    groups = [
        {"title": "Goal", "rows": [{"label": "Pull-up goal", "value": goal, "url": reverse("settings_goal")}]},
        {"title": "Training", "rows": [
            {"label": "Days and session length", "value": f"{_days_label(p.strength_day_list)} · {p.session_minutes} min",
             "url": reverse("settings_schedule")},
            {"label": "Equipment", "value": eq, "url": reverse("settings_equipment")}]},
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
    from coach.hooks import profile_group
    groups.insert(4, profile_group(user))  # between Optional features and Your data
    return render(request, "project12/app/profile.html", {"settings_groups": groups})


# ---- plan-affecting settings: preview first, apply only on approval (#12) -------------------------------------------

PENDING = "p12_pending_settings"
PLAN_FIELDS = {"goal_pullups", "target_date", "strength_days", "session_minutes", "equipment"}


def _propose(request, changes, reason):
    """Hold the changed settings in the session and show what they would do to the plan. Nothing is saved yet."""
    p = request.user.profile
    current = {"goal_pullups": p.goal_pullups, "target_date": p.target_date.isoformat() if p.target_date else None,
               "strength_days": p.strength_days, "session_minutes": p.session_minutes, "equipment": sorted(p.equipment or [])}
    changes = {k: v for k, v in changes.items() if k in PLAN_FIELDS and current.get(k) != v}
    if not changes:
        return redirect("profile")
    request.session[PENDING] = {"changes": changes, "reason": reason, "base": planner.latest_version(request.user).number}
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
        "reason": pending["reason"], "before": before_rows, "after": after_rows, "unchanged": before_rows == after_rows,
        "why": engine.rationale(after), "stale": latest.number != pending["base"]})


@require_POST
@app_view()
def review_decide(request):
    pending = request.session.pop(PENDING, None)
    if not pending or request.POST.get("decision") != "apply":
        messages.info(request, "Kept your plan and settings as they were.")
        return redirect("profile")
    user = request.user
    with transaction.atomic():
        profile = type(user.profile).objects.select_for_update().get(pk=user.profile.pk)
        if planner.latest_version(user).number != pending["base"]:
            messages.info(request, "Your plan changed since this preview. Nothing was changed; try again.")
            return redirect("profile")
        _apply_to(profile, pending["changes"])
        profile.save()
        user.profile = profile
        planner.revise_from_settings(user, pending["reason"])
    messages.info(request, "Saved. Your plan is updated from today; past sessions are unchanged.")
    return redirect("plan")


@app_view()
def goal(request):
    p = request.user.profile
    if request.method == "POST":
        d = _date(request.POST.get("target_date"))
        return _propose(request, {"goal_pullups": _int(request.POST.get("goal_pullups"), p.goal_pullups, 1, 99),
                                  "target_date": d.isoformat() if d else None}, "Goal changed")
    return render(request, "project12/app/settings/goal.html", {"form": Bound(goal_pullups=p.goal_pullups, target_date=p.target_date)})


@app_view()
def equipment(request):
    p = request.user.profile
    if request.method == "POST":
        selected = sorted(c for c, _ in EQUIPMENT_CHOICES if c in request.POST.getlist("equipment"))
        return _propose(request, {"equipment": selected}, "Equipment changed")
    return render(request, "project12/app/settings/equipment.html", {
        "form": Bound(), "equipment_choices": EQUIPMENT_CHOICES, "selected": p.equipment, "no_high_bar": "high_bar" not in p.equipment})


@app_view()
def schedule_settings(request):
    p = request.user.profile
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
            return _propose(request, {"strength_days": ",".join(days), "session_minutes": minutes},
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
        "modules": [{"code": c, "label": BY_CODE[c].label, "on": c in chosen} for c in wellness.day_modules(request.user)],
        "form": Bound(email_enabled=p.reminder_enabled, send_time=p.reminder_time.strftime("%H:%M")), "time_choices": TIME_CHOICES})
