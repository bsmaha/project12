"""Planning meals on the shared day entries, and the shopping list made from them.

What is written once stays: a repeat writes one entry per day, and changing or stopping it only touches later days that are
still planned and weren't edited on their own. Every write first takes `lock`: it refuses while nutrition is off, and two tabs
can't write a day twice. Every row is looked up by its owner here, whatever the view already checked."""
import datetime as dt
from collections import Counter
from decimal import Decimal
from fractions import Fraction

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from wellness import services as wellness
from wellness.models import DayEntry

from . import ingredients
from .models import FIGURES, FoodPreferences, ItemCategory, Meal, MealFields, MealRepeat, Recipe, ShoppingItem, ShoppingList

AHEAD_DAYS = 42  # past the five weeks the Plan calendar shows
MAX_AHEAD_DAYS = 366
MAX_ITEMS = 300
MEAL_FIELDS = [f.name for f in MealFields._meta.get_fields()]
ENTRY_FIELDS = ["title", "time", "note"]


def lock(user):
    """Raises wellness.ModuleOff when nutrition is off."""
    wellness.require_on(user, "nutrition")


def meals(user):
    return DayEntry.objects.filter(user=user, module="nutrition").select_related("meal__recipe", "meal__repeat", "dose")


def meal_of(entry):
    """The entry's meal, or an empty unsaved one for an entry added with the short form."""
    try:
        return entry.meal
    except Meal.DoesNotExist:
        return Meal(entry=entry)


# ---- recipes: planned meals follow the recipe, history keeps the one that was used -------------------------------------

def is_history(entry, today):
    return entry.status != "planned" or entry.date < today


def recipe_of(entry, today):
    """The recipe to show for a meal, as a dict, or None. A past or recorded meal shows the recipe as it was then."""
    meal = meal_of(entry)
    if meal.kept_recipe and (meal.recipe is None or is_history(entry, today)):
        return meal.kept_recipe
    return meal.recipe.copy() if meal.recipe else None


def _keep(recipe, today, everywhere=False):
    """Before a recipe changes: copy it onto the meals that are history (or, before deletion, onto all of them)."""
    rows = Meal.objects.filter(recipe=recipe)
    history = ~Q(entry__status="planned") | Q(entry__date__lt=today)
    rows.filter(history, kept_recipe__isnull=True).update(kept_recipe=recipe.copy())
    if everywhere:
        rows.exclude(history).update(kept_recipe=recipe.copy())
        MealRepeat.objects.filter(recipe=recipe).update(kept_recipe=recipe.copy())


@transaction.atomic
def save_recipe(user, recipe, data):
    lock(user)
    today = user.profile.today()
    if recipe is None:
        return Recipe.objects.create(user=user, **data)
    recipe = Recipe.objects.get(pk=recipe.pk, user=user)
    _keep(recipe, today)
    if data["title"] != recipe.title:  # planned meals named after it follow
        DayEntry.objects.filter(meal__recipe=recipe, status="planned", date__gte=today, title=recipe.title).update(title=data["title"])
        MealRepeat.objects.filter(recipe=recipe, title=recipe.title).update(title=data["title"])
    for k, v in data.items():
        setattr(recipe, k, v)
    recipe.save()
    return recipe


@transaction.atomic
def delete_recipe(user, recipe):
    """Meals and repeats that use it keep a copy."""
    lock(user)
    recipe = Recipe.objects.get(pk=recipe.pk, user=user)
    _keep(recipe, user.profile.today(), everywhere=True)
    recipe.delete()


# ---- writing entries ---------------------------------------------------------------------------------------------------

def _entry(repeat, day):
    return DayEntry(user=repeat.user, module="nutrition", date=day, origin=f"repeat:{repeat.pk}:{day.isoformat()}",
                    **{f: getattr(repeat, f) for f in ENTRY_FIELDS})


def _meal(repeat, entry):
    return Meal(entry=entry, repeat=repeat, **{f: getattr(repeat, f) for f in MEAL_FIELDS})


def _write(repeat, days):
    entries = DayEntry.objects.bulk_create([_entry(repeat, day) for day in days])
    Meal.objects.bulk_create([_meal(repeat, e) for e in entries])


