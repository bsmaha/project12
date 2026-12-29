"""AI Coach (issue #5) on Claudia D's screens (PR #9). Off unless P12_COACH_ENABLED; then opt-in per member with
their own OpenAI key. The provider call happens inside the request (one attempt, 30 s deadline); the answer is
then shown on its own page. Nothing the AI returns changes the plan until the member approves a proposal."""
import functools

from django.conf import settings
from django.contrib import messages
from django.core.cache import cache
from django.db import transaction
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from core.ratelimit import rate_limited
from training.views import app_view
from wellness import ai
from wellness.modules import BY_CODE
from wellness.services import enabled

from . import context, hooks, presenters, proposals, provider, vault
from .models import CoachAnswer, CoachProposal, CoachSettings

MAX_QUESTION = 500
REVIEW_MIN_SESSIONS = 2
WEEKLY_QUESTION = "Review my last week: what went well, what's missing, and is there anything to adjust?"
PROVIDER_PRIVACY_URL = "https://platform.openai.com/docs/guides/your-data"  # confirm before activation (#9 handoff)
TOO_MANY = "Too many requests in a short time. Please wait a few minutes and try again."
FAILURE_STATE = {"key": "key_rejected", "quota": "provider_quota", "timeout": "timeout"}  # everything else: down


def flagged(view):
    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        if not hooks.flag():
            raise Http404
        return view(request, *args, **kwargs)
    return app_view()(wrapper)


def _cs(user):
    return CoachSettings.objects.get_or_create(user=user)[0]


def _shared(user, cs):
    """What the member lets AI see, as context.build takes it. One place, so the page shows exactly what is sent."""
    return {"include_notes": bool(cs.consent_notes_at), "include_health": bool(cs.consent_health_at), "features": hooks.feature_scopes(user, cs)}


def coach_state(cs):
    if not vault.configured():
        return "unavailable"
    if not cs.has_key:
        return "off"
    if not hooks.consent_current(cs):
        return "consent"
    return None


def _used_today(user):
    import datetime as dt
    p = user.profile
    start = dt.datetime.combine(p.today(), dt.time.min, tzinfo=p.tz)
    return CoachAnswer.objects.filter(user=user, created_at__gte=start).count()


def _week(user):
    import datetime as dt

    from training.models import ScheduledSession
    today = user.profile.today()
    start = today - dt.timedelta(days=today.weekday())
    qs = ScheduledSession.objects.filter(user=user, date__gte=start, date__lte=start + dt.timedelta(days=6))
    return {"date_from": start, "date_to": start + dt.timedelta(days=6),
            "done": qs.filter(status__in=["completed", "partial"]).count(), "planned": qs.exclude(status="skipped").count(),
            "partial": qs.filter(status="partial").count()}


# ---- coach ---------------------------------------------------------------------------------------------------------

@flagged
def home(request):
    user = request.user
    cs = _cs(user)
    state = coach_state(cs)
    logged = context.logged_sessions(user)
    ctx = {"state": state, "sessions_needed": REVIEW_MIN_SESSIONS, "sessions_logged": logged}
    if state is None:
        shared = _shared(user, cs)
        _, used = context.build(user, **shared)
        ctx.update({
            "week": _week(user), "review_ready": logged >= REVIEW_MIN_SESSIONS, "examples": presenters.examples(shared["features"]),
            "used": used,
            "saved": [{"pk": a.pk, "title": (a.result or {}).get("title") or "Coach answer",
                       "kind_label": a.get_kind_display(), "saved_at": a.saved_at, "provider_label": "OpenAI"}
                      for a in CoachAnswer.objects.filter(user=user, saved_at__isnull=False)[:20]]})
    return render(request, "project12/app/coach/home.html", ctx)


def _withdrawn(request):
    messages.info(request, "You changed what AI can see while the coach was working, so its answer was thrown away. Ask again if you still want one.")
    return redirect("coach:home")


