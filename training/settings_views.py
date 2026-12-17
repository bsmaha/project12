import datetime as dt

from django.conf import settings

from django.shortcuts import redirect, render
from django.urls import reverse

from accounts.models import EQUIPMENT_CHOICES, EQUIPMENT_LABELS, WEEKDAY_CODES, WEEKDAYS

from . import planner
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
                                         "value": f"On · {p.reminder_time.strftime('%H:%M')}" if p.reminder_enabled else "Off",
                                         "url": reverse("settings_reminders")}]},
        {"title": "Your data", "rows": [{"label": "Export and import", "value": "JSON or CSV, plan revisions", "url": reverse("data:home")},
                                        {"label": "Delete account", "value": "", "url": reverse("delete_account"), "danger": True}]},
    ]
    if settings.PROJECT12_COACH_ENABLED:
        from coach.models import CoachSettings
        cs = CoachSettings.objects.filter(user=user).first()
        groups.insert(3, {"title": "AI Coach", "rows": [{
            "label": "AI Coach", "value": "Your own key · on" if cs and cs.has_key else "Optional · off",
            "url": reverse("coach:home")}]})
    return render(request, "project12/app/profile.html", {"settings_groups": groups})


@app_view()
def goal(request):
    p = request.user.profile
    if request.method == "POST":
        p.goal_pullups = _int(request.POST.get("goal_pullups"), p.goal_pullups, 1, 99)
        p.target_date = _date(request.POST.get("target_date"))
        p.save(update_fields=["goal_pullups", "target_date"])
        return redirect("profile")
    return render(request, "project12/app/settings/goal.html", {"form": Bound(goal_pullups=p.goal_pullups, target_date=p.target_date)})


@app_view()
def equipment(request):
    p = request.user.profile
    if request.method == "POST":
        selected = [c for c, _ in EQUIPMENT_CHOICES if c in request.POST.getlist("equipment")]
        if selected != p.equipment:
            p.equipment = selected
            p.save(update_fields=["equipment"])
            planner.revise_from_settings(request.user, "Equipment changed")
        return redirect("profile")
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
        if len(days) != 3:
            form.non_field_errors = ["Pick 3 strength days."]
        elif planner.back_to_back(days):
            form.non_field_errors = ["Two strength days in a row. Leave a day between them."]
        else:
            if days != p.strength_day_list or minutes != p.session_minutes:
                p.strength_days = ",".join(days)
                p.session_minutes = minutes
                p.save(update_fields=["strength_days", "session_minutes"])
                planner.revise_from_settings(request.user, "Training days or session length changed")
            return redirect("profile")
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
        return redirect("profile")
    return render(request, "project12/app/settings/reminders.html", {
        "form": Bound(email_enabled=p.reminder_enabled, send_time=p.reminder_time.strftime("%H:%M")), "time_choices": TIME_CHOICES})
