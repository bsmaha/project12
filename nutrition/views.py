import datetime as dt
import functools
import uuid

from django.contrib import messages
from django.core.exceptions import ObjectDoesNotExist
from django.db import transaction
from django.http import Http404, HttpResponseBadRequest, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from photos import services as photos
from training.views import app_view
from wellness import services as wellness
from wellness.models import DayEntry
from wellness.views import OFF

from . import hooks, ingredients, services
from .forms import CopyWeekForm, EatenForm, MealForm, PreferencesForm, RangeForm, RecipeForm
from .models import Recipe, ShoppingItem, ShoppingList

CHANGED = "That meal changed in the meantime. Nothing was saved; check it and try again."


def meals_view(view):
    """An app view that also needs nutrition to be on, here and again inside every write."""
    @app_view()
    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        if "nutrition" not in wellness.enabled(request.user):
            return HttpResponseForbidden(OFF, content_type="text/plain")
        try:
            return view(request, *args, **kwargs)
        except wellness.ModuleOff:
            return HttpResponseForbidden(OFF, content_type="text/plain")
        except ObjectDoesNotExist as err:  # deleted meanwhile, or someone else's
            raise Http404 from err
    return wrapper


def _date(value):
    try:
        day = dt.date.fromisoformat(value or "")
    except ValueError:
        return None
    return day if 2000 <= day.year <= 2100 else None


def _entry(request, pk):
    return get_object_or_404(services.meals(request.user), pk=pk)


def _week_url(request, day):
    today = request.user.profile.today()
    if day - dt.timedelta(days=day.weekday()) == today - dt.timedelta(days=today.weekday()):
        return reverse("nutrition:week")
    return reverse("nutrition:week_of", args=[day.isoformat()])


def _rows(user, entries):
    profile = user.profile
    today = profile.today()
    return hooks.describe(user, entries, [wellness.row(e, profile, today) for e in entries])


# ---- the week and its meals --------------------------------------------------------------------------------------------

@meals_view
def week(request, day=None):
    user = request.user
    today = user.profile.today()
    chosen = _date(day) if day else today
    if chosen is None:
        raise Http404
    start = chosen - dt.timedelta(days=chosen.weekday())
    end = start + dt.timedelta(days=6)
    services.ensure(user, end)
    entries = list(services.meals(user).filter(date__gte=start, date__lte=end))
    by_day = {}
    for e, row in zip(entries, _rows(user, entries), strict=True):
        by_day.setdefault(e.date, []).append(row)
    days = [{"date": d, "is_today": d == today, "rows": by_day.get(d, [])} for d in (start + dt.timedelta(days=i) for i in range(7))]
    return render(request, "project12/app/nutrition/week.html", {
        "photos_on": photos.MEALS in wellness.enabled(user), "days": days, "start": start, "end": end, "any": bool(entries), "is_this_week": start <= today <= end,
        "previous": start - dt.timedelta(days=7), "next": start + dt.timedelta(days=7),
        "copy_form": CopyWeekForm(today, initial={"start": start, "target": max(start, today - dt.timedelta(days=today.weekday()))
                                                  + dt.timedelta(days=7), "weeks": 1})})


@require_POST
@meals_view
def copy_week(request):
    form = CopyWeekForm(request.user.profile.today(), request.POST)
    if not form.is_valid():
        messages.error(request, "Nothing was copied. " + " ".join(e for errors in form.errors.values() for e in errors))
        day = _date(request.POST.get("start"))
        return redirect(_week_url(request, day) if day else "nutrition:week")
    d = form.cleaned_data
    copied, left_out = services.copy_week(request.user, d["start"], d["target"], d["weeks"])
    text = f"Copied {copied} meal{'' if copied == 1 else 's'}."
    if left_out:
        text += f" Left out {left_out} that {'was' if left_out == 1 else 'were'} already planned or on a day that has passed."
    messages.info(request, text)
    return redirect(_week_url(request, d["target"]))


def _meal_form(request, form, back, entry=None):
    return render(request, "project12/app/nutrition/meal_edit.html", {
        "form": form, "entry": entry, "meal": entry and services.meal_of(entry), "back": back,
        "preferences": services.preferences(request.user), "can_change_later": bool(entry) and entry.date >= request.user.profile.today(),
        "later": request.POST.get("scope") == "later"})


def _plan(form):
    return {k: form.cleaned_data[k] for k in ("title", "date", "time", "note", *(f for f in services.MEAL_FIELDS if f in form.fields))}


@meals_view
def add(request):
    user = request.user
    day = _date(request.GET.get("date")) or user.profile.today()
    recipe = request.GET.get("recipe", "")
    form = MealForm(user, request.POST or None, initial={"date": day, "label": "Breakfast", "form_key": uuid.uuid4(),
                                                        "recipe": recipe if recipe.isdecimal() else None})
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        entry = services.add_meal(user, _plan(form), d["every"], d["form_key"])
        return redirect(_week_url(request, entry.date))
    return _meal_form(request, form, _week_url(request, day))