def _run(request, kind, question):
    user = request.user
    cs = _cs(user)
    state = coach_state(cs)
    if state is not None:
        return render(request, "project12/app/coach/state.html", {"state": state, "nothing_sent": True})
    logged = context.logged_sessions(user)
    if kind == "weekly" and logged < REVIEW_MIN_SESSIONS:
        return render(request, "project12/app/coach/state.html", {
            "state": "no_data", "sessions_needed": REVIEW_MIN_SESSIONS, "sessions_logged": logged, "nothing_sent": True})
    if cs.daily_limit and _used_today(user) >= cs.daily_limit:
        return render(request, "project12/app/coach/state.html", {"state": "daily_limit", "daily_limit": cs.daily_limit})
    # Protection against loops and double submits, not a quota: short window plus one request at a time.
    if rate_limited("coach-ask", user.pk, 6, 600):
        return HttpResponse(TOO_MANY, status=429, content_type="text/plain")
    lock = f"coach-busy:{user.pk}"
    if not cache.add(lock, 1, timeout=provider.TIMEOUT_S + 5):
        messages.info(request, "Your previous request is still being answered.")
        return redirect("coach:home")
    try:
        CoachAnswer.objects.filter(user=user, saved_at__isnull=True,
                                   created_at__lt=timezone.now() - presenters.ANSWER_TTL).delete()
        with hooks.sharing(user) as cs:
            state = coach_state(cs)  # again: this time nothing can change until the summary is made
            if state is not None:
                return render(request, "project12/app/coach/state.html", {"state": state, "nothing_sent": True})
            try:
                secret = vault.unseal(user.pk, cs.key_blob)
            except vault.VaultError:
                return render(request, "project12/app/coach/state.html", {"state": "key_rejected", "nothing_sent": True})
            shared = _shared(user, cs)
            ctx, used = context.build(user, **shared)
        drafts = [c.split(":")[0] for c in shared["features"] if c.endswith(":draft") and c not in ai.CONNECTED_ONLY]
        model = cs.model or settings.COACH_MODEL
        a = CoachAnswer(user=user, kind=kind, question=question if kind == "question" else "", model=model,
                        context_version=context.CONTEXT_VERSION, limited_data=logged < REVIEW_MIN_SESSIONS,
                        used={**used, "date_from": used["date_from"].isoformat(), "date_to": used["date_to"].isoformat()})
        if not hooks.still_shared(user, cs.sharing_version):
            return _withdrawn(request)
        answer = None
        try:
            answer = provider.ask(secret, model, ctx, question, drafts)
        except provider.CoachError as e:
            a.failure = FAILURE_STATE.get(e.category, "provider_down")
        with hooks.sharing(user) as now:
            if now.sharing_version != cs.sharing_version:
                return _withdrawn(request)
            if answer:
                _keep(user, a, answer, drafts)
                now.last_success_at = timezone.now()
                now.save(update_fields=["last_success_at"])
            a.save()
        return redirect("coach:answer", a.pk)
    finally:
        cache.delete(lock)


def _keep(user, a, answer, drafts):
    """Put the provider's answer, and the draft in it if that is allowed, on `a`. The caller holds hooks.sharing."""
    a.result = {k: answer[k] for k in ("title", "evidence", "went_well", "cant_tell", "suggestions", "safety")}
    a.tokens = answer.get("tokens")
    key, draft = f"byok-{timezone.now():%Y%m%d%H%M%S%f}-{user.pk}", answer["feature_draft"]
    try:
        if answer["proposal"] is not None:
            a.proposal = proposals.create(user, "byok", key, answer["proposal"])
        elif draft and draft.get("module") in drafts:
            a.proposal = proposals.create_feature(user, "byok", key, draft["module"], draft)
    except proposals.Invalid:
        a.proposal = None  # an invalid draft is never linked


@require_POST
@flagged
def review(request):
    return _run(request, "weekly", WEEKLY_QUESTION)


@require_POST
@flagged
def ask(request):
    q = " ".join((request.POST.get("question") or "").split())[:MAX_QUESTION]
    if not q:
        return redirect("coach:home")
    return _run(request, "question", q)


def _answer(request, pk):
    return get_object_or_404(presenters.reachable_answers(request.user), pk=pk)


