"""Meals, recipes and one shopping list (#26). A planned meal's day, time, title, note and status live in wellness.DayEntry,
like every other entry; the models here only hold what a meal adds to that."""
from django.conf import settings
from django.core.validators import MaxValueValidator
from django.db import models
from django.db.models import Q

from .ingredients import CATEGORIES

EVERY = [(0, "Doesn't repeat"), (1, "Every day"), (7, "Every week"), (14, "Every 2 weeks")]


class Recipe(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="recipes")
    title = models.CharField(max_length=80)
    servings = models.PositiveSmallIntegerField(default=1)
    minutes = models.PositiveSmallIntegerField(null=True, blank=True)
    ingredients = models.TextField(blank=True)  # one per line, as typed; read by ingredients.parse
    instructions = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["title", "pk"]

    def __str__(self):
        return f"recipe {self.pk}"

    def copy(self):
        return {f: getattr(self, f) for f in ("title", "servings", "minutes", "ingredients", "instructions")}


class MealFields(models.Model):
    label = models.CharField(max_length=30, blank=True)  # Breakfast, Lunch, Dinner, Snack or the member's own
    amount = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)  # the member's own portion
    unit = models.CharField(max_length=20, blank=True)
    recipe = models.ForeignKey(Recipe, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    cook_for = models.PositiveSmallIntegerField(null=True, blank=True)  # servings to shop for; none = the recipe as written, 0 = leftovers
    adaptation = models.CharField(max_length=300, blank=True)  # what changes for others at the table
    # The recipe as it was when the meal became history or the recipe was deleted. See services.recipe_of.
    kept_recipe = models.JSONField(null=True, blank=True)

    class Meta:
        abstract = True


class MealRepeat(MealFields):
    """Writes the same meal on future days. Each day is its own entry, so changing the repeat never changes the past."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="meal_repeats")
    title = models.CharField(max_length=80)
    time = models.TimeField(null=True, blank=True)
    note = models.CharField(max_length=300, blank=True)
    start = models.DateField()
    every = models.PositiveSmallIntegerField(choices=EVERY[1:])  # days
    until = models.DateField(null=True, blank=True)  # last day, inclusive
    written_to = models.DateField()  # entries exist up to here; a day deleted before it stays deleted

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(every__gt=0), name="meal_repeat_every_positive")]


FIGURES = ["energy_kcal", "protein_g", "carbs_g", "fat_g"]


class Meal(MealFields):
    """What a nutrition DayEntry has beyond a title and a time. Entries added with the short form have none until edited."""

    entry = models.OneToOneField("wellness.DayEntry", on_delete=models.CASCADE, related_name="meal")
    repeat = models.ForeignKey(MealRepeat, on_delete=models.SET_NULL, null=True, blank=True, related_name="meals")
    changed = models.BooleanField(default=False)  # this day was edited on its own: later edits of the repeat leave it alone
    instead = models.CharField(max_length=80, blank=True)  # what was eaten in its place, when done
    eaten = models.TextField(max_length=1000, blank=True)  # what was on the plate, one thing per line, when done
    # Typed in by the member, or an AI's guess from a photo that they approved (`estimated`). Never added up or compared with
    # a target. Only the member makes an estimate a value of their own.
    energy_kcal = models.PositiveIntegerField(null=True, blank=True, validators=[MaxValueValidator(20000)])
    protein_g = models.DecimalField(max_digits=6, decimal_places=1, null=True, blank=True)
    carbs_g = models.DecimalField(max_digits=6, decimal_places=1, null=True, blank=True)
    fat_g = models.DecimalField(max_digits=6, decimal_places=1, null=True, blank=True)
    estimated = models.BooleanField(default=False)
    form_key = models.UUIDField(null=True, blank=True, db_index=True)  # the form that added it: sending it twice adds one meal


class FoodPreferences(models.Model):
    """Exists only while the member has opted in. Opting out deletes it."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="food_preferences")
    avoid = models.CharField(max_length=500, blank=True)
    likes = models.CharField(max_length=500, blank=True)


class ShoppingList(models.Model):
    """One per member, for a range of days."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="shopping_list")
    start = models.DateField()
    end = models.DateField()
    eaten_before = models.JSONField(default=list)  # entries already eaten when their day came onto the list: nothing to buy


class ShoppingItem(models.Model):
    STATES = [("need", "To buy"), ("bought", "Bought"), ("have", "Already have")]

    list = models.ForeignKey(ShoppingList, on_delete=models.CASCADE, related_name="items")
    key = models.CharField(max_length=80)
    group = models.CharField(max_length=10, blank=True)  # the unit it adds up in, see ingredients.UNITS
    name = models.CharField(max_length=80)
    amount = models.DecimalField(max_digits=20, decimal_places=4, null=True)  # in the group's base unit
    covered = models.DecimalField(max_digits=20, decimal_places=4, null=True)  # how much of it was bought or already there
    state = models.CharField(max_length=6, choices=STATES, default="need")
    manual = models.BooleanField(default=False)

    class Meta:
        ordering = ["key", "group", "pk"]
        constraints = [models.UniqueConstraint(fields=["list", "key", "group"], condition=Q(manual=False), name="one_item_per_ingredient")]


class ItemCategory(models.Model):
    """Where the member moved an ingredient to, remembered for the next list."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="item_categories")
    key = models.CharField(max_length=80)
    category = models.CharField(max_length=10, choices=CATEGORIES)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "key"], name="one_category_per_ingredient")]
