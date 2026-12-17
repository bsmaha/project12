"""AI Coach pages (issue #5). Off unless P12_COACH_ENABLED; then opt-in per member, with their own provider key.
One page holds the whole flow: connect a key, choose what may be shared, ask, see what was shared, keep or discard the
answer, and apply or decline a proposed change. Nothing the AI returns changes the plan by itself."""
import functools
import secrets as pysecrets

from django.conf import settings
from django.contrib import messages
from django.core.cache import cache
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from core.ratelimit import rate_limited
from training.views import app_view

from . import context, proposals, provider, vault
from .models import CoachProposal, CoachReview, CoachSettings

WEEKLY_QUESTION = "Review my last week: how did it go, and is there anything in the next two weeks I should change?"
MAX_QUESTION = 300
TOO_MANY = "Too many requests. Please wait a few minutes and try again."


def coach_view(view):
    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        if not settings.PROJECT12_COACH_ENABLED:
            raise Http404
        return view(request, *args, **kwargs)
    return app_view()(wrapper)


def _settings(user):
    return CoachSettings.objects.get_or_create(user=user)[0]


def _consented(cs):
    return bool(cs.consent_training_at) and cs.consent_provider == cs.provider


def _data_used_preview(cs):
    used = ["plan and schedule", "workout results", "pull-up tests"]
    if cs.consent_notes_at:
        used.append("your notes (shortened)")
    if cs.consent_health_at:
        used.append("sleep and resting heart rate (14 days)")
    return used


@coach_view
def home(request):
    user = request.user
    cs = _settings(user)
    last = request.session.get("p12_coach_last")
    return render(request, "project12/app/coach/home.html", {
        "cs": cs, "server_ready": vault.configured(), "consented": _consented(cs),
        "share_preview": _data_used_preview(cs), "weekly_question": WEEKLY_QUESTION, "max_question": MAX_QUESTION,
        "request_id": pysecrets.token_urlsafe(12), "last": last,
        "pending": CoachProposal.objects.filter(user=user, status="pending"),
        "reviews": CoachReview.objects.filter(user=user)[:10],
        "default_model": settings.COACH_MODEL,
    })


@require_POST
@coach_view
def key(request):
    user = request.user
    cs = _settings(user)
    action = request.POST.get("action")
    if action == "remove":
        CoachSettings.objects.filter(pk=cs.pk).update(key_blob=None, key_hint="", key_saved_at=None)
        n = proposals.expire_pending(user, source="byok")
        messages.info(request, "Key removed. It is deleted from Project12" + (f"; {n} open proposal(s) were closed." if n else "."))
        return redirect("coach:home")
    if rate_limited("coach-key", user.pk, 10, 900):
        return HttpResponse(TOO_MANY, status=429, content_type="text/plain")
    if action == "check":
        if not cs.has_key:
            messages.info(request, "Add a key first.")
            return redirect("coach:home")
        try:
            provider.check_key(vault.unseal(user.pk, cs.key_blob), cs.model)
        except (vault.VaultError, provider.CoachError) as e:
            messages.error(request, str(e))
        else:
            messages.success(request, "Your key works.")
        return redirect("coach:home")
    raw = (request.POST.get("api_key") or "").strip()
    if not raw.startswith("sk-") or not (20 <= len(raw) <= 300) or any(c.isspace() or not c.isprintable() for c in raw):
        messages.error(request, "That doesn't look like an OpenAI API key (they start with “sk-”). Nothing was saved.")
        return redirect("coach:home")
    try:
        blob = vault.seal(user.pk, raw)
    except vault.VaultError as e:
        messages.error(request, str(e))
        return redirect("coach:home")
    cs.key_blob, cs.key_hint, cs.key_saved_at = blob, raw[-4:], timezone.now()
    model = (request.POST.get("model") or "").strip()
    cs.model = model[:60] if model and all(c.isalnum() or c in "-._:" for c in model) else ""
    cs.save(update_fields=["key_blob", "key_hint", "key_saved_at", "model"])
    messages.success(request, "Key saved, encrypted. Project12 shows only its last four characters from now on.")
    return redirect("coach:home")


@require_POST
@coach_view
def consent(request):
    cs = _settings(request.user)
    now = timezone.now()
    training = request.POST.get("training") == "on"
    cs.consent_training_at = (cs.consent_training_at or now) if training else None
    cs.consent_notes_at = (cs.consent_notes_at or now) if training and request.POST.get("notes") == "on" else None
    cs.consent_health_at = (cs.consent_health_at or now) if training and request.POST.get("health") == "on" else None
    cs.consent_provider = cs.provider if training else ""
    cs.save(update_fields=["consent_training_at", "consent_notes_at", "consent_health_at", "consent_provider"])
    messages.info(request, "Saved what the coach may see." if training else "The coach will not be sent anything.")
    return redirect("coach:home")