@flagged
def answer(request, pk):
    a = _answer(request, pk)
    if a.failure:
        return render(request, "project12/app/coach/state.html", {
            "state": a.failure, "nothing_sent": False, "retry_url": reverse("coach:retry", args=[a.pk])})
    p = a.proposal if a.proposal_id and a.proposal.status == "pending" else None
    return render(request, "project12/app/coach/answer.html", {
        "answer": presenters.answer_context(a), "used": presenters.used_context(a.used),
        "proposal": presenters.proposal_summary(p) if p else None})


@require_POST
@flagged
def retry(request, pk):
    a = _answer(request, pk)
    if not a.failure:
        return redirect("coach:answer", a.pk)
    kind, q = a.kind, a.question or WEEKLY_QUESTION
    a.delete()
    return _run(request, kind, q)


@require_POST
@flagged
def cancel(request, pk):
    a = presenters.reachable_answers(request.user).filter(pk=pk, saved_at__isnull=True).first()
    if a:
        a.delete()
    return render(request, "project12/app/coach/state.html", {"state": "cancelled"})


@require_POST
@flagged
def save(request, pk):
    a = _answer(request, pk)
    if not a.failure and a.saved_at is None:
        if not CoachAnswer.objects.filter(pk=a.pk).update(saved_at=timezone.now()):
            raise Http404  # taken back at the same moment
    return redirect("coach:answer", a.pk)


@require_POST
@flagged
def discard(request, pk):
    CoachAnswer.objects.filter(user=request.user, pk=pk, saved_at__isnull=True).delete()
    return redirect("coach:home")


@require_POST
@flagged
def saved_delete(request, pk):
    get_object_or_404(CoachAnswer, user=request.user, pk=pk).delete()
    messages.info(request, "Review deleted.")
    return redirect("coach:home")


@flagged
def proposal(request, pk):
    p = get_object_or_404(CoachProposal, user=request.user, pk=pk)
    if p.module and p.module not in enabled(request.user):
        raise Http404  # what belongs to a feature that is off is hidden, also here
    return _proposal(request, p, ai.log_form(p.user, p.operations[0]) if p.module == "meal_photos" and p.status == "pending" else None)


def _proposal(request, p, form=None):
    return render(request, "project12/app/coach/proposal.html", {"proposal": presenters.proposal_context(p), "form": form})


@require_POST
@flagged
def decide(request, pk):
    p = get_object_or_404(CoachProposal, user=request.user, pk=pk)
    if request.POST.get("decision") == "approve":
        form = None
        if p.module == "meal_photos" and p.status == "pending":  # what the member made of it is what is saved
            form = ai.log_form(request.user, p.operations[0], request.POST)
            if form is not None and not form.is_valid():
                return _proposal(request, p, form)
        try:
            proposals.apply(request.user, pk, form)
        except proposals.Stale:
            pass  # the page shows "out of date"; nothing changed
    elif request.POST.get("decision") == "reject":
        proposals.reject(request.user, pk)
    return redirect("coach:proposal", pk)


# ---- AI settings ---------------------------------------------------------------------------------------------------

@flagged
def ai_home(request):
    user = request.user
    cs = _cs(user)
    return render(request, "project12/app/settings/ai/home.html", {
        "coach": {"connected": cs.has_key, "provider_label": "OpenAI", "key_hint": f"…{cs.key_hint}",
                  "last_success_at": cs.last_success_at},
        "apps": presenters.mcp_apps(user), "mcp_available": presenters.connector_url() is not None,
        "sharing": {"training": hooks.consent_current(cs), "notes": bool(cs.consent_notes_at),
                    "health": bool(cs.consent_health_at)},
        "features": [{"label": s.label, "on": s.code in hooks.feature_scopes(user, cs)} for s in ai.SCOPES if s.module in enabled(user)]})


