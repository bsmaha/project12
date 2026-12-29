import datetime as dt

from django import forms

from wellness.forms import RANGE_DAYS, RecordedForm

from . import ingredients, services
from .models import EVERY, FIGURES, Recipe

LABELS = ["Breakfast", "Lunch", "Dinner", "Snack"]
UNITS = ["servings", "g", "ml", "cups", "pieces", "slices"]
MAX_SHOP_DAYS = 31
MAX_LINES = 100


def _input(kind, fmt):
    widget = {"date": forms.DateInput, "time": forms.TimeInput}[kind]
    return widget(format=fmt, attrs={"type": kind})


def day_field(**kw):
    return forms.DateField(widget=_input("date", "%Y-%m-%d"), error_messages={"required": "Choose a day.", "invalid": "Choose a day."}, **kw)


class MealForm(forms.Form):
    """Plan a meal, or change a planned one."""

    label = forms.ChoiceField(choices=[(x, x) for x in LABELS] + [("other", "Other")],
                              error_messages={"required": "Choose which meal it is.", "invalid_choice": "Choose which meal it is."})
    own_label = forms.CharField(label="Your own name for it (if Other)", max_length=30, required=False)
    recipe = forms.ModelChoiceField(Recipe.objects.none(), label="Recipe (optional)", required=False, empty_label="No recipe",
                                    error_messages={"invalid_choice": "Choose one of your recipes."})
    title = forms.CharField(label="What", max_length=80, required=False, help_text="Leave empty to use the recipe's name.")
    date = day_field(label="Day")
    time = forms.TimeField(label="Time (optional)", required=False, widget=_input("time", "%H:%M"))
    amount = forms.DecimalField(label="Your portion (optional)", max_digits=6, decimal_places=2, min_value=0, required=False,
                                widget=forms.NumberInput(attrs={"inputmode": "decimal", "step": "any"}))
    unit = forms.CharField(label="Portion unit", max_length=20, required=False,
                           widget=forms.TextInput(attrs={"list": "p12-units", "placeholder": "servings, g, pieces"}))
    cook_for = forms.IntegerField(label="Servings to shop for (optional)", min_value=0, max_value=100, required=False,
                                  help_text="Empty means the recipe as written. 0 means leftovers: nothing to buy.")
    adaptation = forms.CharField(label="Changes for others at the table (optional)", max_length=300, required=False,
                                 widget=forms.TextInput(attrs={"placeholder": "Sauce on the side for the kids"}))
    note = forms.CharField(label="Note (optional)", max_length=300, required=False)
    every = forms.TypedChoiceField(label="Repeat", choices=EVERY, coerce=int, required=False, empty_value=0)
    form_key = forms.UUIDField(required=False, widget=forms.HiddenInput)

    def __init__(self, user, *args, entry=None, later=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.today, self.entry, self.later = user.profile.today(), entry, later
        prefs = services.preferences(user)

        def name(recipe):
            avoided = services.avoided_in(prefs, recipe.title, recipe.copy())
            return f"{recipe.title} (mentions {', '.join(avoided)})" if avoided else recipe.title
        self.fields["recipe"].queryset = Recipe.objects.filter(user=user)
        self.fields["recipe"].label_from_instance = name
        self.units = UNITS

    @classmethod
    def initial_for(cls, entry):
        meal = services.meal_of(entry)
        known = meal.label in LABELS
        return {"label": meal.label if known else "other", "own_label": "" if known else meal.label, "recipe": meal.recipe_id,
                "every": meal.repeat.every if meal.repeat else 0, **{f: getattr(entry, f) for f in ("title", "date", "time", "note")},
                **{f: getattr(meal, f) for f in ("unit", "cook_for", "adaptation")},
                "amount": ingredients.number(meal.amount) if meal.amount else None}

    def clean_date(self):
        day = self.cleaned_data["date"]
        if abs((day - self.today).days) > RANGE_DAYS:
            raise forms.ValidationError("Choose a day within a year of today.")
        if self.later and day < self.today:
            raise forms.ValidationError("Choose today or later to change this and the later days.")
        return day

    def clean(self):
        data = super().clean()
        if data.get("label") == "other":
            data["label"] = data.get("own_label") or ""
        if self.entry and data.get("recipe"):  # a new recipe brings its name, unless the member typed another
            old = services.meal_of(self.entry).recipe
            if old and old != data["recipe"] and data.get("title") == old.title:
                data["title"] = data["recipe"].title
        if not data.get("title"):
            if data.get("recipe"):
                data["title"] = data["recipe"].title
            elif "title" not in self.errors:
                self.add_error("title", "Say what it is, or choose a recipe.")
        if not data.get("amount"):
            data["amount"] = None
        return data


class EatenForm(RecordedForm):
    """Correct a recorded meal: when, what was eaten instead, a note, and nutrition figures if the member wants to keep any."""

    instead = forms.CharField(label="Ate something else (optional)", max_length=80, required=False)
    eaten = forms.CharField(label="What you ate (optional)", max_length=1000, required=False, widget=forms.Textarea(attrs={"rows": 4}),
                            help_text="One thing per line, with how much if you know it.")
    energy_kcal = forms.IntegerField(label="Energy, kcal", min_value=0, max_value=20000, required=False)
    protein_g = forms.DecimalField(label="Protein, g", min_value=0, max_digits=6, decimal_places=1, required=False)
    carbs_g = forms.DecimalField(label="Carbohydrate, g", min_value=0, max_digits=6, decimal_places=1, required=False)
    fat_g = forms.DecimalField(label="Fat, g", min_value=0, max_digits=6, decimal_places=1, required=False)
    estimated = forms.BooleanField(label="These figures are an estimate", required=False)

    def __init__(self, profile, entry, *args, **kwargs):
        meal = services.meal_of(entry)
        at = entry.done_at.astimezone(profile.tz) if entry.done_at else None
        initial = {"note": entry.note, "done_date": at and at.date(), "done_time": at and at.time(),
                   **{f: getattr(meal, f) for f in services.ACTUAL}, **(kwargs.pop("initial", None) or {})}
        super().__init__(profile, entry, *args, initial=initial, **kwargs)
        self.fields["note"].label = "Note (optional)"
        if entry.status != "done":
            for f in services.ACTUAL:
                del self.fields[f]
        else:
            self.fields["done_date"].widget, self.fields["done_date"].label = _input("date", "%Y-%m-%d"), "Eaten on"
            self.fields["done_time"].widget, self.fields["done_time"].label = _input("time", "%H:%M"), "At"

    def figures(self):
        return [self[f] for f in FIGURES if f in self.fields]

    def actual(self):
        out = {f: self.cleaned_data[f] for f in services.ACTUAL if f in self.fields}
        if out and all(out[f] is None for f in FIGURES):
            out["estimated"] = False  # of nothing
        return out


class RecipeForm(forms.ModelForm):
    class Meta:
        model = Recipe
        fields = ["title", "servings", "minutes", "ingredients", "instructions"]
        labels = {"title": "Name", "servings": "Servings it makes", "minutes": "Minutes to make (optional)",
                  "ingredients": "Ingredients (optional)", "instructions": "How to make it (optional)"}
        help_texts = {"ingredients": "One per line, amount first: 400 g chickpeas, 1/2 tsp salt, 2 eggs."}
        widgets = {"ingredients": forms.Textarea(attrs={"rows": 8, "maxlength": 5000}),
                   "instructions": forms.Textarea(attrs={"rows": 8, "maxlength": 8000})}
        error_messages = {"title": {"required": "Give it a short name."}}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["servings"] = forms.IntegerField(label="Servings it makes", min_value=1, max_value=100)
        self.fields["minutes"] = forms.IntegerField(label="Minutes to make (optional)", min_value=1, max_value=2880, required=False)
        self.fields["ingredients"].max_length, self.fields["instructions"].max_length = 5000, 8000

    def _limited(self, name, limit):
        text = self.cleaned_data[name]
        if len(text) > limit:
            raise forms.ValidationError(f"Keep it under {limit} characters.")
        return text

    def clean_ingredients(self):
        text = self._limited("ingredients", 5000)
        if len(ingredients.parse(text)) > MAX_LINES:
            raise forms.ValidationError(f"Keep it under {MAX_LINES} ingredients.")
        return text

    def clean_instructions(self):
        return self._limited("instructions", 8000)


class CopyWeekForm(forms.Form):
    start = forms.DateField(widget=forms.HiddenInput)
    target = day_field(label="To the week of")
    weeks = forms.IntegerField(label="For how many weeks", min_value=1, max_value=8)

    def __init__(self, today, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.today = today

    def clean(self):
        data = super().clean()
        for f in ("start", "target"):
            if data.get(f):
                if abs((data[f] - self.today).days) > RANGE_DAYS:
                    raise forms.ValidationError("Choose a week within a year of today.")
                data[f] -= dt.timedelta(days=data[f].weekday())
        if data.get("start") and data.get("target") and data.get("weeks") and (
                data["target"] <= data["start"] < data["target"] + dt.timedelta(weeks=data["weeks"])):
            raise forms.ValidationError("Choose a different week to copy to.")
        return data


class RangeForm(forms.Form):
    start = day_field(label="From")
    end = day_field(label="To")

    def __init__(self, today, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.today = today

    def clean(self):
        data = super().clean()
        start, end = data.get("start"), data.get("end")
        if start and end:
            if end < start:
                raise forms.ValidationError("The last day is before the first.")
            if (end - start).days >= MAX_SHOP_DAYS:
                raise forms.ValidationError(f"Choose at most {MAX_SHOP_DAYS} days.")
            if abs((start - self.today).days) > RANGE_DAYS or abs((end - self.today).days) > RANGE_DAYS:
                raise forms.ValidationError("Choose days within a year of today.")
        return data


class PreferencesForm(forms.Form):
    avoid = forms.CharField(label="Foods you avoid, including allergies", max_length=500, required=False,
                            widget=forms.Textarea(attrs={"rows": 3}), help_text="Separate them with commas: peanut, shellfish, celery.")
    likes = forms.CharField(label="What you like or how you eat", max_length=500, required=False,
                            widget=forms.Textarea(attrs={"rows": 3}), help_text="A note to yourself, shown when you plan a meal.")
