import zoneinfo

from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.db import models
from django.utils import timezone


class UserManager(BaseUserManager):
    def create_user(self, email, password=None, **extra):
        email = self.normalize_email(email).strip().lower()
        user = self.model(email=email, **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra):
        extra.setdefault("is_staff", True)
        extra.setdefault("is_superuser", True)
        extra.setdefault("display_name", "Admin")
        extra.setdefault("email_verified_at", timezone.now())
        return self.create_user(email, password, **extra)


class User(AbstractBaseUser, PermissionsMixin):
    email = models.EmailField(unique=True)
    display_name = models.CharField(max_length=60)
    email_verified_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    date_joined = models.DateTimeField(default=timezone.now)

    USERNAME_FIELD = "email"
    EMAIL_FIELD = "email"
    REQUIRED_FIELDS = ["display_name"]
    objects = UserManager()

    def __str__(self):
        return f"user {self.pk}"

    def save(self, *args, **kwargs):
        self.email = (self.email or "").strip().lower()
        super().save(*args, **kwargs)


EQUIPMENT_CHOICES = [
    ("high_bar", "High bar (pull-up bar)"),
    ("low_bar", "Low bar or railing at hip height"),
    ("rings", "Rings or suspension straps"),
    ("parallel_bars", "Parallel bars"),
    ("band", "Light resistance band"),
    ("dumbbell", "Light dumbbell"),
    ("step", "Sturdy step or box for foot support"),
]
EQUIPMENT_LABELS = dict(EQUIPMENT_CHOICES)
FOCUS_CHOICES = [("pullups", "Pull-ups"), ("full_body", "Pull-ups and full body"), ("program", "Own program")]
EXPERIENCE_CHOICES = [("new", "New to strength training"), ("returning", "Returning after a break"),
                      ("regular", "Train regularly now")]
WEEKDAYS = [("mon", "Mon"), ("tue", "Tue"), ("wed", "Wed"), ("thu", "Thu"), ("fri", "Fri"), ("sat", "Sat"), ("sun", "Sun")]
WEEKDAY_CODES = [c for c, _ in WEEKDAYS]


class Profile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="profile")
    timezone = models.CharField(max_length=64, default="UTC")
    current_pullups = models.PositiveSmallIntegerField(default=0)
    pullups_known = models.BooleanField(default=True)  # False = "not sure": treated as unknown, never as zero
    experience = models.CharField(max_length=10, default="new", choices=EXPERIENCE_CHOICES)
    goal_pullups = models.PositiveSmallIntegerField(default=12)
    target_date = models.DateField(null=True, blank=True)
    session_minutes = models.PositiveSmallIntegerField(default=15)
    strength_days = models.CharField(max_length=40, default="mon,wed,fri")
    equipment = models.JSONField(default=list, blank=True)
    # Indoor alternatives (#44). None = not set up. The plan is always built from `equipment`, never from this list.
    indoor_equipment = models.JSONField(null=True, default=None, blank=True)
    indoor_weights = models.BooleanField(default=False)  # the weights and bench in `strength_gear` can be used indoors
    gentle_start = models.BooleanField(default=False)
    # Optional, private, never exported unless the person asks for "notes and limitations".
    safety_answers = models.JSONField(default=dict, blank=True)
    # Optional full-body training (#29). "pullups" is the original plan; the other needs the `strength` module on.
    training_focus = models.CharField(max_length=10, default="pullups", choices=FOCUS_CHOICES)
    strength_gear = models.JSONField(default=dict, blank=True)  # listed weights and bench: training/loads.py
    onboarded_at = models.DateTimeField(null=True, blank=True)
    # Pain or illness pauses progression until the person reviews and resumes.
    paused_at = models.DateTimeField(null=True, blank=True)
    pause_reason = models.CharField(max_length=20, blank=True)
    support_seen_at = models.DateTimeField(null=True, blank=True)
    reminder_enabled = models.BooleanField(default=False)
    reminder_time = models.TimeField(default="07:30")

    def __str__(self):
        return f"profile {self.user_id}"

    @property
    def tz(self):
        try:
            return zoneinfo.ZoneInfo(self.timezone)
        except Exception:  # noqa: BLE001 - an unknown zone falls back to UTC
            return zoneinfo.ZoneInfo("UTC")

    def local_now(self):
        return timezone.now().astimezone(self.tz)

    def today(self):
        return self.local_now().date()

    @property
    def strength_day_list(self):
        return [d for d in self.strength_days.split(",") if d in WEEKDAY_CODES]

    @property
    def full_body(self):
        """The plan may include full-body exercises: the member chose them, or follows their own program (#66), and this server has them released."""
        from training.stages import full_body_released
        return self.training_focus in ("full_body", "program") and full_body_released()

    @property
    def has(self):
        from training import loads
        return set(self.equipment or []) | (loads.codes(self.strength_gear) if self.full_body else set())

    def has_at(self, place):
        """What can be used in a session done at `place` (ScheduledSession.place): the plan's equipment, the indoor list,
        or nothing at all for a bodyweight session."""
        from training import loads
        if place == "indoor":
            return set(self.indoor_equipment or []) | (
                loads.codes(self.strength_gear) if self.full_body and self.indoor_weights else set())
        return set() if place else self.has


class EmailDelivery(models.Model):
    """One row per email we decided to send. The unique key makes reminder runs idempotent."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="email_deliveries")
    kind = models.CharField(max_length=20)
    key = models.CharField(max_length=120, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.CharField(max_length=200, blank=True)


class TermsAcceptance(models.Model):
    """One row per acceptance of a version of the Terms of Use (with the assumption of risk and Safety guidance).
    History is kept: a new version adds a row, nothing is overwritten. Only the version and time are stored."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="terms_acceptances")
    version = models.CharField(max_length=20)
    accepted_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-accepted_at"]
        constraints = [models.UniqueConstraint(fields=["user", "version"], name="uniq_terms_acceptance")]