@require_POST
@coach_view
def ask(request):
    user = request.user
    cs = _settings(user)
    if not cs.has_key or not _consented(cs):
        messages.info(request, "Connect a key and choose what to share first.")
        return redirect("coach:home")
    question = (request.POST.get("question") or "").strip()[:MAX_QUESTION] or WEEKLY_QUESTION
    rid = request.POST.get("request_id") or ""
    if not proposals.KEY_RE.match(rid):
        return redirect("coach:home")
    # A double-click or a refresh must not send (and bill) the same question twice.
    if not cache.add(f"coach-ask:{user.pk}:{rid}", 1, timeout=3600):
        return redirect("coach:home")
    if rate_limited("coach-ask", user.pk, 6, 600) or rate_limited("coach-ask-day", user.pk, 30, 86400):
        return HttpResponse(TOO_MANY, status=429, content_type="text/plain")
    try:
        secret = vault.unseal(user.pk, cs.key_blob)
    except vault.VaultError as e:
        messages.error(request, str(e))
        return redirect("coach:home")
    ctx, used = context.build(user, include_notes=bool(cs.consent_notes_at), include_health=bool(cs.consent_health_at))
    model = cs.model or settings.COACH_MODEL
    try:
        answer = provider.ask(secret, model, ctx, question)
    except provider.CoachError as e:
        messages.error(request, str(e))
        return redirect("coach:home")
    CoachSettings.objects.filter(pk=cs.pk).update(last_success_at=timezone.now())
    proposal_id, proposal_note = None, ""
    if answer["proposal"] is not None:
        try:
            proposal_id = proposals.create(user, "byok", f"byok-{rid}", answer["proposal"]).pk
        except proposals.Invalid as e:
            proposal_note = f"The coach suggested a change that can't be offered: {e}"
    request.session["p12_coach_last"] = {
        "question": question, "summary": answer["summary"], "observations": answer["observations"],
        "data_used": used, "model": model, "context_version": context.CONTEXT_VERSION,
        "proposal_id": proposal_id, "proposal_note": proposal_note, "at": timezone.now().isoformat(),
        "tokens": answer.get("tokens"),
    }
    return redirect("coach:home")


@require_POST
@coach_view
def save_review(request):
    last = request.session.pop("p12_coach_last", None)
    if last:
        CoachReview.objects.create(
            user=request.user, question=last["question"][:MAX_QUESTION],
            answer={"summary": last["summary"], "observations": last["observations"]},
            provider="openai", model=last["model"], context_version=last["context_version"], data_used=last["data_used"])
        messages.success(request, "Saved to your coach reviews.")
    return redirect("coach:home")


@require_POST
@coach_view
def discard(request):
    request.session.pop("p12_coach_last", None)
    return redirect("coach:home")


@require_POST
@coach_view
def delete_review(request, pk):
    get_object_or_404(CoachReview, pk=pk, user=request.user).delete()
    return redirect("coach:home")


@require_POST
@coach_view
def apply_proposal(request, pk):
    try:
        proposals.apply(request.user, pk)
    except CoachProposal.DoesNotExist:
        raise Http404 from None
    except proposals.Stale as e:
        messages.error(request, str(e))
    else:
        messages.success(request, "Applied. Your plan is updated.")
    return redirect("coach:home")


@require_POST
@coach_view
def reject_proposal(request, pk):
    try:
        proposals.reject(request.user, pk)
    except CoachProposal.DoesNotExist:
        raise Http404 from None
    messages.info(request, "Declined. Nothing was changed.")
    return redirect("coach:home")


@require_POST
@coach_view
def forget(request):
    """Delete everything the coach feature stored for this member: key, consents, reviews, proposals."""
    if request.POST.get("confirm") != "delete":
        messages.info(request, "Nothing deleted: tick the box to confirm.")
        return redirect("coach:home")
    user = request.user
    CoachProposal.objects.filter(user=user).delete()
    CoachReview.objects.filter(user=user).delete()
    CoachSettings.objects.filter(user=user).delete()
    request.session.pop("p12_coach_last", None)
    messages.info(request, "AI Coach data deleted, including your key.")
    return redirect("coach:home")
