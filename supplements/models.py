import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q

from wellness.models import DayEntry

from . import units


class Supplement(models.Model):
    """One product as the member describes it, and when they plan to take it. Nothing here is suggested or checked."""

    REPEATS = [("daily", "Every day"), ("weekdays", "On chosen weekdays"), ("interval", "Every few days"), ("once", "Once, on the start day")]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="supplements")
    key = models.UUIDField(default=uuid.uuid4)  # from the add form, so sending it twice adds one supplement
    name = models.CharField(max_length=80)
    form = models.CharField(max_length=10, choices=units.FORMS)  # also the unit that quantity and stock are counted in
    strength = models.DecimalField(max_digits=10, decimal_places=3, null=True, blank=True)  # in one unit of `form`
    strength_unit = models.CharField(max_length=12, choices=units.STRENGTHS, blank=True)
    quantity = models.DecimalField(max_digits=8, decimal_places=3)  # each time
    instructions = models.CharField(max_length=300, blank=True)
    notes = models.CharField(max_length=300, blank=True)

    repeat = models.CharField(max_length=10, choices=REPEATS, default="daily")
    weekdays = models.JSONField(default=list, blank=True)  # 0 = Monday
    every = models.PositiveSmallIntegerField(null=True, blank=True)  # days, counted from start_date
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)  # last day, inclusive
    slots = models.JSONField(default=list)  # "08:00" or a units.LABELS code
    planned_through = models.DateField()  # entries exist up to this day; planning only ever moves forward from it

    deleted_on = models.DateField(null=True, blank=True)  # the last day an entry of that same day was deleted: don't plan it again

    stock = models.DecimalField(max_digits=10, decimal_places=3, null=True, blank=True)  # as counted at stock_at
    stock_at = models.DateTimeField(null=True, blank=True)
    refill = models.BooleanField(default=False)  # the member put it on their refill list
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["user", "key"], name="one_supplement_per_form"),
            models.CheckConstraint(condition=Q(quantity__gt=0), name="supplement_quantity_positive"),
            models.CheckConstraint(condition=Q(stock__isnull=True, stock_at__isnull=True) | Q(stock__isnull=False, stock_at__isnull=False),
                                   name="stock_has_a_count_time"),
        ]

    def __str__(self):
        return f"supplement {self.pk}"


class Dose(models.Model):
    """What a DayEntry meant when it was planned, copied so that later changes to the supplement never rewrite it."""

    entry = models.OneToOneField(DayEntry, on_delete=models.CASCADE, related_name="dose")
    supplement = models.ForeignKey(Supplement, on_delete=models.SET_NULL, null=True, related_name="doses")
    slot = models.CharField(max_length=20)
    form = models.CharField(max_length=10, choices=units.FORMS)
    strength = models.DecimalField(max_digits=10, decimal_places=3, null=True)
    strength_unit = models.CharField(max_length=12, blank=True)
    quantity = models.DecimalField(max_digits=8, decimal_places=3)  # planned
    instructions = models.CharField(max_length=300, blank=True)
    taken = models.DecimalField(max_digits=8, decimal_places=3, null=True, blank=True)  # actual; none = not known or not taken

    def __str__(self):
        return f"dose of entry {self.entry_id}"

    @property
    def detail(self):
        parts = [units.label(self.slot), units.amount(self.quantity, self.form), units.strength(self.strength, self.strength_unit, self.form)]
        if self.taken is not None and self.taken != self.quantity:
            parts.append(f"took {units.amount(self.taken, self.form)}")
        return " · ".join(p for p in parts if p)
