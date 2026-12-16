import json

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.mail import mail_admins
from django.db import transaction
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from core.ratelimit import rate_limited

from . import stripe_api
from .models import Donation

CURRENCY = "USD"
PRESETS = [3, 5, 10]
MIN, MAX = 1, 500


def enabled():
    return bool(settings.STRIPE_SECRET_KEY and settings.STRIPE_WEBHOOK_SECRET)


@login_required
def give(request):
    if not enabled():
        return redirect("profile")
    status = request.GET.get("donation", "")
    error = ""
    if request.method == "POST":
        if rate_limited("donate", request.user.pk, 10, 3600):
            return HttpResponse("Too many attempts.", status=429, content_type="text/plain")
        try:
            amount = int(request.POST.get("custom") or request.POST.get("amount") or 0)
        except ValueError:
            amount = 0
        if not MIN <= amount <= MAX:
            error = f"Choose an amount from ${MIN} to ${MAX}."
        else:
            d = Donation.objects.create(user=request.user, amount=amount, currency=CURRENCY,
                                        is_recurring=request.POST.get("monthly") == "1",
                                        message=(request.POST.get("message") or "")[:500])
            back = settings.PUBLIC_BASE_URL + reverse("donations:give")
            try:
                sid, url = stripe_api.create_checkout(d, back + "?donation=success", back + "?donation=cancelled")
            except stripe_api.StripeError:
                d.delete()
                error = "The payment service isn't available right now. Nothing was charged."
            else:
                d.stripe_session_id = sid
                d.save(update_fields=["stripe_session_id"])
                return redirect(url)
    return render(request, "project12/app/give.html", {"presets": PRESETS, "status": status, "error": error,
                                                       "min": MIN, "max": MAX})


@csrf_exempt
@require_POST
def webhook(request):
    if not stripe_api.verify_signature(request.body, request.headers.get("Stripe-Signature", ""), settings.STRIPE_WEBHOOK_SECRET):
        return HttpResponseBadRequest("invalid signature")
    try:
        event = json.loads(request.body)
    except ValueError:
        return HttpResponseBadRequest("invalid payload")
    if event.get("type") == "checkout.session.completed":
        obj = event.get("data", {}).get("object", {})
        did = str(obj.get("metadata", {}).get("donation_id", ""))
        with transaction.atomic():
            d = Donation.objects.select_for_update().filter(pk=did if did.isdigit() else 0, stripe_session_id=obj.get("id", "")).first()
            if d and d.status != "completed":  # Stripe retries: idempotent
                d.status, d.completed_at = "completed", timezone.now()
                d.stripe_payment_intent = obj.get("payment_intent") or ""
                d.stripe_subscription_id = obj.get("subscription") or ""
                d.save()
                transaction.on_commit(lambda: mail_admins(
                    "Project12 donation", f"{d.amount} {d.currency}{' monthly' if d.is_recurring else ''}.", fail_silently=True))
    elif event.get("type") == "checkout.session.expired":
        Donation.objects.filter(stripe_session_id=event.get("data", {}).get("object", {}).get("id", ""), status="pending").update(status="expired")
    return HttpResponse(json.dumps({"received": True}), content_type="application/json")
