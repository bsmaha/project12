"""Data exchanged with the Android companion and Health Connect.

In: the categories the member chose (sleep, resting heart rate, HRV, weight, daily steps, daily heart rate, other
workouts), for reflection only. Nothing here feeds the planner, adjustments or any training load.
Out: the member's own completed or partial Project12 workouts, written to Health Connect by the phone if they choose."""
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
    KINDS = [("sleep", "Sleep session"), ("resting_hr", "Resting heart rate"), ("hrv", "Heart rate variability (RMSSD)"),
             ("weight", "Body weight"), ("steps", "Daily steps"), ("heart_rate", "Daily heart rate"),
             ("exercise", "Other workout")]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="health_samples")
    device = models.ForeignKey(Device, on_delete=models.SET_NULL, null=True, blank=True, related_name="samples")
    kind = models.CharField(max_length=12, choices=KINDS)
    external_id = models.CharField(max_length=128)  # Health Connect record id: the deduplication key
    source = models.CharField(max_length=255)  # the app that wrote it to Health Connect (data origin package)
    start = models.DateTimeField()
    end = models.DateTimeField(null=True, blank=True)  # sleep only
    # The headline number, in the kind's unit (UNITS): sleep and exercise minutes, bpm, ms, grams, steps.
    value = models.PositiveIntegerField()
    # Exact or secondary values that don't fit an integer: hrv {"rmssd_ms"}, heart_rate {"min", "max"},
    # exercise {"exercise_type"}, daily kinds {"origins": [packages Health Connect aggregated]}.
    detail = models.JSONField(default=dict, blank=True)
    local_date = models.DateField()  # the night/day it belongs to, in the user's timezone (sleep: the wake-up date)
    last_modified = models.DateTimeField(null=True, blank=True)  # Health Connect's revision time, when sent
    imported_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-local_date", "-start"]
        constraints = [models.UniqueConstraint(fields=["user", "kind", "external_id"], name="one_sample_per_record")]
        indexes = [models.Index(fields=["user", "kind", "local_date"])]


UNITS = {"sleep": "minutes", "resting_hr": "bpm", "hrv": "ms", "weight": "g", "steps": "steps", "heart_rate": "bpm",
         "exercise": "minutes"}


class HealthPreferences(models.Model):
    """What the member chose to exchange. The phone also needs the matching Health Connect permission: both must be on.
    Sleep and resting heart rate start on, as before; everything added later starts off."""

    READ = ["sleep", "resting_hr", "hrv", "weight", "steps", "heart_rate", "exercise"]
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="health_prefs")
    read = models.JSONField(default=list)  # kinds the phone may send
    write_workouts = models.BooleanField(default=False)  # the phone may write Project12 workouts to Health Connect
    ai = models.JSONField(default=list)  # kinds an AI may see, on top of the coach's own health consent
    updated_at = models.DateTimeField(auto_now=True)

    @classmethod
    def of(cls, user):
        return cls.objects.get_or_create(user=user, defaults={"read": ["sleep", "resting_hr"], "ai": ["sleep", "resting_hr"]})[0]


class WorkoutExport(models.Model):
    """One Project12 workout as written to Health Connect. client_record_id is random and stored, so it is stable,
    opaque and different for every account; version rises whenever what the phone should write changes (including
    deletion), which is what Health Connect's upsert compares."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="workout_exports")
    session = models.OneToOneField("training.ScheduledSession", on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="health_export")
    client_record_id = models.CharField(max_length=64, unique=True)
    version = models.PositiveBigIntegerField(default=1)
    fingerprint = models.CharField(max_length=64)  # sha256 of the payload last given this version
    deleted = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["pk"]
