"""The optional alcohol journal (#79, docs/ALCOHOL.md). Only what happened is stored: nothing here is planned, so none of it is
a wellness.DayEntry. A day has an AlcoholFreeDay, or any number of episodes, or neither, which means nothing was recorded."""
from django.conf import settings
from django.db import models
from django.db.models import F, Q


class DrinkFields(models.Model):
    """What was in the glass. Anything the member doesn't know stays empty and is never filled in for them."""

    KINDS = [("wine", "Wine"), ("beer", "Beer or cider"), ("spirits", "Spirits"), ("mixed", "Mixed drink"), ("other", "Other")]
    UNITS = [("ml", "ml"), ("fl_oz", "US fl oz")]

    kind = models.CharField(max_length=10, choices=KINDS)
    name = models.CharField(max_length=80, blank=True)
    amount = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True)  # as entered, in `unit`; null = not known
    unit = models.CharField(max_length=5, choices=UNITS, default="ml")
    abv = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)  # percent; null = not known, 0 = alcohol-free drink
    energy_kcal = models.PositiveSmallIntegerField(null=True, blank=True)  # the whole drink, typed in by the member

    class Meta:
        abstract = True


class Episode(DrinkFields):
    """One drink, or one sitting of the same drink. It belongs to the local day it started on, also when it ended after midnight."""

    TAGS = [("social", "Social"), ("dinner", "Dinner"), ("relaxing", "Relaxing"), ("celebration", "Celebration"),
            ("stress", "Stress"), ("habit", "Habit")]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="alcohol_episodes")
    date = models.DateField()  # the day of started_at in `timezone`
    timezone = models.CharField(max_length=64)  # the member's when they entered it; moving later never moves the day
    started_at = models.DateTimeField()
    finished_at = models.DateTimeField(null=True, blank=True)  # null = not known
    notes = models.CharField(max_length=500, blank=True)
    tags = models.JSONField(default=list, blank=True)  # codes from TAGS
    # The meal this drink's energy is already counted in. Kept here only: nothing is ever written to the meal.
    meal = models.ForeignKey("wellness.DayEntry", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    form_key = models.UUIDField(null=True, blank=True)  # the form that added it: sending it twice adds one
    revision = models.PositiveIntegerField(default=1)  # goes up with each change; a form about an older one is refused
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["started_at", "pk"]
        indexes = [models.Index(fields=["user", "date"])]
        constraints = [
            models.UniqueConstraint(fields=["user", "form_key"], name="one_episode_per_form"),
            models.CheckConstraint(condition=Q(finished_at__isnull=True) | Q(finished_at__gt=F("started_at")), name="episode_ends_after_start"),
            models.CheckConstraint(condition=Q(amount__isnull=True) | Q(amount__gt=0), name="episode_amount_positive"),
            models.CheckConstraint(condition=Q(abv__isnull=True) | Q(abv__gte=0, abv__lte=100), name="episode_abv_percent"),
        ]

    def __str__(self):
        return f"episode {self.pk}"


class Preferences(models.Model):
    """How the member likes the form. No row means millilitres."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="alcohol_preferences")
    unit = models.CharField(max_length=5, choices=DrinkFields.UNITS, default="ml")


class AlcoholFreeDay(models.Model):
    """The member said that they drank no alcohol on this day. Never written because nothing was recorded."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="alcohol_free_days")
    date = models.DateField()
    declared_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["date"]
        constraints = [models.UniqueConstraint(fields=["user", "date"], name="one_alcohol_free_day")]

    def __str__(self):
        return f"alcohol-free day {self.pk}"


class Favorite(DrinkFields):
    """A shortcut that fills in the form. It never records anything by itself."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="alcohol_favorites")

    class Meta:
        ordering = ["kind", "name", "pk"]

    def __str__(self):
        return f"favorite {self.pk}"
