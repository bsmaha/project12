from django.conf import settings
from django.db import models


class Donation(models.Model):
    """One Stripe Checkout attempt. Pending until Stripe's signed webhook confirms it (port of FleetLeaks' donations)."""

    STATUSES = [("pending", "Pending"), ("completed", "Completed"), ("expired", "Expired"), ("failed", "Failed")]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    amount = models.PositiveIntegerField()  # whole currency units
    currency = models.CharField(max_length=3, default="USD")
    is_recurring = models.BooleanField(default=False)
    message = models.CharField(max_length=500, blank=True)
    status = models.CharField(max_length=10, choices=STATUSES, default="pending")
    stripe_session_id = models.CharField(max_length=255, blank=True, db_index=True)
    checkout_url = models.URLField(max_length=1000, blank=True)
    stripe_payment_intent = models.CharField(max_length=255, blank=True)
    stripe_subscription_id = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