@meals_view
def log(request):
    """The camera for a meal: one planned for today, or something the member didn't plan, which is then added at this time, not yet recorded as eaten."""
    user = request.user
    if photos.MEALS not in wellness.enabled(user):
        return HttpResponseForbidden(OFF, content_type="text/plain")
    if request.method == "POST":
        try:
            key = uuid.UUID(request.POST.get("form_key", ""))
        except ValueError:
            return HttpResponseBadRequest("Load the page again.")
        if request.POST.get("label") not in services.LOGGED:
            return HttpResponseBadRequest("Unknown meal.")
        return redirect(reverse("nutrition:meal", args=[services.add_unplanned(user, request.POST["label"], key).pk]) + "#p12-photos")
    today = user.profile.today()
    services.ensure(user, today)
    planned = list(services.meals(user).filter(date=today).exclude(status="skipped"))
    return render(request, "project12/app/nutrition/log.html", {"rows": _rows(user, planned), "labels": services.LOGGED, "form_key": uuid.uuid4()})


@meals_view
def meal(request, pk):
    entry = _entry(request, pk)
    user = request.user
    recipe = services.recipe_of(entry, user.profile.today())
    m = services.meal_of(entry)
    with_photos = photos.MEALS in wellness.enabled(user)
    request.p12_drive = with_photos  # this page may then talk to Google Drive (core.middleware)
    shots = list(entry.meal_photos.all())
    return render(request, "project12/app/nutrition/meal.html", {
        "photos_on": with_photos, "shots": shots, "drive": photos.connection(user) if with_photos or shots else None, "figures": hooks.figures(m),
        "can_add_photo": entry.date <= user.profile.today() and entry.status != "skipped" and len(shots) < photos.MAX_MEAL_PHOTOS,
        "entry": entry, "meal": m, "row": _rows(user, [entry])[0], "recipe": recipe, "portion": hooks.portion(m),
        "lines": recipe["ingredients"].splitlines() if recipe else [], "day_url": wellness.day_url(user, entry.date), "back": _week_url(request, entry.date),
        "can_delete_later": m.repeat and entry.date >= user.profile.today()})


@meals_view
def edit(request, pk):
    user = request.user
    with transaction.atomic():
        if request.method == "POST":
            services.lock(user)
        entry = _entry(request, pk)
        back = reverse("nutrition:meal", args=[pk])
        if request.method == "POST" and request.POST.get("status") != entry.status:
            messages.error(request, CHANGED)
            return redirect(back)
        if entry.status != "planned":
            form = EatenForm(user.profile, entry, request.POST or None)
            if request.method == "POST" and form.is_valid():
                d = form.cleaned_data
                services.correct_meal(user, pk, d["note"], d.get("done_at", entry.done_at), form.actual())
                return redirect(back)
            return render(request, "project12/app/nutrition/eaten_edit.html", {"form": form, "entry": entry, "back": back})
        later = request.POST.get("scope") == "later" and entry.date >= user.profile.today()
        form = MealForm(user, request.POST or None, initial=MealForm.initial_for(entry), entry=entry, later=later)
        if request.method == "POST" and form.is_valid():
            try:
                services.edit_meal(user, pk, _plan(form), form.cleaned_data["every"], later)
            except wellness.Refused as err:  # midnight passed since the check above
                messages.error(request, str(err))
            return redirect(back)
        return _meal_form(request, form, back, entry)


@require_POST
@meals_view
def record(request, pk):
    entry = _entry(request, pk)
    status = request.POST.get("status")
    if status not in dict(DayEntry.STATUSES):
        return HttpResponseBadRequest("Unknown status.")
    instead = " ".join(request.POST.get("instead", "").replace("\x00", "").split())[:80]
    if status == "done" and "instead" in request.POST and not instead:
        messages.error(request, "Say what you had instead.")
    else:
        try:
            services.record_meal(request.user, entry.pk, status, instead)
        except wellness.Refused as err:
            messages.error(request, str(err))
    return redirect("nutrition:meal", pk)


@require_POST
@meals_view
def delete(request, pk):
    entry = _entry(request, pk)
    back = redirect("nutrition:meal", pk)
    how = None
    if entry.meal_photos.exists():  # their files in Drive first, so that what fails can be tried again
        try:
            how = photos.delete_photos_of(request.user, pk, photos.MEALS)
        except photos.PartlyDeleted as err:
            messages.error(request, f"Only {err.done} photo{'' if err.done == 1 else 's'} removed. Google Drive didn't confirm the rest, so the meal is "
                                    "still here. Try again in a few minutes.")
            return back
        except photos.drive.Unavailable:
            messages.error(request, "Google Drive didn't confirm the deletion, so the meal and its photos are still here. Try again in a few minutes.")
            return back
    later = request.POST.get("scope") == "later" and entry.date >= request.user.profile.today()
    try:
        services.delete_meal(request.user, pk, later)
    except wellness.Refused as err:
        messages.error(request, str(err))
        return back
    messages.info(request, ("Deleted this and the later days. Days you recorded or changed on their own stay." if later else "Deleted.") + {
        photos.NOT_FOUND: " Google couldn't find every photo, so some may still be in your Google Drive. You can delete them there.",
        photos.NOT_CONNECTED: " Google Drive isn't connected, so its photos are still in your Drive."}.get(how, ""))
    return redirect(_week_url(request, entry.date))


