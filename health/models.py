"""Data imported by the Android companion from Health Connect: sleep sessions and resting heart rate only.
Read-only and for reflection. Nothing here feeds the planner, adjustments or any training load."""
from django.conf import settings
from django.db import models


class PairingCode(models.Model):
    """A short one-time code shown on the website, typed into the phone. Stored hashed; valid for minutes."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="pairing_codes")
    code_hash = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)


class Device(models.Model):
    """A paired companion. Its bearer token is shown to the phone once and stored only as a hash. The token reaches
    the health endpoints only, never the rest of the account."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="devices")
    name = models.CharField(max_length=60)
    token_hash = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)
    last_sync_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]


class HealthSample(models.Model):
    KINDS = [("sleep", "Sleep session"), ("resting_hr", "Resting heart rate")]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="health_samples")
    device = models.ForeignKey(Device, on_delete=models.SET_NULL, null=True, blank=True, related_name="samples")
    kind = models.CharField(max_length=12, choices=KINDS)
    external_id = models.CharField(max_length=128)  # Health Connect record id: the deduplication key
    source = models.CharField(max_length=255)  # the app that wrote it to Health Connect (data origin package)
    start = models.DateTimeField()
    end = models.DateTimeField(null=True, blank=True)  # sleep only
    value = models.PositiveIntegerField()  # sleep: minutes asleep window (end - start); resting_hr: bpm
    local_date = models.DateField()  # the night/day it belongs to, in the user's timezone (sleep: the wake-up date)
    last_modified = models.DateTimeField(null=True, blank=True)  # Health Connect's revision time, when sent
    imported_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-local_date", "-start"]
        constraints = [models.UniqueConstraint(fields=["user", "kind", "external_id"], name="one_sample_per_record")]
        indexes = [models.Index(fields=["user", "kind", "local_date"])]
