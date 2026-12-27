from django.conf import settings
from django.db import models
from django.db.models import Q

from .modules import BY_CODE, MODULES


class ModuleSetting(models.Model):
    """One member's choice for one optional module. No row means off, for new and existing accounts alike."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="module_settings")
    module = models.CharField(max_length=20, choices=[(m.code, m.label) for m in MODULES])
    enabled = models.BooleanField(default=False)
    reminders = models.BooleanField(default=False)  # counted in the daily email; a separate opt-in, cleared when turned off
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "module"], name="one_setting_per_module")]


class DayEntry(models.Model):
    """One planned thing on one local day (a meal, a supplement, a measurement or photo reminder) and what happened to it.

    Workouts are not stored here: ScheduledSession stays their only record. The planned date and time are the member's
    wall clock, so a clock change never moves them; `done_at` is the actual moment, in UTC, set only by the member."""

    STATUSES = [("planned", "Planned"), ("done", "Done"), ("skipped", "Skipped")]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="day_entries")
    module = models.CharField(max_length=20, choices=[(m.code, m.entry) for m in MODULES if m.entry])
    date = models.DateField()
    time = models.TimeField(null=True, blank=True)  # none = any time that day
    title = models.CharField(max_length=80)
    note = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=10, choices=STATUSES, default="planned")
    done_at = models.DateTimeField(null=True, blank=True)
    # Empty = added by hand. A module's own schedule writes a stable key here (e.g. "schedule:12:2027-01-04"), so
    # generating the same day twice can't add the entry twice.
    origin = models.CharField(max_length=80, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["date", models.F("time").asc(nulls_last=True), "pk"]
        indexes = [models.Index(fields=["user", "date"])]
        constraints = [
            models.UniqueConstraint(fields=["user", "module", "origin"], condition=~Q(origin=""), name="one_entry_per_origin"),
            models.CheckConstraint(condition=Q(status="done", done_at__isnull=False) | (~Q(status="done") & Q(done_at__isnull=True)),
                                   name="done_has_time"),
        ]

    def __str__(self):
        return f"entry {self.pk} {self.date}"

    @property
    def kind_label(self):
        return BY_CODE[self.module].entry