# ---- recipes -----------------------------------------------------------------------------------------------------------

@meals_view
def recipes(request):
    return render(request, "project12/app/nutrition/recipes.html", {"recipes": Recipe.objects.filter(user=request.user)})


@meals_view
def recipe(request, pk):
    r = get_object_or_404(Recipe, pk=pk, user=request.user)
    avoided = services.avoided_in(services.preferences(request.user), r.title, r.copy())
    return render(request, "project12/app/nutrition/recipe.html", {
        "recipe": r, "lines": r.ingredients.splitlines(), "avoided": ", ".join(avoided)})


@meals_view
def recipe_edit(request, pk=None):
    r = get_object_or_404(Recipe, pk=pk, user=request.user) if pk else None
    # The form gets its own copy: checking a form changes the object it holds, and the old recipe is still needed.
    form = RecipeForm(request.POST or None, instance=Recipe.objects.get(pk=pk) if r else None)
    if request.method == "POST" and form.is_valid():
        return redirect("nutrition:recipe", services.save_recipe(request.user, r, form.cleaned_data).pk)
    return render(request, "project12/app/nutrition/recipe_edit.html", {"form": form, "recipe": r})


@require_POST
@meals_view
def recipe_delete(request, pk):
    services.delete_recipe(request.user, get_object_or_404(Recipe, pk=pk, user=request.user))
    messages.info(request, "Deleted. Meals that use it keep a copy.")
    return redirect("nutrition:recipes")


# ---- shopping list -----------------------------------------------------------------------------------------------------

@meals_view
def shopping(request):
    user = request.user
    today = user.profile.today()
    current = ShoppingList.objects.filter(user=user).first()
    if request.method == "POST":
        form = RangeForm(today, request.POST)
        if form.is_valid():
            services.make_list(user, form.cleaned_data["start"], form.cleaned_data["end"])
            return redirect("nutrition:shopping")
    else:
        form = RangeForm(today, initial={"start": current.start if current else today,
                                         "end": current.end if current else today + dt.timedelta(days=6)})
    ctx = {"form": form, "list": current, "categories": ingredients.CATEGORIES, "refills": hooks.refills(user, current)}
    if current:
        ctx["groups"] = services.shopping_rows(current)
        ctx["changed"] = services.out_of_date(current)
        ctx["without"] = services.needs(user, current.start, current.end, eaten_before=current.eaten_before)[1]
    return render(request, "project12/app/nutrition/shopping.html", ctx)


@require_POST
@meals_view
def item_add(request):
    user = request.user
    line = ingredients.parse_line(request.POST.get("item", "").replace("\x00", "")[:200])
    if line is None or not line.key:
        messages.error(request, "Say what to add.")
        return redirect("nutrition:shopping")
    item = services.add_item(user, line)
    if item is None:
        messages.error(request, "The list is full. Remove something first.")
        return redirect("nutrition:shopping")
    return redirect(f"{reverse('nutrition:shopping')}#i{item.pk}")


@require_POST
@meals_view
def item(request, pk):
    i = get_object_or_404(ShoppingItem, pk=pk, list__user=request.user)
    if "remove" in request.POST and i.manual:
        services.remove_item(request.user, i)
        return redirect("nutrition:shopping")
    state, category = request.POST.get("state"), request.POST.get("category")
    if state in dict(ShoppingItem.STATES):
        services.set_item(request.user, i, state)
    elif category in ingredients.CATEGORY_LABELS:
        services.move_item(request.user, i, category)
    else:
        return HttpResponseBadRequest("Unknown change.")
    return redirect(f"{reverse('nutrition:shopping')}#i{i.pk}")


# ---- food preferences --------------------------------------------------------------------------------------------------

@meals_view
def preferences(request):
    """Nothing is asked or kept here until the member opts in; opting out deletes it."""
    user = request.user
    prefs = services.preferences(user)
    action = request.POST.get("action")
    if request.method == "POST" and action == "start":
        services.set_preferences(user)
        return redirect("nutrition:preferences")
    if request.method == "POST" and action == "stop":
        services.set_preferences(user, on=False)
        messages.info(request, "Turned off, and what you wrote is deleted.")
        return redirect("nutrition:preferences")
    drive = photos.connection(user) if photos.MEALS in wellness.enabled(user) else None
    form = None
    if prefs:
        form = PreferencesForm(request.POST or None, initial={"avoid": prefs.avoid, "likes": prefs.likes})
        if request.method == "POST" and form.is_valid():
            services.set_preferences(user, **form.cleaned_data)
            messages.info(request, "Saved.")
            return redirect("nutrition:week")
    return render(request, "project12/app/nutrition/preferences.html", {"form": form, "drive": drive})