def _days(repeat, today, to, skip=()):
    """The repeat's days after written_to, up to and including `to`. Never a day that has already gone by."""
    last = min(to, repeat.until) if repeat.until else to
    first = max(repeat.written_to + dt.timedelta(days=1), today)
    steps = max(0, -((repeat.start - first).days // repeat.every))  # first occurrence on or after `first`
    day, days = repeat.start + dt.timedelta(days=steps * repeat.every), []
    while day <= last:
        if day not in skip:
            days.append(day)
        day += dt.timedelta(days=repeat.every)
    return days


def _extend(repeat, today, to, skip=()):
    if to <= repeat.written_to:
        return
    _write(repeat, _days(repeat, today, to, skip))
    repeat.written_to = to
    repeat.save(update_fields=["written_to"])


def _own_recipe(user, recipe):
    if recipe is not None and recipe.user_id != user.pk:
        raise Recipe.DoesNotExist


def ensure(user, day):
    """Make sure repeats have written their entries up to `day` (at most a year ahead). Cheap when they have."""
    today = user.profile.today()
    day = min(day, today + dt.timedelta(days=MAX_AHEAD_DAYS))
    behind = MealRepeat.objects.filter(user=user, written_to__lt=day).filter(Q(until__isnull=True) | Q(until__gt=today))
    if day < today or not behind.exists():
        return
    try:
        with transaction.atomic():
            lock(user)
            for repeat in behind:
                _extend(repeat, today, max(day, today + dt.timedelta(days=AHEAD_DAYS)))
    except wellness.ModuleOff:
        pass  # turned off while the page was loading: write nothing


def unwritten(user, day):
    """What `ensure` would add up to `day`, as unsaved entries with their meal. Writes nothing."""
    today, out = user.profile.today(), []
    for repeat in MealRepeat.objects.filter(user=user, written_to__lt=day).select_related("user", "recipe"):
        for d in _days(repeat, today, min(day, today + dt.timedelta(days=MAX_AHEAD_DAYS))):
            out.append(_entry(repeat, d))
            _meal(repeat, out[-1])  # sets entry.meal
    return out


def _start_repeat(user, entry, meal, every, to=None, skip=()):
    """Repeat a saved meal from its own day on."""
    repeat = MealRepeat.objects.create(user=user, start=entry.date, every=every, written_to=entry.date,
                                       **{f: getattr(entry, f) for f in ENTRY_FIELDS}, **{f: getattr(meal, f) for f in MEAL_FIELDS})
    entry.origin = f"repeat:{repeat.pk}:{entry.date.isoformat()}"
    entry.save(update_fields=["origin", "updated_at"])
    meal.repeat, meal.changed = repeat, False
    meal.save(update_fields=["repeat", "changed"])
    today = user.profile.today()
    _extend(repeat, today, max(today + dt.timedelta(days=AHEAD_DAYS), to or today), skip)


def _later(repeat, day, today):
    """The days a repeat may still change: planned, from `day` on but never before today, and not edited on their own
    or with a photo."""
    return DayEntry.objects.filter(meal__repeat=repeat, meal__changed=False, meal_photos__isnull=True, status="planned", date__gte=max(day, today))


def _refuse_past(today, *days):
    if min(days) < today:
        raise wellness.Refused("Days that have passed can only be changed one at a time.")


def _split(data):
    return {f: data[f] for f in ENTRY_FIELDS}, {f: data[f] for f in MEAL_FIELDS if f in data}


@transaction.atomic
def add_meal(user, data, every=0, form_key=None):
    lock(user)
    _own_recipe(user, data.get("recipe"))
    if form_key:
        sent = meals(user).filter(meal__form_key=form_key).first()
        if sent:
            return sent
    plan, extra = _split(data)
    entry = DayEntry.objects.create(user=user, module="nutrition", date=data["date"], **plan)
    meal = Meal.objects.create(entry=entry, form_key=form_key, **extra)
    if every:
        _start_repeat(user, entry, meal, every)
    return entry


@transaction.atomic
def edit_meal(user, pk, data, every=0, later=False):
    """Change a planned meal: only this day, or (later) this day and the ones after it. Returns None when it is no longer
    planned, and refuses `later` from or to a day that has passed. A repeat that moves to other days or another rhythm is ended the day before and a new one starts, so its past
    stays as it was; days recorded or edited on their own stay too."""
    lock(user)
    _own_recipe(user, data.get("recipe"))
    entry = DayEntry.objects.select_for_update().get(pk=pk, user=user, module="nutrition")
    if entry.status != "planned":
        return None
    meal, was, today = meal_of(entry), entry.date, user.profile.today()
    if data["date"] > today and entry.meal_photos.exists():
        raise wellness.Refused("This meal has a photo, so it already happened. Choose today or an earlier day.")
    repeat, old_recipe, old_title = meal.repeat, meal.recipe, entry.title
    if repeat and later:
        _refuse_past(today, was, data["date"])
    plan, extra = _split(data)
    for k, v in {**plan, "date": data["date"]}.items():
        setattr(entry, k, v)
    entry.save()
    for k, v in extra.items():
        setattr(meal, k, v)
    if meal.recipe != old_recipe or (meal.recipe and entry.date >= today) or (meal.recipe is None and entry.title != old_title):
        meal.kept_recipe = None  # a different meal now, or one that follows its recipe again
    meal.entry = entry
    meal.changed = bool(repeat) and not later
    meal.save()
    if repeat and not later:
        return entry
    if repeat is None:
        if every:
            _start_repeat(user, entry, meal, every)
        return entry
    others = _later(repeat, min(was, entry.date), today).exclude(pk=entry.pk)
    if every == repeat.every and entry.date == was:
        fields = {**extra, "kept_recipe": meal.kept_recipe}
        MealRepeat.objects.filter(pk=repeat.pk).update(**plan, **fields)
        ids = list(others.values_list("pk", flat=True))
        DayEntry.objects.filter(pk__in=ids).update(**plan)
        Meal.objects.filter(entry__in=ids).update(**fields)
        return entry
    others.delete()
    stays = set(DayEntry.objects.filter(meal__repeat=repeat, date__gte=entry.date).exclude(pk=entry.pk).values_list("date", flat=True))
    _end(repeat, min(was, entry.date))
    if every:
        _start_repeat(user, entry, meal, every, repeat.written_to, stays)
    else:
        entry.origin, meal.repeat = "", None
        entry.save(update_fields=["origin", "updated_at"])
        meal.save(update_fields=["repeat"])
    return entry


def _end(repeat, day):
    """No more entries from `day` on. The ones that stay there are meals of their own from now on."""
    Meal.objects.filter(repeat=repeat, entry__date__gte=day).update(repeat=None, changed=False)
    repeat.until = min(filter(None, [repeat.until, day - dt.timedelta(days=1)]))
    repeat.save(update_fields=["until"])


@transaction.atomic
def delete_meal(user, pk, later=False):
    lock(user)
    entry = DayEntry.objects.get(pk=pk, user=user, module="nutrition")
    repeat = meal_of(entry).repeat
    if entry.meal_photos.exists():  # deleting it here would leave their files in the member's Drive
        raise wellness.Refused("This meal has photos. Delete it here, and its photos go too.")
    if later and repeat:
        today = user.profile.today()
        _refuse_past(today, entry.date)
        _later(repeat, entry.date, today).exclude(pk=entry.pk).delete()
        _end(repeat, entry.date)
    entry.delete()


@transaction.atomic
def record_meal(user, pk, status, instead=""):
    """Eaten, skipped or back to planned, through the shared record. `instead` is what was eaten in its place."""
    lock(user)
    before = DayEntry.objects.select_for_update().get(pk=pk, user=user, module="nutrition").status
    entry = wellness.record(user, pk, status)
    if status == "done" and before == "planned" and instead:
        meal = meal_of(entry)
        meal.instead = instead
        meal.save()
    return entry


@transaction.atomic
def correct_meal(user, pk, note, done_at=None, actual=None):
    """Correct a recorded meal's note, time and what was eaten. Returns None when it is no longer recorded that way."""
    lock(user)
    entry = DayEntry.objects.select_for_update().get(pk=pk, user=user, module="nutrition")
    if entry.status != ("done" if done_at else "skipped"):
        return None
    entry.note, entry.done_at = note, done_at
    entry.save(update_fields=["note", "done_at", "updated_at"])
    if actual:
        meal = meal_of(entry)
        for k, v in actual.items():
            setattr(meal, k, v)
        meal.save()
    return entry


LOGGED = ["Breakfast", "Lunch", "Dinner", "Snack", "Meal"]


@transaction.atomic
def log_unplanned(user, label, form_key):
    """Something the member eats now without having planned it: an ordinary meal, already recorded. Sending the form twice adds one."""
    lock(user)
    now = timezone.now().astimezone(user.profile.tz)
    entry = add_meal(user, {"title": label, "label": label, "date": now.date(), "time": now.time().replace(second=0, microsecond=0), "note": ""},
                     form_key=form_key)
    return record_meal(user, entry.pk, "done") if entry.status == "planned" else entry


ACTUAL = ["instead", "eaten", *FIGURES, "estimated"]  # what a recorded meal has beyond its plan


def basis(entry):
    """The record as an AI's draft was made for it. Any change since, and the draft no longer fits."""
    meal = meal_of(entry)
    return [entry.status, entry.date.isoformat(), entry.title, entry.done_at and entry.done_at.isoformat(), *(_export_text(getattr(meal, f)) for f in ACTUAL)]


@transaction.atomic
def log_eaten(user, pk, done_at, actual):
    """Record what was eaten, as the member approved it. The plan stays as it was."""
    lock(user)
    if record_meal(user, pk, "done").status == "done":
        entry = DayEntry.objects.get(pk=pk, user=user)
        return correct_meal(user, pk, entry.note, done_at, actual)


def undone(entry):
    """A record was taken back: forget what was actually eaten, and follow the recipe again if the day isn't over. What was
    planned (portion, recipe, note) stays."""
    rows = Meal.objects.filter(entry=entry)
    rows.update(instead="", eaten="", estimated=False, **dict.fromkeys(FIGURES))
    if entry.date >= entry.user.profile.today():
        rows.filter(recipe__isnull=False).update(kept_recipe=None)


@transaction.atomic
def copy_week(user, start, target, weeks=1):
    """Copy the plan of the week from `start` onto `weeks` weeks from `target`, as separate meals. A meal that is already on
    the day and days that have gone by are left out, so copying twice adds nothing. Returns (copied, left out)."""
    lock(user)
    today = user.profile.today()
    ensure(user, max(start, target + dt.timedelta(weeks=weeks - 1)) + dt.timedelta(days=6))
    source = list(meals(user).filter(date__gte=start, date__lt=start + dt.timedelta(days=7)))
    copied = left_out = 0

    def same(e):
        return e.date, e.time, e.title.casefold(), meal_of(e).label.casefold()
    for week in range(weeks):
        shift = target - start + dt.timedelta(weeks=week)
        there = Counter(same(e) for e in meals(user).filter(date__gte=start + shift, date__lt=start + shift + dt.timedelta(days=7)))
        for e in source:
            old = meal_of(e)
            new = DayEntry(user=user, module="nutrition", date=e.date + shift, **{f: getattr(e, f) for f in ENTRY_FIELDS})
            wanted = (new.date, *same(e)[1:])
            if there[wanted] or new.date < today:
                there[wanted] = max(0, there[wanted] - 1)
                left_out += 1
                continue
            new.save()
            extra = {f: getattr(old, f) for f in MEAL_FIELDS}
            Meal.objects.create(entry=new, **{**extra, "kept_recipe": None if old.recipe else old.kept_recipe})
            copied += 1
    return copied, left_out


# ---- food preferences --------------------------------------------------------------------------------------------------

def preferences(user):
    return FoodPreferences.objects.filter(user=user).first()


@transaction.atomic
def set_preferences(user, on=True, **values):
    """Opt in, change what is written, or (on=False) opt out and delete it. Values are only kept once opted in."""
    lock(user)
    rows = FoodPreferences.objects.filter(user=user)
    if not on:
        rows.delete()
    elif values:
        rows.update(**values)
    else:
        FoodPreferences.objects.get_or_create(user=user)


def avoided_in(prefs, title, recipe):
    """The member's own avoid terms that this title or recipe mentions."""
    if not prefs or not prefs.avoid:
        return []
    return ingredients.mentions(f"{title}\n{recipe['title']}\n{recipe['ingredients']}" if recipe else title, prefs.avoid)


# ---- shopping list -----------------------------------------------------------------------------------------------------

def needs(user, start, end, eaten_only=False, eaten_before=()):
    """({(key, group): [name, amount]}, meals without ingredients) for the meals from start to end. Skipped meals and ones
    where something else was eaten need nothing. Ones eaten since the list was made still count, so what was bought adds up."""
    today = user.profile.today()
    found, without = {}, 0
    rows = meals(user).filter(date__gte=start, date__lte=end, status__in=["done"] if eaten_only else ["planned", "done"])
    for e in rows:
        meal = meal_of(e)
        if meal.instead or meal.cook_for == 0 or (e.status == "done" and e.pk in eaten_before):
            continue
        recipe = recipe_of(e, today)
        lines = ingredients.parse(recipe["ingredients"]) if recipe else []
        if not lines:
            without += 1
            continue
        scale = Fraction(meal.cook_for, recipe["servings"] or 1) if meal.cook_for else 1
        for line in lines:
            if not line.key:
                continue
            row = found.setdefault((line.key, line.group), [line.name, None])
            if line.amount is not None:
                row[1] = (row[1] or 0) + line.amount * scale
    return {k: (name, _stored(amount)) for k, (name, amount) in found.items()}, without


def _stored(amount):
    if amount is None:
        return None
    return max(Decimal(amount.numerator) / Decimal(amount.denominator), Decimal("0.0001")).quantize(Decimal("0.0001"))


@transaction.atomic
def make_list(user, start, end):
    """Make or update the list for a range. Items the member added stay. A ticked item stays ticked while what was ticked
    still covers the need; what meals before the new range used up no longer counts."""
    lock(user)
    ensure(user, end)
    shopping, new = ShoppingList.objects.get_or_create(user=user, defaults={"start": start, "end": end})
    used, apart = {}, start > shopping.end or end < shopping.start
    if start > shopping.start and not apart:
        used, _ = needs(user, shopping.start, start - dt.timedelta(days=1), True, shopping.eaten_before)
    eaten = meals(user).filter(status="done", date__gte=start, date__lte=end)
    if not (new or apart):  # on days that were on the list already, meals eaten since then still count
        eaten = eaten.filter(Q(date__lt=shopping.start) | Q(date__gt=shopping.end) | Q(pk__in=shopping.eaten_before))
    shopping.start, shopping.end, shopping.eaten_before = start, end, list(eaten.values_list("pk", flat=True))
    shopping.save()
    needed, _ = needs(user, start, end, eaten_before=shopping.eaten_before)
    existing = {(i.key, i.group): i for i in shopping.items.filter(manual=False)}
    for where, item in existing.items():
        if where not in needed:
            item.delete()
    for where, (name, amount) in needed.items():
        item = existing.get(where) or ShoppingItem(list=shopping, key=where[0], group=where[1])
        item.name, item.amount = name, amount
        if apart:
            item.state, item.covered = "need", None
        elif item.covered is not None:
            item.covered = max(Decimal(0), item.covered - (used.get(where, ("", None))[1] or 0)) or None
            if item.covered is None or item.covered < amount:
                item.state = "need"
            elif item.state == "need":
                item.state = "bought"
        item.save()
    return shopping


def out_of_date(shopping):
    needed, _ = needs(shopping.user, shopping.start, shopping.end, eaten_before=shopping.eaten_before)
    return {k: amount for k, (_name, amount) in needed.items()} != {
        (i.key, i.group): i.amount for i in shopping.items.filter(manual=False)}


@transaction.atomic
def set_item(user, item, state):
    if state not in dict(ShoppingItem.STATES):
        raise ValueError(state)
    lock(user)
    item = ShoppingItem.objects.get(pk=item.pk, list__user=user)
    if state != item.state:
        item.state, item.covered = state, item.amount if state != "need" else None
        item.save(update_fields=["state", "covered"])


@transaction.atomic
def move_item(user, item, category):
    if category not in ingredients.CATEGORY_LABELS:
        raise ValueError(category)
    lock(user)
    item = ShoppingItem.objects.get(pk=item.pk, list__user=user)
    ItemCategory.objects.update_or_create(user=user, key=item.key, defaults={"category": category})


@transaction.atomic
def remove_item(user, item):
    """Only the member's own additions: the others come from the meals."""
    lock(user)
    ShoppingItem.objects.filter(pk=item.pk, list__user=user, manual=True).delete()


@transaction.atomic
def add_item(user, line):
    """Returns None when the list is full."""
    lock(user)
    today = user.profile.today()
    shopping, _ = ShoppingList.objects.get_or_create(user=user, defaults={"start": today, "end": today})
    if shopping.items.count() >= MAX_ITEMS:
        return None
    return ShoppingItem.objects.create(list=shopping, key=line.key, group=line.group, name=line.name, amount=_stored(line.amount),
                                       manual=True)


def shopping_rows(shopping):
    """[(category code, label, items)] in shop order, each item with its amount as text."""
    remembered = dict(ItemCategory.objects.filter(user=shopping.user).values_list("key", "category"))
    by_category = {}
    for item in shopping.items.all():
        item.category = remembered.get(item.key) or ingredients.guess_category(item.key)
        item.amount_text = ingredients.show(item.amount, item.group)
        item.covered_text = ingredients.show(item.covered, item.group) if item.state == "need" and item.covered else ""
        by_category.setdefault(item.category, []).append(item)
    return [(code, label, by_category[code]) for code, label in ingredients.CATEGORIES if code in by_category]


# ---- the member's own data: works while the module is off ----------------------------------------------------------------

OWNED = [Recipe, MealRepeat, FoodPreferences, ShoppingList, ItemCategory]


def stored(user):
    return sum(model.objects.filter(user=user).count() for model in OWNED)


def delete_all(user):
    """Everything here except the meals themselves, which go with their entries."""
    n = stored(user)
    for model in OWNED:
        model.objects.filter(user=user).delete()
    return n


def restore_repeat(user, fields, taken=()):
    """Import: a repeat from a file, writing its days from today on. `taken` are days that already have this meal."""
    lock(user)
    today = user.profile.today()
    repeat = MealRepeat.objects.create(user=user, written_to=today - dt.timedelta(days=1), **fields)
    _extend(repeat, today, today + dt.timedelta(days=AHEAD_DAYS), taken)
    return repeat


PORTION = ["label", "amount", "unit", "cook_for", "adaptation", "kept_recipe"]


def _export_text(v):
    return v if v is None or isinstance(v, int | dict | bool) else v.isoformat() if hasattr(v, "isoformat") else str(v)


def _export_fields(row, names):
    return {n: _export_text(getattr(row, n)) for n in names}


def meal_row(meal):
    """What a meal adds to its entry in the export. `recipe` and `repeat` are ids in the same file."""
    return {"recipe": meal.recipe_id, "repeat": meal.repeat_id, **_export_fields(meal, [*PORTION, *ACTUAL])}


def export(user):
    fields = _export_fields
    prefs = preferences(user)
    shopping = ShoppingList.objects.filter(user=user).first()
    return {
        "recipes": [{"id": r.pk, **r.copy()} for r in Recipe.objects.filter(user=user)],
        "repeats": [{"id": r.pk, "recipe": r.recipe_id, **fields(r, ["title", "time", "note", "start", "every", "until", *PORTION])}
                    for r in MealRepeat.objects.filter(user=user)],
        "food_preferences": fields(prefs, ["avoid", "likes"]) if prefs else None,
        "shopping_list": {**fields(shopping, ["start", "end"]),
                          "items": [{"name": i.name, "amount": ingredients.show(i.amount, i.group) or None, "category": label, "state": i.state,
                                     "added_by_hand": i.manual} for _code, label, items in shopping_rows(shopping) for i in items]}
        if shopping else None}
