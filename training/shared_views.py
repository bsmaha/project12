"""Pages of the shared program library (#68): the public program and its file, using one, and sharing the member's own."""
import re

from django.contrib import messages
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from . import library, programs, shared, year
from . import program_file as F
from .models import SharedReport
from .program_views import _attachment, _done_text, home
from .views import app_view


def stages_of(data):
    """The stages of a file in words, for a page. It works for library exercises and the file's own."""
    with library.using(data.get("exercises")):
        return [{"n": n, **s, "needed": F.sessions_needed(s), "done": _done_text(s.get("move_on_when")), "days": [
            {"day": F.DAY_NAMES[w["day"]], "title": w["title"], "rows": [year.own_row(x) for x in w["exercises"]]} for w in s["workouts"]]}
            for n, s in enumerate(data["stages"], start=1)]


def _public(key):
    return get_object_or_404(shared.public(), key=key)


def _quiet(response):
    response["X-Robots-Tag"] = "noindex"  # a member can take it down at any time, so search engines keep no copy
    return response


@require_GET
def detail(request, key):
    x = _public(key)
    return _quiet(render(request, "project12/public/shared_program.html", {
        "x": x, "data": x.data, "facts": shared.facts(x.data), "stages": stages_of(x.data), "own": x.data.get("exercises") or [], "reasons": SharedReport.REASONS}))


@require_GET
def download(request, key):
    x = _public(key)
    return _quiet(_attachment(x.data, re.sub(r"[^a-z0-9]+", "-", x.data["name"].lower()).strip("-") or "program"))


@app_view()
def use(request, key):
    """From the public page to the normal preview. A signed-out visitor signs in first and comes back here."""
    x = _public(key)
    if request.method == "POST":
        errors = shared.use(request.user, x)
        return home(request, errors=errors) if errors else redirect("own_program_preview")
    return render(request, "project12/app/program/use_shared.html", {"x": x, "facts": shared.facts(x.data), "draft": programs.draft(request.user)})


@require_POST
@app_view()
def report(request, key):
    shared.report(request.user, _public(key), request.POST.get("reason", ""))
    messages.info(request, "Thanks. We'll look at that program.")
    return redirect("shared_program", key=key)


@app_view()
def share(request):
    """What becomes public, exactly as it will look, and the member's own yes. Also where they take one down."""
    user = request.user
    if not shared.released():
        raise Http404
    program, error = programs.current(user), ""
    if request.method == "POST":
        try:
            if "agree" not in request.POST:
                raise shared.Refused("Tick the box to say that you may share this and that it can be public.")
            shared.share(user, request.POST.get("alias", "")[:200], request.POST.get("description", "")[:1000], request.POST.get("seen", ""))
            messages.info(request, "Sent for review. It isn't public yet.")
            return redirect("share_program")
        except shared.Refused as e:
            error = str(e)
    ctx = {"program": program, "error": error, "listings": shared.mine(user), "alias": request.POST.get("alias", "")[:200],
           "description": request.POST.get("description", "")[:1000] or (program.data.get("summary", "")[:300] if program else "")}
    if program:
        ctx.update(data=program.data, seen=programs.digest(program), facts=shared.facts(program.data), stages=stages_of(program.data),
                   own=program.data.get("exercises") or [])
    return render(request, "project12/app/program/share.html", ctx, status=400 if error else 200)


@require_POST
@app_view()
def withdraw(request, key):
    """Works with the switch off as well: taking something down is always possible."""
    if shared.withdraw(request.user, key):
        messages.info(request, "It's taken down. Copies that people already use or downloaded stay with them.")
    return redirect("share_program" if shared.released() else "own_program" if programs.released() or programs.current(request.user) else "plan")
