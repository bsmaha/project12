from django.conf import settings
from django.urls import reverse


def support_link():
    """The in-app donation page when Stripe is configured, else an external link (Buy Me a Coffee), else nothing."""
    if settings.STRIPE_SECRET_KEY and settings.STRIPE_WEBHOOK_SECRET:
        return reverse("donations:give")
    return settings.PROJECT12_SUPPORT_URL


def project12(request):
    return {"support_url": support_link()}
