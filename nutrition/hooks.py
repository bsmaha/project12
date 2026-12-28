"""What nutrition adds to the shared day, its reminders and the member's own data. Called from wellness.services, which has
already checked that the module is on where that matters."""
from django.urls import reverse

from . import services
from .ingredients import number, parse_line


def prepare(user, day):
    """Repeating meals write their entries before a page or a reminder reads them."""
    services.ensure(user, day)


def portion(meal):
    return f"{number(meal.amount)} {meal.unit}".strip() if meal.amount else ""


def describe(user, entries, rows):
    """Add what a meal has beyond a title and a time to its row on Today and the day page."""
    today, prefs = user.profile.today(), services.preferences(user)
    found = {e.pk: e for e in services.meals(user).filter(pk__in=[e.pk for e in entries if e.module == "nutrition"])}
    for row in rows:
        entry = found.get(row["pk"])
        if entry is None:
            continue
        meal, recipe = services.meal_of(entry), services.recipe_of(entry, today)
        row["url"] = reverse("nutrition:meal", args=[entry.pk])
        row["kind_label"] = " · ".join(filter(None, [meal.label or "Meal", portion(meal)]))
        if meal.instead:
            row["kind_label"] += f" · Had instead: {meal.instead}"
        if recipe and recipe["instructions"] and row["open"]:
            row["detail"] = recipe["instructions"]
        row["warning"] = ", ".join(services.avoided_in(prefs, entry.title, recipe))
    return rows


def edit_url(entry):
    """Only entries with a meal of their own; the short form handles the rest."""
    return reverse("nutrition:edit", args=[entry.pk]) if services.meal_of(entry).pk else ""


def delete(user, pk):
    services.delete_meal(user, pk)


def undone(entry):
    services.undone(entry)


def refills(user, shopping):
    """Names of supplements the member marked for refill that aren't on the list yet, while supplements are on. Only a name is
    offered: how much to buy is the member's own business. What "Add" stores is what `ingredients` reads from it."""
    from supplements import services as supplements
    from wellness.services import enabled
    if supplements.MODULE not in enabled(user):
        return []
    there = {i.key for i in shopping.items.all()} if shopping else set()
    names = dict.fromkeys(r["name"] for r in supplements.refills(user))
    return [n for n in names if (line := parse_line(n)) and line.key and line.key not in there]


def stored(user):
    return services.stored(user)


def delete_all(user):
    return services.delete_all(user)


def export(user):
    return services.export(user)


def meal_row(meal):
    return services.meal_row(meal)