@require_POST
@flagged
def ai_off(request):
    if request.POST.get("confirm") != "off":
        return redirect("ai:home")
    user = request.user
    with transaction.atomic():
        cs = hooks.lock_settings(user)
        cs.key_blob, cs.key_hint, cs.key_saved_at = None, "", None
        cs.consent_training_at = cs.consent_notes_at = cs.consent_health_at = None
        cs.consent_provider = cs.consent_version = ""
        cs.features = []
        cs.save()
        hooks.record_consent(cs)
        hooks.withdraw(cs)
        proposals.expire_pending(user)
        from connector import tools as connector_tools
        connector_tools.revoke_all(user)
    messages.info(request, "AI is off. Your key is removed from Project12 and nothing is shared. Saved reviews stay "
                           "until you delete them.")
    return redirect("ai:home")


def _test_key(user, cs, raw=None):
    """None when the key works; else a coach state key. One tiny request with no training data."""
    try:
        secret = vault.Secret(raw) if raw is not None else vault.unseal(user.pk, cs.key_blob)
        provider.check_key(secret, cs.model)
    except vault.VaultError:
        return "key_rejected"
    except provider.CoachError as e:
        return FAILURE_STATE.get(e.category, "provider_down")
    return None


def _limit(raw):
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        n = int(raw)
    except ValueError:
        return None
    return n if 1 <= n <= 1000 else None


@flagged
def ai_key(request):
    user = request.user
    cs = _cs(user)
    if request.method == "POST":
        if rate_limited("coach-key", user.pk, 10, 900):
            return HttpResponse(TOO_MANY, status=429, content_type="text/plain")
        raw = (request.POST.get("api_key") or "").strip()
        if not raw.startswith("sk-") or not (20 <= len(raw) <= 300) or any(c.isspace() or not c.isprintable() for c in raw):
            return render(request, "project12/app/settings/ai/key.html", {"state": "rejected"})
        if not vault.configured():
            messages.error(request, "The coach isn't available on this server yet. Nothing was saved.")
            return redirect("ai:home")
        problem = _test_key(user, cs, raw)
        if problem == "key_rejected":
            return render(request, "project12/app/settings/ai/key.html", {"state": "rejected"})
        cs.key_blob, cs.key_hint, cs.key_saved_at = vault.seal(user.pk, raw), raw[-4:], timezone.now()
        cs.daily_limit = _limit(request.POST.get("daily_limit"))
        cs.save(update_fields=["key_blob", "key_hint", "key_saved_at", "daily_limit"])
        if problem:
            messages.info(request, "Key saved. OpenAI couldn't confirm it just now; try “Test again” later.")
        else:
            messages.success(request, "Key saved and working.")
        if not hooks.consent_current(cs):
            return redirect(reverse("ai:consent") + "?next=" + reverse("coach:home"))
        return redirect("ai:key")
    if cs.has_key and request.GET.get("replace") != "1":
        return render(request, "project12/app/settings/ai/key.html", {"state": "connected", "key": {
            "hint": f"…{cs.key_hint}", "added_at": cs.key_saved_at, "last_success_at": cs.last_success_at,
            "used_today": _used_today(user), "daily_limit": cs.daily_limit}})
    return render(request, "project12/app/settings/ai/key.html", {"state": "empty"})


@require_POST
@flagged
def ai_key_test(request):
    cs = _cs(request.user)
    if not cs.has_key:
        return redirect("ai:key")
    if rate_limited("coach-key", request.user.pk, 10, 900):
        return HttpResponse(TOO_MANY, status=429, content_type="text/plain")
    problem = _test_key(request.user, cs)
    if problem is None:
        messages.success(request, "Your key works.")
    elif problem == "key_rejected":
        messages.error(request, "OpenAI didn't accept this key. Replace it, or remove it.")
    else:
        messages.error(request, "OpenAI couldn't confirm the key just now. Try again later.")
    return redirect("ai:key")


@require_POST
@flagged
def ai_key_remove(request):
    user = request.user
    with transaction.atomic():
        cs = hooks.lock_settings(user)
        cs.key_blob, cs.key_hint, cs.key_saved_at = None, "", None
        cs.save(update_fields=["key_blob", "key_hint", "key_saved_at"])
        hooks.withdraw(cs)
        proposals.expire_pending(user, source="byok")
    messages.info(request, "Key removed from Project12. Delete it in your OpenAI account too if you no longer use it.")
    return redirect("ai:key")


