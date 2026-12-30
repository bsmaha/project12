"""Pages for a member's own program (#66): questions, the prompt to copy, loading the answer, the preview and its approval.
The rules are in training/programs.py and training/program_file.py."""
import datetime as dt
import functools
import json
import re

from django.conf import settings
from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.models import EQUIPMENT_CHOICES, EQUIPMENT_LABELS, EXPERIENCE_CHOICES, WEEKDAY_CODES, WEEKDAYS

from . import library, loads, programs, stages, year
from . import program_file as F
from .presenters import exercise_view
from .settings_views import Bound
from .views import _date, _int, app_view

GOAL_CHARS, NOTE_CHARS = 300, 500


def program_view(view):
    """Everything that makes or loads a program needs the server's switch. A program already started doesn't."""
    @app_view()
    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        if not programs.released():
            raise Http404
        return view(request, *args, **kwargs)
    return wrapper


@app_view()
def home(request, errors=None, pasted=""):
    user, open_ = request.user, programs.released()
    active, draft = programs.current(user), programs.draft(user) if open_ else None
    if not (active or open_):
        raise Http404
    ctx = {"active": active, "draft": draft, "open": open_, "sharing": open_ and settings.P12_SHARED_PROGRAMS, "errors": errors or [], "pasted": pasted, "max_kb": F.MAX_BYTES // 1024}
    if active:
        ctx["exercises"] = programs.own_exercises(user)
        ctx["waiting"] = active.starts > user.profile.today()
    if draft and draft.answers:
        ctx["prompt"] = programs.prompt_for(user, draft.answers)
    if errors:
        ctx["fix"] = F.fix_message(errors)
    return render(request, "project12/app/program/home.html", ctx, status=400 if errors else 200)


def _first_answers(user):
    """The questionnaire starts from what the member already told Project12."""
    p, last = user.profile, programs.draft(user) or programs.current(user)
    known = {"goal": "", "age": "", "sex": "", "notes": "", "experience": p.experience, "days": p.strength_day_list, "minutes": p.session_minutes,
             "equipment": p.equipment or [], "gear": p.strength_gear or {}}
    if last and last.answers:
        known.update(last.answers)
        if last.status == "active":  # settings changed since then are newer
            known.update(equipment=p.equipment or [], gear=p.strength_gear or {}, days=p.strength_day_list)
    return known


@program_view
def questions(request):
    user = request.user
    a = _first_answers(user)
    gear = a["gear"]
    form = Bound(**{k: a[k] for k in ("goal", "age", "sex", "notes", "experience", "days", "minutes", "equipment")}, unit=gear.get("unit", "kg"),
                 bench=bool(gear.get("bench")), **{k: loads.show(gear.get(k)) for k in loads.KINDS})
    if request.method == "POST":
        p = request.POST
        text = {k: " ".join(p.get(k, "").split()) for k in ("goal", "notes")}
        new = {"goal": text["goal"][:GOAL_CHARS], "notes": text["notes"][:NOTE_CHARS],
               "age": p.get("age") if p.get("age") in F.AGES else "", "sex": p.get("sex") if p.get("sex") in F.SEX else "",
               "experience": p.get("experience") if p.get("experience") in dict(EXPERIENCE_CHOICES) else "new",
               "days": [d for d in WEEKDAY_CODES if d in p.getlist("days")], "minutes": _int(p.get("minutes"), 0, 0, 999),
               "equipment": sorted(c for c, _ in EQUIPMENT_CHOICES if c in p.getlist("equipment"))}
        unit = p.get("unit") if p.get("unit") in loads.UNITS else "kg"
        form = Bound(**new, unit=unit, bench=bool(p.get("bench")), **{k: p.get(k, "")[:200] for k in loads.KINDS})
        new_gear = {"unit": unit, "bench": bool(p.get("bench"))}
        for k in ("goal", "notes"):
            if F.bad_text(p.get(k, "")):
                form[k]["errors"] = ["This has characters that can't be saved. Type it again without them."]
        if not new["goal"]:
            form["goal"]["errors"] = ["Say in a few words what you want from your program."]
        if not new["days"]:
            form["days"]["errors"] = ["Pick at least one training day."]
        if new["minutes"] not in F.MINUTES:
            form["minutes"]["errors"] = ["Choose how long a workout may take."]
        for k in loads.KINDS:
            try:
                new_gear[k] = loads.parse(form[k]["value"], unit)
            except ValueError as e:
                form[k]["errors"] = [str(e)]
        if not any(f["errors"] for f in form.values()):
            programs.save_answers(user, {**new, "gear": new_gear if loads.count(new_gear) else {}})
            return redirect("own_program")
    return render(request, "project12/app/program/questions.html", {
        "form": form, "ages": F.AGES, "sexes": F.SEX.items(), "experience_choices": EXPERIENCE_CHOICES, "weekdays": WEEKDAYS, "minutes": F.MINUTES,
        "equipment_choices": EQUIPMENT_CHOICES, "units": loads.UNITS, "ruled_out": user.profile.gentle_start,
        "weights": stages.full_body_released(), "goal_chars": GOAL_CHARS, "note_chars": NOTE_CHARS})


@require_POST
@program_view
def load(request):
    f, text, notes = request.FILES.get("file"), request.POST.get("text", ""), []
    if f is not None and f.size > F.MAX_BYTES:
        return home(request, errors=[f"A program file can't be larger than {F.MAX_BYTES // 1024} KB."])
    try:
        errors = programs.save_file(request.user, f.read() if f is not None else text, notes)
    except F.Unreadable as e:
        errors = [str(e)]
    if errors:
        return home(request, errors=errors, pasted="" if f is not None else text[:F.MAX_BYTES])
    for n in notes[:5]:
        messages.info(request, n)
    return redirect("own_program_preview")


@program_view
def preview(request):
    """The whole program before anything changes. It only reads."""
    user = request.user
    d = programs.draft(user)
    if d is None or not d.data:
        return redirect("own_program")
    p, today = user.profile, user.profile.today()
    errors, warnings, data = programs.check(user, d.data, d.answers)
    ctx = {"draft": d, "errors": errors, "fix": F.fix_message(errors) if errors else ""}
    if data:
        own = data.get("exercises") or []
        new, listed = programs.as_trained(p, d.answers, data), programs.as_trained(p, d.answers)
        changes = []
        if p.session_minutes != new.session_minutes:
            changes.append(f"Workouts are up to {new.session_minutes} minutes instead of {p.session_minutes}.")
        changes += _equipment_changes(p, listed)
        ctx.update(data=data, warnings=warnings, changes=changes, shorter=F.shorter_message(warnings), seen=programs.token(d, p), today=today,
                   latest=today + dt.timedelta(days=programs.START_WITHIN_DAYS), paused=bool(p.paused_at), replaces=programs.current(user),
                   weeks=sum(s["weeks"] for s in data["stages"]), own=own)
        with library.using(own):
            ctx.update(year=year.program_year(user, data, today), stages=[{"n": n, **s, "needed": F.sessions_needed(s), "days": [
                       {"day": F.DAY_NAMES[w["day"]], "title": w["title"], "rows": [year.own_row(x) for x in w["exercises"]]} for w in s["workouts"]],
                       "done": _done_text(s.get("move_on_when"))} for n, s in enumerate(data["stages"], start=1)])
    return render(request, "project12/app/program/preview.html", ctx)


def _equipment_changes(p, new):
    """What approving would change in the member's own equipment list, item by item."""
    was, now, out = set(p.equipment or []), set(new.equipment or []), []
    for codes, words in ((now - was, "added to"), (was - now, "taken off")):
        if codes:
            out.append(f"As you answered in the questions, this is {words} your equipment: {', '.join(EQUIPMENT_LABELS.get(c, c) for c in sorted(codes))}.")

    def weights(gear):
        unit = (gear or {}).get("unit", "kg")
        found = [f"{word} {loads.show(gear[k])} {unit}" for k, word in zip(loads.KINDS, ("dumbbell pairs", "single dumbbells", "kettlebells"), strict=True)
                 if (gear or {}).get(k)] + (["bench"] if (gear or {}).get("bench") else [])
        return ", ".join(found) or "none"
    if weights(p.strength_gear) != weights(new.strength_gear):
        out.append(f"As you answered in the questions, your weights become: {weights(new.strength_gear)}. Now: {weights(p.strength_gear)}.")
    return out


def _done_text(done):
    if not done:
        return ""
    unit = F.unit_of(done["exercise"])
    return f"{F.engine.EXERCISES[done['exercise']]['name']} at {done['sets']} × {done[unit]}{'s' if unit == 'seconds' else ''}, comfortable twice"


@require_POST
@program_view
def start(request):
    day = _date(request.POST.get("start_date"))
    try:
        if day is None:
            raise programs.Refused("Choose a start date.")
        program = programs.approve(request.user, request.POST.get("seen", ""), day)
    except programs.Refused as e:
        messages.error(request, str(e))
        return redirect("own_program_preview")
    messages.info(request, f"{program.data['name']} starts " + ("today." if day == request.user.profile.today() else f"on {day:%A %-d %B}.")
                  + (" Your plan stays paused until you resume it on Today." if request.user.profile.paused_at else "")
                  + " Everything you did before stays in your history.")
    return redirect("plan")


@app_view()
def leave(request):
    program = programs.current(request.user)
    if program is None:
        return redirect("plan")
    if request.method == "POST":
        programs.leave(request.user)
        messages.info(request, "You're back on the Project12 plan from today. Your history stays.")
        return redirect("plan")
    return render(request, "project12/app/program/leave.html", {"program": program})


@app_view()
def exercise(request, pk):
    """One of the member's own exercises: its steps, and its video, which they can replace or remove."""
    ex = get_object_or_404(programs.own_exercises(request.user), pk=pk)
    error = ""
    if request.method == "POST":
        link = "" if "remove" in request.POST else request.POST.get("video", "").strip()
        if programs.set_video(ex, link) and (link or "remove" in request.POST):
            messages.info(request, "The video is changed." if link else "The video is removed.")
            return redirect("own_program_exercise", pk=ex.pk)
        error = "Paste a full https link to one YouTube video."
    return render(request, "project12/app/program/exercise.html", {"exercise": ex, "demo": exercise_view(ex, request.user), "error": error,
                                                                  "typed": request.POST.get("video", "")[:300]}, status=400 if error else 200)


@require_POST
@app_view()
def discard(request):
    programs.drop_draft(request.user)
    messages.info(request, "Your answers and the file you hadn't started are deleted.")
    return redirect("own_program" if programs.released() else "plan")


def _attachment(data, name):
    text = json.dumps(data, indent=2, ensure_ascii=False)
    if len(text.encode()) > F.MAX_BYTES:  # easy to read, but too large to load again
        text = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
    resp = HttpResponse(text, content_type="application/json")
    resp["Content-Disposition"] = f'attachment; filename="{name}.json"'
    return resp


@app_view()
def download(request):
    program = programs.current(request.user)
    if program is None:
        raise Http404
    return _attachment(program.data, re.sub(r"[^a-z0-9]+", "-", program.data["name"].lower()).strip("-") or "program")


@program_view
def file_format(request):
    """The JSON Schema of a program file."""
    return HttpResponse(json.dumps(F.schema(), indent=2), content_type="application/json")
