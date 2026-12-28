from django.conf import settings
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower

from .catalog import GROUPS, METRICS


class CustomMeasure(models.Model):
    """Something the member named, always in the one unit they gave it. Units are never converted or guessed."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="custom_measures")
    name = models.CharField(max_length=60)
    unit = models.CharField(max_length=20)
    screening = models.BooleanField(default=False)  # listed with the screening results instead of the body measurements

    class Meta:
        ordering = ["name", "pk"]
        constraints = [models.UniqueConstraint("user", Lower("name"), "unit", "screening", name="one_custom_measure")]


class Reading(models.Model):
    """One value the member entered. Weight copied from Health Connect stays a HealthSample and is only shown beside these.

    The date and time are the member's wall clock, as in DayEntry. Nothing is stored for a value that wasn't entered."""

    FASTING = [("", "Not stated"), ("yes", "Fasting"), ("no", "Not fasting")]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="readings")
    metric = models.CharField(max_length=20, blank=True, choices=[(m.code, m.label) for m in METRICS])  # empty = custom
    custom = models.ForeignKey(CustomMeasure, on_delete=models.CASCADE, null=True, blank=True, related_name="readings")
    value = models.DecimalField(max_digits=10, decimal_places=3)
    value2 = models.DecimalField(max_digits=10, decimal_places=3, null=True, blank=True)  # diastolic; null = not entered
    unit = models.CharField(max_length=20)  # as entered; never rewritten when the display unit changes
    date = models.DateField()
    time = models.TimeField(null=True, blank=True)
    source = models.CharField(max_length=80, blank=True)  # the member's words: "home scale", "clinic"
    note = models.CharField(max_length=300, blank=True)
    fasting = models.CharField(max_length=3, blank=True, choices=FASTING)
    reported_range = models.CharField(max_length=80, blank=True)  # copied from the report as written, never interpreted
    # The reminder this value answered. Undoing or deleting the reminder never touches the value.
    entry = models.ForeignKey("wellness.DayEntry", on_delete=models.SET_NULL, null=True, blank=True, related_name="readings")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["date", models.F("time").asc(nulls_first=True), "pk"]
        indexes = [models.Index(fields=["user", "metric", "date"])]
        constraints = [
            models.CheckConstraint(condition=Q(metric="", custom__isnull=False) | (~Q(metric="") & Q(custom__isnull=True)),
                                   name="reading_metric_or_custom"),
        ]

    def __str__(self):
        return f"reading {self.pk} {self.date}"


class Cadence(models.Model):
    """How often the member wants to be reminded to measure. It only writes planned DayEntry rows; see services.extend."""

    UNITS = [("days", "days"), ("weeks", "weeks"), ("months", "months")]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="measurement_cadences")
    title = models.CharField(max_length=80)
    group = models.CharField(max_length=20, choices=list(GROUPS.items()))  # which form "Add values" opens
    every = models.PositiveSmallIntegerField()
    unit = models.CharField(max_length=6, choices=UNITS)
    start = models.DateField()
    time = models.TimeField(null=True, blank=True)
    generated_to = models.DateField(null=True, blank=True)  # entries exist up to here, so a day is written once
    removed = models.JSONField(default=list)  # days whose entry the member deleted: never written again

    class Meta:
        ordering = ["title", "pk"]


class DisplayUnits(models.Model):
    """The units the member chose to see. Absent = the unit they last entered."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="display_units")
    units = models.JSONField(default=dict)  # {catalog unit_key: unit}