@require_POST
@flagged
def ai_key_cancel(request):
    return redirect("ai:key")  # the key test runs inside the request, so there is nothing left to cancel


@require_POST
@flagged
def ai_key_limit(request):
    CoachSettings.objects.filter(user=request.user).update(daily_limit=_limit(request.POST.get("daily_limit")))
    messages.info(request, "Daily limit saved.")
    return redirect("ai:key")


def _feature_groups(user, cs):
    """One panel per optional feature that is on, with its switches as they stand. Empty when the member uses none."""
    groups = {}
    for s in ai.SCOPES:
        if s.module in enabled(user):
            groups.setdefault(s.module, {"label": BY_CODE[s.module].label, "scopes": []})["scopes"].append({"scope": s, "on": s.code in cs.features})
    return list(groups.values())


@flagged
def ai_consent(request):
    user = request.user
    cs = _cs(user)
    health_available = hooks.phone_connected(user)
    nxt = request.POST.get("next") or request.GET.get("next") or reverse("coach:home")
    if not url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}):
        nxt = reverse("coach:home")
    if request.method == "POST":
        training = request.POST.get("training") == "on"
        notes = training and request.POST.get("notes") == "on"
        health = training and health_available and request.POST.get("health") == "on"
        now = timezone.now()
        with transaction.atomic():
            cs = hooks.lock_settings(user)
            features = ai.usable(request.POST.getlist("features"), enabled(user)) if training else []
            lost = set(cs.features) - set(features)
            narrowed = (bool(cs.consent_notes_at) and not notes) or (bool(cs.consent_health_at) and not health) or \
                       (bool(cs.consent_training_at) and not training) or bool(lost)
            cs.consent_training_at = (cs.consent_training_at or now) if training else None
            cs.consent_notes_at = (cs.consent_notes_at or now) if notes else None
            cs.consent_health_at = (cs.consent_health_at or now) if health else None
            cs.features = features
            cs.consent_provider = cs.provider if training else ""
            cs.consent_version = hooks.NOTICE_VERSION if training else ""
            cs.save()
            hooks.record_consent(cs)
            for code in lost:
                if code.endswith(":draft"):
                    proposals.expire_pending(user, module=ai.BY_SCOPE[code].module)
            if narrowed:
                hooks.withdraw(cs)
        return redirect(nxt if training else "ai:home")
    return render(request, "project12/app/settings/ai/consent.html", {
        "sharing": {"training": hooks.consent_current(cs), "notes": bool(cs.consent_notes_at),
                    "health": bool(cs.consent_health_at)},
        "alcohol_notes_off": ai.ALCOHOL_NOTES not in cs.features and "alcohol" in enabled(user),
        "feature_groups": _feature_groups(user, cs), "health_available": health_available, "first_time": not hooks.consent_current(cs), "next": nxt,
        "provider_privacy_url": PROVIDER_PRIVACY_URL})


@flagged
def ai_external(request):
    url = presenters.connector_url()
    if url is None:
        raise Http404  # the ChatGPT connector (#6) isn't built yet; never show an address that doesn't work
    return render(request, "project12/app/settings/ai/external.html", {
        "apps": presenters.mcp_apps(request.user), "drafts": presenters.mcp_drafts(request.user),
        "connector_url": url, "examples": presenters.MCP_EXAMPLES})


@require_POST
@flagged
def ai_revoke(request, pk):
    from oauth2_provider.models import get_application_model

    from connector import tools
    app = get_application_model().objects.filter(pk=pk).first()
    if app is None or not any(a["pk"] == app.pk for a in tools.connected_apps(request.user)):
        raise Http404  # never reveal another member's apps
    tools.revoke_app(request.user, app)
    messages.info(request, f"Disconnected {app.name or 'the app'}. It can no longer read your data; its open drafts "
                           "no longer apply.")
    return redirect("ai:external")
