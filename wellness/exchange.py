"""Reading meals, supplements, measurements, alcohol records, equipment and goals back from a file (#27, docs/DATA-EXCHANGE.md).

Two files are read: an export of this app that includes them, and a `project12.wellness.v1` file someone wrote by hand or
with an AI. `check` turns one into rows to add; it only reads. The preview shows every value those rows would store. `apply`
runs the same check again under the locks and writes them, all or nothing, and only if they and the member's own rows they
build on are still exactly what the preview was made from (`Result.digest`).

An import only ever adds. The exceptions are in a `project12.wellness.v1` file, are shown first, and touch nothing recorded:
`replace_planned_meals`, and other times of the day for a supplement. Ids in a file only link its own rows; they are never
looked up in the database. Each value goes through the form the member would have typed it into, so the same limits apply."""
import datetime as dt
import hashlib
import json
import math
import re
import secrets
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from types import SimpleNamespace

from django import forms
from django.conf import settings
from django.db import transaction
from django.db.models import Model, Q
from django.utils import timezone

from accounts.models import EQUIPMENT_LABELS
from alcohol import estimates, services as alcohol
from alcohol.forms import DrinkForm, EpisodeRow, zone
from alcohol.models import AlcoholFreeDay, Episode, Favorite
from measurements import catalog, services as measurements
from measurements.forms import CadenceForm, CustomForm, ValuesForm
from measurements.models import Cadence, CustomMeasure, DisplayUnits, Reading
from nutrition import services as nutrition
from nutrition.forms import EatenForm, MealForm, PreferencesForm, RecipeForm
from nutrition.models import EVERY, FIGURES, Meal, MealRepeat, Recipe
from supplements import services as supplements, units
from supplements.forms import TIMES, SupplementForm
from supplements.models import Dose, Supplement
from training import loads
from training.models import ImportAudit

from . import services
from .forms import RANGE_DAYS
from .models import DayEntry
from .modules import BY_CODE

SCHEMA = "project12.wellness.v1"
EXPORT_SCHEMA = "project12.export.v1"
MAX_DEPTH = 12
LIMITS = {"entries": 5000, "recipes": 500, "repeats": 100, "supplements": supplements.MAX_SUPPLEMENTS, "readings": 5000, "reminders": 50}
ALCOHOL_LIMITS = {"episodes": 5000, "alcohol_free_days": 5000, "favorites": alcohol.MAX_FAVORITES}
KEEP_PREVIEW = dt.timedelta(days=1)  # what an unanswered preview holds is deleted after this
SHOWN_ROWS = 60  # per section; the rest are on the preview too, folded
MAX_ERRORS = 12
SETTINGS = "settings"
SECTIONS = ["nutrition", "supplements", "measurements", "alcohol"]  # the order services.set_enabled locks in
EARLIEST = dt.date(2000, 1, 1)
HTML_LIKE = re.compile(r"<\s*[a-zA-Z/!?]")


class Unreadable(ValueError):
    """Not a file that can be read. The message is safe to show."""


# ---- reading the file ------------------------------------------------------------------------------------------------

def _finite(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(text)
    return value


def _no_constant(text):
    raise ValueError(text)


def read_json(raw):
    """JSON as it can be stored: UTF-8, no NaN or infinity, no null characters, not nested without end."""
    try:
        data = json.loads(raw.decode("utf-8-sig"), parse_constant=_no_constant, parse_float=_finite)
    except (ValueError, RecursionError):
        raise Unreadable("That file isn't valid JSON.") from None
    stack = [(data, 0)]
    while stack:
        value, depth = stack.pop()
        if depth > MAX_DEPTH:
            raise Unreadable("That file is nested too deeply to be one of ours.")
        if isinstance(value, dict):
            stack += [(v, depth + 1) for kv in value.items() for v in kv]
        elif isinstance(value, list):
            stack += [(v, depth + 1) for v in value]
        elif isinstance(value, str) and "\x00" in value:
            raise Unreadable("That file has characters that can't be saved.")
    return data


def is_ours(data):
    return isinstance(data, dict) and data.get("schema_version") in (SCHEMA, EXPORT_SCHEMA)


def _has_html(data):
    stack = [data]
    while stack:
        v = stack.pop()
        if isinstance(v, str) and HTML_LIKE.search(v):
            return True
        stack += [x for kv in v.items() for x in kv] if isinstance(v, dict) else v if isinstance(v, list) else []
    return False


# ---- forms for rows that no page has exactly like this ------------------------------------------------------------------

class EntryRow(forms.Form):
    title = forms.CharField(max_length=80)
    date = forms.DateField()
    time = forms.TimeField(required=False)
    note = forms.CharField(max_length=300, required=False)
    status = forms.ChoiceField(choices=DayEntry.STATUSES)
    done_at = forms.DateTimeField(required=False)


def _optional(form, *names):
    return {n: form.base_fields[n] for n in names}


PortionRow = type("PortionRow", (forms.Form,), {"label": forms.CharField(max_length=30, required=False),
                                                **_optional(MealForm, "amount", "unit", "cook_for", "adaptation")})
MealRow = type("MealRow", (PortionRow,), _optional(EatenForm, *nutrition.ACTUAL))


class RepeatRow(PortionRow):
    title = forms.CharField(max_length=80)
    time = forms.TimeField(required=False)
    note = forms.CharField(max_length=300, required=False)
    start = forms.DateField()
    every = forms.TypedChoiceField(choices=EVERY[1:], coerce=int)
    until = forms.DateField(required=False)


class DoseRow(forms.Form):
    form = forms.ChoiceField(choices=units.FORMS)
    strength = SupplementForm.base_fields["strength"]
    strength_unit = SupplementForm.base_fields["strength_unit"]
    planned_quantity = forms.DecimalField(max_digits=8, decimal_places=3, min_value=0)
    taken_quantity = forms.DecimalField(max_digits=8, decimal_places=3, min_value=0, required=False)
    instructions = forms.CharField(max_length=300, required=False)


# ---- what an import would do --------------------------------------------------------------------------------------------

@dataclass
class Section:
    code: str
    label: str
    off: bool = False
    rows: list = field(default_factory=list)  # [{kind: added|changed|removed, what, before, after, more: [(label, text)]}]
    notes: list = field(default_factory=list)
    todo: dict = field(default_factory=dict)  # what `apply` writes
    chosen: bool = True  # ticked on the preview

    def add(self, what, after="", before="", kind="added", more=None):
        self.rows.append({"kind": kind, "what": what, "before": before, "after": after, "more": more or []})

    @property
    def shown(self):
        return self.rows[:SHOWN_ROWS]

    @property
    def folded(self):
        return self.rows[SHOWN_ROWS:]


@dataclass
class Result:
    errors: list
    sections: list
    notes: list
    day: str = ""  # the member's own day: from tomorrow the same file does something else

    @property
    def digest(self):
        """Names exactly what would be written and what the preview showed, so that applying anything else is refused."""
        plan = [self.day, self.notes, [[s.code, s.off, s.rows, s.notes, _canonical(s.todo)] for s in self.sections]]
        return hashlib.sha256(json.dumps(plan, default=str).encode()).hexdigest()


def _canonical(value):
    """A value of Section.todo as plain JSON, the same for the same plan. A row that exists counts with everything in it that the
    import builds on or removes, so a later change to it shows even where the preview has only its name."""
    if isinstance(value, DayEntry):  # a repeat's coming day is the same row before and after it is written
        meal = nutrition.meal_of(value)
        return [value.origin or value.pk, value.status, str(value.date), *(str(getattr(value, f)) for f in nutrition.ENTRY_FIELDS),
                *(_canonical(getattr(meal, f)) for f in nutrition.MEAL_FIELDS)]
    if isinstance(value, Supplement):
        return [value.pk, supplements.snapshot(value)]
    if isinstance(value, Model):
        return [value._meta.label, [[f.attname, _canonical(getattr(value, f.attname))] for f in value._meta.concrete_fields]]
    if isinstance(value, dict):
        return sorted(([repr(k), _canonical(v)] for k, v in value.items()), key=lambda kv: kv[0])
    if isinstance(value, set):
        return sorted(str(v) for v in value)
    if isinstance(value, list | tuple):
        return [_canonical(v) for v in value]
    if isinstance(value, Decimal):
        return units.number(value)
    return value if value is None or isinstance(value, str | int | float | bool) else str(value)


# What the preview calls each stored value. `Check.more` refuses one that is missing here, so nothing is written unseen.
LABELS = {
    "note": "Note", "label": "Meal", "amount": "Your portion", "unit": "Portion unit", "cook_for": "Servings to cook", "adaptation": "For others at the table",
    "recipe": "Recipe", "kept_recipe": "Recipe as it was then", "instead": "Ate instead", "eaten": "What was eaten", "estimated": "Nutrition figures are an estimate", "energy_kcal": "Energy (kcal)", "protein_g": "Protein (g)",
    "carbs_g": "Carbs (g)", "fat_g": "Fat (g)", "done_at": "Recorded at", "minutes": "Minutes", "servings": "Servings", "ingredients": "Ingredients",
    "instructions": "Directions", "strength": "Strength", "quantity": "Amount", "taken": "Amount taken", "slot": "When", "notes": "Notes",
    "stock": "Left in stock", "stock_at": "Stock counted at", "refill": "On your refill list", "from_tomorrow": "Starts tomorrow",
    "source": "Source", "fasting": "Fasting", "reported_range": "Range on the report", "group": "Kind", "time": "Time", "skips": "Days left out", "context": "Context",
    "finished": "Finished", "drink_kcal": "Energy of the whole drink (kcal)", "timezone": "Timezone"}


def _plural(n, one, many=None):
    return f"{n} {one if n == 1 else many or one + 's'}"


def _day(d):
    return f"{d:%a} {d.day} {d:%b %Y}"


class Check:
    def __init__(self, user, data):
        self.user, self.data, self.errors, self.notes = user, data, [], []
        self.profile = user.profile
        self.today = self.profile.today()
        self.revision = data.get("schema_version") == SCHEMA
        self.on = set(services.enabled(user))
        self.wellness = {}

    # -- helpers

    def error(self, path, text):
        self.errors.append(f"{path}: {text}")

    def rows(self, parent, key, path, limit=None):
        """A list of objects, or [] with an error."""
        value = parent.get(key)
        if value is None:
            return []
        if not isinstance(value, list) or not all(isinstance(r, dict) for r in value):
            self.error(path, "must be a list of objects.")
            return []
        if limit and len(value) > limit:
            self.error(path, f"has {len(value)} rows. At most {limit} fit in one file.")
            return []
        return value

    def section(self, parent, key, path):
        value = parent.get(key)
        if value is None:
            return {}
        if not isinstance(value, dict):
            self.error(path, "must be an object.")
            return {}
        return value

    def known(self, row, names, path):
        extra = sorted(set(row) - set(names))
        if extra:
            self.error(path, "unknown fields: " + ", ".join(e[:40] for e in extra[:4]) + ".")
        return not extra

    def clean(self, form_class, row, path, *args, names=None, **kwargs):
        """The row through a form. None, with its errors noted, when it doesn't pass. `names` maps form fields to file fields."""
        names = names or {}
        data, ok = {}, True
        for f in form_class.base_fields:
            value = row.get(names.get(f, f))
            if isinstance(form_class.base_fields[f], forms.BooleanField):
                if value is not None and not isinstance(value, bool):
                    self.error(f"{path}.{names.get(f, f)}", "must be true or false.")
                    ok = False
                data[f] = value is True
            elif isinstance(value, dict | bool) or (isinstance(value, list) and not isinstance(form_class.base_fields[f], forms.MultipleChoiceField)):
                self.error(f"{path}.{names.get(f, f)}", "must be text or a number.")
                ok = False
            elif value is not None:
                data[f] = value if isinstance(value, list) else str(value)
        if not ok:
            return None
        return self.passed(form_class(*args, data=data, **kwargs), path, names)

    def passed(self, form, path, names=None):
        if form.is_valid():
            return form
        for f, found in form.errors.items():
            where = path if f == "__all__" else f"{path}.{(names or {}).get(f, f)}"
            self.error(where, " ".join(found))
        return None

    def more(self, **values):
        """[(label, text)] for the values that say something, for a row of the preview."""
        out = []
        for name, v in values.items():
            if v is None or v == "" or v is False or v == []:
                continue
            if isinstance(v, dict):  # a recipe
                v = "\n".join(str(v[k]) for k in ("title", "ingredients", "instructions") if v[k])
            elif isinstance(v, dt.datetime):
                v = f"{v.astimezone(self.profile.tz):%-d %b %Y, %H:%M}"
            elif isinstance(v, dt.time):
                v = f"{v:%H:%M}"
            elif isinstance(v, Decimal):
                v = units.number(v)
            out.append((LABELS[name], "Yes" if v is True else str(v)))
        return out

    def meal_more(self, d, recipes):
        """A meal's own values, from the file or a stored meal."""
        linked = recipes.get(d.get("recipe")) if d.get("recipe") is not None else None
        title = linked["title"] if isinstance(linked, dict) else linked and linked.title
        return self.more(**{**d, "recipe": title})

    # -- the whole file

    def run(self):
        if _has_html(self.data):
            self.errors.append("HTML or script content isn't allowed anywhere in the file.")
        if self.revision:
            self.known(self.data, {"schema_version", "rationale", "wellness", "replace_planned_meals", "equipment", "goals", "full_body"}, "file")
            if not isinstance(self.data.get("rationale", ""), str) or len(self.data.get("rationale", "")) > 4000:
                self.error("rationale", "must be plain text up to 4000 characters.")
        self.wellness = self.section(self.data, "wellness", "wellness")
        self.known(self.wellness, {"modules", "entries", *SECTIONS}, "wellness")
        entries = self.entries()
        found = [self.nutrition(entries["nutrition"]), self.supplements(entries["supplements"]), self.measurements(entries["measurements"]),
                 self.alcohol(), self.settings()]
        if entries["photos"]:
            self.notes.append("Photo check-ins are not imported. Photos are never part of these files.")
        if not self.revision:
            self.notes.append("Plan versions, workouts, Health Connect records, AI reviews and account settings in an export are not imported.")
        return Result(list(dict.fromkeys(self.errors))[:MAX_ERRORS], [s for s in found if s is not None], self.notes, self.today.isoformat())

    def new_section(self, code, needs=True):
        return Section(code, BY_CODE[code].label, off=needs and code not in self.on)

    # -- dated entries

    def entries(self):
        """{module: [(form data, row, path)]}, checked against what an entry of any module needs."""
        out = {c: [] for c in ("nutrition", "supplements", "measurements", "photos")}
        for i, row in enumerate(self.rows(self.wellness, "entries", "entries", LIMITS["entries"]), start=1):
            path = f"entries {i}"
            if not self.known(row, {"module", "date", "time", "title", "note", "status", "done_at", "origin", "supplement", "meal"}, path):
                continue
            module = row.get("module")
            if not isinstance(module, str) or module not in out:
                self.error(path, "module must be nutrition, supplements or measurements.")
                continue
            if row.get("origin") is not None and not isinstance(row["origin"], str):
                self.error(path, "origin must be text.")
                continue
            form = self.clean(EntryRow, {"status": "planned", **row}, path)
            if form is None:
                continue
            e = form.cleaned_data
            if self.entry_ok(e, path):
                out[module].append((e, row, path))
        return out

    def entry_ok(self, e, path):
        done, day = e["done_at"], e["date"]
        if not EARLIEST <= day <= self.today + dt.timedelta(days=RANGE_DAYS):
            self.error(path, "the date is too far away.")
        elif (e["status"] == "done") != (done is not None):
            self.error(path, "done_at is needed for an entry that is done, and only then.")
        elif done and (done > timezone.now() or day > self.today):
            self.error(path, "it can't be done before it happens.")
        elif done and abs((done.astimezone(self.profile.tz).date() - day).days) > RANGE_DAYS:
            self.error(path, "done_at is more than a year from its date.")
        else:
            return True
        return False

    def new_entries(self, s, rows, scheduled, slot=lambda row: "", leaving=(), coming=(), covered=lambda e, row: False, more=lambda row: []):
        """The rows that aren't in the account yet, each counted once. Planned days that passed are left out, and so are
        planned days of a schedule, here or in the file, which writes its own (`covered`). Whatever is there already wins; `coming` are
        entries a repeat is about to write, which count as there."""
        there = Counter()
        status = {}
        gone = {e.origin for e in leaving if e.pk is None}
        mine = DayEntry.objects.filter(user=self.user, module=s.code).exclude(pk__in=[e.pk for e in leaving if e.pk]).select_related("dose")
        for e in [*mine, *(e for e in coming if e.origin not in gone)]:
            key = (e.date, e.time, e.title.casefold(), e.dose.slot if hasattr(e, "dose") else "")
            there[key] += 1
            status[key] = e.status
        new, same, differs, passed, twice, planned_by, seen = [], 0, 0, 0, 0, 0, set()
        for e, row, path in rows:
            key = (e["date"], e["time"], e["title"].casefold(), slot(row))
            if there[key] > 0:
                there[key] -= 1
                same += 1
                differs += status[key] != e["status"]
            elif e["status"] == "planned" and (row.get("origin") or "manual") != "manual" and scheduled:
                continue
            elif e["status"] == "planned" and e["date"] < self.today:
                passed += 1
            elif e["status"] == "planned" and covered(e, row):
                planned_by += 1
            elif e["status"] == "planned" and key in seen:
                twice += 1
            else:
                new.append((e, row, path))
                if e["status"] == "planned":
                    seen.add(key)
        if same:
            s.notes.append(f"{_plural(same, 'entry', 'entries')} already in your account" + (
                f", {differs} of them recorded differently there. Yours stay as they are." if differs else "."))
        if passed:
            s.notes.append(f"{_plural(passed, 'planned day', 'planned days')} that passed with nothing recorded {'is' if passed == 1 else 'are'} left out.")
        if planned_by:
            s.notes.append(f"{_plural(planned_by, 'planned entry', 'planned entries')} left out: a schedule already plans the same.")
        if twice:
            s.notes.append(f"{_plural(twice, 'planned entry', 'planned entries')} listed more than once in the file. Each is added once.")
        for e, row, _path in sorted(new, key=lambda n: (n[0]["status"] == "planned", n[0]["date"], n[0]["time"] or dt.time.max)):
            when = _day(e["date"]) + (f", {e['time']:%H:%M}" if e["time"] else "")
            done = {"done": BY_CODE[s.code].done, "skipped": "Skipped", "planned": "Planned"}[e["status"]]
            s.add(f"{when}: {e['title']}", " · ".join(filter(None, [done, self.detail(row)])),
                  more=self.more(done_at=e["done_at"], note=e["note"]) + more(row))
        return new

    def detail(self, row):
        """What a row's first line says about a meal or dose. The rest is in its details."""
        d = row.get("clean", {})
        return units.amount(d["quantity"], d["form"]) if "quantity" in d else d.get("label", "")

    def taken_days(self, new, module, title, time):
        """Days from today on that already have, or are about to get, an entry with this name and time."""
        there = DayEntry.objects.filter(user=self.user, module=module, date__gte=self.today, title__iexact=title, time=time)
        return set(there.values_list("date", flat=True)) | {
            e["date"] for e, _row, _path in new if e["date"] >= self.today and (e["title"].casefold(), e["time"]) == (title.casefold(), time)}

    # -- nutrition

    def recipe(self, row, path):
        if not isinstance(row, dict):
            self.error(path, "must be an object.")
            return None
        form = self.clean(RecipeForm, row, path)
        return form and {f: form.cleaned_data[f] for f in ("title", "servings", "minutes", "ingredients", "instructions")}

    def ref(self, value, known, path):
        if value is None:
            return None
        if not isinstance(value, str | int) or isinstance(value, bool) or value not in known:
            self.error(path, "points to a row that isn't in this file.")
            return None
        return value

    def ids(self, rows, path):
        """Rows by their id in the file. Rows without one can't be pointed to."""
        seen = set()
        for i, row in enumerate(rows, start=1):
            key = row.get("id")
            if key is None:
                key = f"\x00{i}"
            elif not isinstance(key, str | int) or isinstance(key, bool) or key in seen:
                self.error(f"{path} {i}", "id must be text or a number, used once.")
                continue
            seen.add(key)
            yield key, row, f"{path} {i}"

    def nutrition(self, entries):
        given = self.section(self.wellness, "nutrition", "nutrition")
        swap = self.section(self.data, "replace_planned_meals", "replace_planned_meals") if self.revision else {}
        if not (given or entries or swap):
            return None
        self.known(given, {"recipes", "repeats", "food_preferences", "shopping_list"}, "nutrition")
        s = self.new_section("nutrition")
        user = self.user

        mine = {tuple(r.copy().values()): r for r in Recipe.objects.filter(user=user).order_by("-pk")}
        titles = {r.title.casefold() for r in mine.values()}
        recipes, same, fresh = {}, 0, {}  # id in the file -> an existing Recipe or the data of a new one
        for key, row, path in self.ids(self.rows(given, "recipes", "recipes", LIMITS["recipes"]), "recipes"):
            data = self.recipe(row, path) if self.known(row, {"id", "title", "servings", "minutes", "ingredients", "instructions"}, path) else None
            if data is None:
                recipes[key] = None
                continue
            says = tuple(data.values())
            recipes[key] = mine.get(says) or fresh.setdefault(says, data)  # listed twice, it is still one recipe
            if recipes[key] is data:
                again = data["title"].casefold() in titles
                s.add(f"Recipe: {data['title']}", _plural(data["servings"], "serving") + (" · you have another recipe with this name, which stays" if again else ""),
                      more=self.more(minutes=data["minutes"], ingredients=data["ingredients"], instructions=data["instructions"]))
            elif not isinstance(recipes[key], dict):
                same += 1
        if same:
            s.notes.append(f"{_plural(same, 'recipe')} already in your account.")

        repeats = {}
        fields = {"id", "recipe", "title", "time", "note", "start", "every", "until", *nutrition.PORTION}
        for key, row, path in self.ids(self.rows(given, "repeats", "repeats", LIMITS["repeats"]), "repeats"):
            repeats[key] = None
            form = self.clean(RepeatRow, row, path) if self.known(row, fields, path) else None
            if form is None:
                continue
            d = form.cleaned_data
            if not EARLIEST <= d["start"] <= self.today + dt.timedelta(days=RANGE_DAYS) or (d["until"] and d["until"] < d["start"]):
                self.error(path, "start or until is out of range.")
                continue
            repeats[key] = {**d, "recipe": self.ref(row.get("recipe"), recipes, path), **self.kept(row, path)}

        # Days a repeat hasn't written yet are planned too. They are worked out here, and written only by an import.
        last = max([e["date"] for e, _row, _path in entries], default=self.today)
        removing, coming = [], nutrition.unwritten(user, last) if "nutrition" in self.on and last > self.today else []
        if swap:
            removing = self.replaced(swap, {(e["date"], e["time"], e["title"].casefold()) for e, _row, _path in entries})
        meals = []
        for e, row, path in entries:
            extra = self.section(row, "meal", f"{path}.meal")
            if extra and self.known(extra, {"recipe", "repeat", *nutrition.PORTION, *nutrition.ACTUAL}, f"{path}.meal"):
                form = self.clean(MealRow, extra, f"{path}.meal")
                if form is None:
                    continue
                done = e["status"] == "done"
                row = {**row, "clean": {**form.cleaned_data, "recipe": self.ref(extra.get("recipe"), recipes, path), **self.kept(extra, path),
                                        **({} if done else {"instead": "", "eaten": "", "estimated": False, **dict.fromkeys(FIGURES)})}}
            meals.append((e, row, path))
        new = self.new_entries(s, meals, bool(repeats), leaving=removing, coming=coming, more=lambda row: self.meal_more(
            {k: v for k, v in row.get("clean", {}).items() if k != "label"}, recipes))
        for e in removing:
            s.add(f"{_day(e.date)}{f', {e.time:%H:%M}' if e.time else ''}: {e.title}", before="Planned", kind="removed", more=self.more(note=e.note, **{
                f: getattr(nutrition.meal_of(e), f) for f in nutrition.MEAL_FIELDS if f != "recipe"}, recipe=str(getattr(nutrition.meal_of(e).recipe, "title", ""))))
        start = {f: [] for f in ("repeats",)}
        known = [(r.title.casefold(), r.time, r.every, r.until, r.label.casefold(), r.start) for r in MealRepeat.objects.filter(user=user)]
        for d in filter(None, repeats.values()):
            if d["until"] and d["until"] < self.today:
                continue  # ended: its recorded days are entries of their own
            this = (d["title"].casefold(), d["time"], d["every"], d["until"], d["label"].casefold())
            if any(k[:5] == this and (k[5] - d["start"]).days % d["every"] == 0 for k in known):
                s.notes.append(f"“{d['title']}” already repeats in your account, or twice in the file.")
                continue
            known.append((*this, d["start"]))
            taken = self.taken_days(new, "nutrition", d["title"], d["time"])
            start["repeats"].append({**d, "taken": taken})
            s.add(f"Repeat: {d['title']}", " · ".join(filter(None, [dict(EVERY)[d["every"]], f"{d['time']:%H:%M}" if d["time"] else "", f"from {_day(max(d['start'], self.today))}",
                                                                     f"until {_day(d['until'])}" if d["until"] else ""])),
                  more=self.meal_more({k: d[k] for k in ("note", "recipe", *nutrition.PORTION)}, recipes)
                  + self.more(skips=", ".join(_day(x) for x in sorted(taken))))
        if start["repeats"] and not self.revision:
            s.notes.append("Repeats write their days again from today. A coming day you had changed or deleted goes back to the repeat.")

        prefs = None
        if self.section(given, "food_preferences", "food_preferences"):
            row = given["food_preferences"]
            form = self.clean(PreferencesForm, row, "food_preferences") if self.known(row, {"avoid", "likes"}, "food_preferences") else None
            have = nutrition.preferences(user)
            if form and any(form.cleaned_data.values()):
                if have is None:
                    prefs = form.cleaned_data
                    s.add("Food preferences", " · ".join(filter(None, [prefs["avoid"] and f"avoid {prefs['avoid']}", prefs["likes"]])))
                elif (have.avoid, have.likes) != (form.cleaned_data["avoid"], form.cleaned_data["likes"]):
                    s.notes.append("Your food preferences stay as they are now. The file has others.")
        if given.get("shopping_list"):
            s.notes.append("The shopping list isn't imported. Make it again from your meals.")
        s.todo = {"recipes": recipes, "repeats": start["repeats"], "entries": new, "remove": removing, "preferences": prefs}
        return s

    def kept(self, row, path):
        if row.get("kept_recipe") is None:
            return {"kept_recipe": None}
        return {"kept_recipe": self.recipe(row["kept_recipe"], f"{path}.kept_recipe")}

    def replaced(self, swap, coming):
        """The still planned meals in the given days, from today on, that the file doesn't have too."""
        days = {}
        self.known(swap, {"from", "to"}, "replace_planned_meals")
        for k in ("from", "to"):
            try:
                days[k] = dt.date.fromisoformat(swap.get(k))
            except (TypeError, ValueError):
                self.error(f"replace_planned_meals.{k}", "must be a day like 2027-01-11.")
                return []
        if not self.today <= days["from"] <= days["to"] <= self.today + dt.timedelta(days=60):
            self.error("replace_planned_meals", "must be days from today on, at most 60 days ahead.")
            return []
        if "nutrition" not in self.on:
            return []
        planned = nutrition.meals(self.user).filter(status="planned", meal_photos__isnull=True, date__gte=days["from"], date__lte=days["to"]).order_by("date", "time", "title", "pk")
        later = [e for e in nutrition.unwritten(self.user, days["to"]) if e.date >= days["from"]]
        return [e for e in sorted([*planned, *later], key=lambda e: (e.date, e.time or dt.time.max, e.title, e.origin)) if (e.date, e.time, e.title.casefold()) not in coming]

    # -- supplements

    @staticmethod
    def identity(name, form, strength, strength_unit):
        """The same product: another strength is another product."""
        return " ".join(name.split()).casefold(), form, strength, strength_unit

    def products(self, s, given):
        """({id in the file: a stored Supplement, the data of a new one, or None}, [(stored one, its new times)]).

        A product is matched by name, form and strength, and only when that names one row on both sides. A row that equals a stored
        one is that one. Otherwise a product listed twice is refused, and one the member tracks twice, or in another strength, is
        left alone: guessing could plan it twice or put one strength's record on another."""
        products, retime, rest, listed = {}, [], [], Counter()
        stored = list(Supplement.objects.filter(user=self.user).order_by("pk"))
        free = list(stored)

        def of(x):
            return self.identity(x.name, x.form, x.strength, x.strength_unit)
        for key, row, path in self.ids(given, "supplements"):
            products[key] = None
            d = self.product(row, path)
            if d is None:
                continue
            this = of(SimpleNamespace(**d["data"]))
            listed[this] += 1
            have = next((x for x in free if all(getattr(x, f) == d["data"][f] for f in supplements.SCHEDULE_FIELDS)), None)
            if have:
                free.remove(have)
                products[key] = have
                s.notes.append(f"{have.name} is already in your account.")
            else:
                rest.append((key, d, this, path))
        new = 0
        for key, d, this, path in rest:
            data, name = d["data"], d["data"]["name"]
            if listed[this] > 1:
                self.error(path, f"{name} is in the file more than once with this strength. List it once, with all its times.")
                continue
            same = [x for x in stored if of(x) == this]
            others = [x for x in stored if of(x)[:2] == this[:2] and x not in same]
            if len(same) > 1:
                s.notes.append(f"You track {name} more than once, so the file can't say which one it means. They all stay as they are.")
            elif same:
                have = products[key] = same[0]
                differs = [f for f in supplements.SCHEDULE_FIELDS if getattr(have, f) != data[f]]
                if differs == ["slots"] and self.revision and len(have.slots) == len(data["slots"]):
                    retime.append((have, data["slots"]))
                    s.add(have.name, slots_text(data["slots"]), slots_text(have.slots), "changed", more=self.more(
                        strength=units.strength(have.strength, have.strength_unit, have.form), quantity=units.amount(have.quantity, have.form),
                        instructions=have.instructions, notes=have.notes))
                else:
                    s.notes.append(f"{have.name} is already in your account with other details. It stays as it is; change it on its own page.")
            elif others:
                s.notes.append(f"You track {name} in another strength. That one stays as it is, and this one isn't added. Add it on the supplements page if you take both.")
            else:
                products[key] = d
                new += 1
        if new and new + len(stored) > supplements.MAX_SUPPLEMENTS:
            self.error("supplements", f"your account can have at most {supplements.MAX_SUPPLEMENTS}, and has {len(stored)}.")
        return products, retime

    def scheduled(self, products, retime):
        """A test for a planned dose that a schedule, stored or in the file, plans by itself."""
        moved = {have.pk: slots for have, slots in retime}
        rows = [(x, moved.get(x.pk, x.slots)) for x in Supplement.objects.filter(user=self.user)]
        rows += [(SimpleNamespace(**d["data"]), d["data"]["slots"]) for d in products.values() if isinstance(d, dict)]
        by_name = {}
        for x, slots in rows:
            by_name.setdefault(x.name.casefold(), []).append((x, slots))

        def covered(e, row):
            dose = row.get("clean")
            slot = dose["slot"] if dose else f"{e['time']:%H:%M}" if e["time"] else None
            return any(supplements.occurs(x, e["date"]) and (slot in slots or (slot is None and any(":" not in t for t in slots)))
                       and (not dose or self.identity("", dose["form"], dose["strength"], dose["strength_unit"]) == self.identity("", x.form, x.strength, x.strength_unit))
                       for x, slots in by_name.get(e["title"].casefold(), ()))
        return covered

    def supplements(self, entries):
        given = self.rows(self.wellness, "supplements", "supplements", LIMITS["supplements"])
        if not (given or entries):
            return None
        s = self.new_section("supplements")
        products, retime = self.products(s, given)

        doses = []
        for e, row, path in entries:
            dose = self.section(row, "supplement", f"{path}.supplement")
            if dose:
                fields = {"product", "timing", "form", "strength", "strength_unit", "planned_quantity", "taken_quantity", "instructions"}
                form = self.clean(DoseRow, dose, f"{path}.supplement") if self.known(dose, fields, f"{path}.supplement") else None
                slot = self.slots([dose.get("timing")], f"{path}.supplement.timing")
                if form is None or slot is None:
                    continue
                d = form.cleaned_data
                if not d["planned_quantity"] or bool(d["strength"]) != bool(d["strength_unit"]):
                    self.error(f"{path}.supplement", "needs a planned quantity above zero, and a strength with its unit or neither.")
                    continue
                row = {**row, "clean": {"product": self.ref(dose.get("product"), products, path), "slot": slot[0], "form": d["form"], "strength": d["strength"],
                                        "strength_unit": d["strength_unit"], "quantity": d["planned_quantity"], "instructions": d["instructions"],
                                        "taken": (d["taken_quantity"] or None) if e["status"] == "done" else None}}
            doses.append((e, row, path))
        new = self.new_entries(s, doses, bool(products), slot=lambda row: row.get("clean", {}).get("slot", ""), covered=self.scheduled(products, retime),
                               more=self.dose_more)
        today = {e["title"].casefold() for e, _row, _path in new if e["date"] == self.today}
        today |= {t.casefold() for t in DayEntry.objects.filter(user=self.user, module="supplements", date=self.today).values_list("title", flat=True)}
        added = [d for d in products.values() if isinstance(d, dict)]
        for d in added:
            data = d["data"]
            d["today_too"] = data["name"].casefold() not in today
            s.add(data["name"], " · ".join(filter(None, [units.amount(data["quantity"], data["form"]), units.strength(data["strength"], data["strength_unit"], data["form"]),
                                                         supplements.schedule_text(SimpleNamespace(**data), self.today)])),
                  more=self.more(instructions=data["instructions"], notes=data["notes"], stock=data["stock"], stock_at=data["stock"] and d["stock_at"], refill=d["refill"],
                                 from_tomorrow="" if d["today_too"] else "today already has it"))
        if added:
            s.notes.append("Project12 doesn't check products, amounts or combinations. Only import what you already take.")
        s.todo = {"products": products, "retime": retime, "entries": new}
        return s

    def dose_more(self, row):
        d = row.get("clean")
        return self.more(slot=units.slot_text(d["slot"]), strength=units.strength(d["strength"], d["strength_unit"], d["form"]),
                         instructions=d["instructions"], taken=d["taken"] and units.amount(d["taken"], d["form"])) if d else []

    def slots(self, value, path):
        clocks = []
        ok = isinstance(value, list) and 0 < len(value) <= len(TIMES) + len(units.LABELS)
        for x in value if ok else []:
            if isinstance(x, str) and x in dict(units.LABELS):
                continue
            if not isinstance(x, str) or not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", x):
                ok = False
                break
            clocks.append(x)
        if not ok or len(clocks) > len(TIMES) or len(set(value)) != len(value):
            self.error(path, f"use up to {len(TIMES)} clock times like 08:00, or: {', '.join(c for c, _label in units.LABELS)}.")
            return None
        return sorted(clocks) + [c for c, _label in units.LABELS if c in value]

    def product(self, row, path):
        fields = {"id", "name", "form", "strength", "strength_unit", "quantity", "instructions", "notes", "repeat", "weekdays", "every_days",
                  "start_date", "end_date", "times", "stock", "stock_counted_at", "refill"}
        slots = self.slots(row.get("times"), f"{path}.times") if self.known(row, fields, path) else None
        if slots is None:
            return None
        if not isinstance(row.get("weekdays") or [], list) or not isinstance(row.get("refill") or False, bool):
            self.error(path, "weekdays must be a list from 0 (Monday) to 6, and refill true or false.")
            return None
        clocks = [x for x in slots if ":" in x]
        try:
            start = dt.date.fromisoformat(row.get("start_date"))
            at = row.get("stock_counted_at")
            at = forms.DateTimeField(required=False).clean(at) if at is None or isinstance(at, str) else 1 / 0
        except (TypeError, ValueError, ZeroDivisionError, forms.ValidationError):
            self.error(path, "start_date and stock_counted_at must be ISO dates.")
            return None
        if not EARLIEST <= start <= self.today + dt.timedelta(days=RANGE_DAYS):
            self.error(path, "start_date is too far away.")
            return None
        typed = {**row, "weekdays": row.get("weekdays") or [], "labels": [x for x in slots if x not in clocks],
                 **dict(zip(TIMES, clocks, strict=False))}
        form = self.clean(SupplementForm, typed, path, self.today, saved=SimpleNamespace(start_date=start), names={"every": "every_days"})
        return form and {"data": form.supplement(), "stock_at": at, "refill": row.get("refill") or False}

    # -- measurements

    def measurements(self, entries):
        given = self.section(self.wellness, "measurements", "measurements")
        if not (given or entries):
            return None
        self.known(given, {"display_units", "readings", "reminders"}, "measurements")
        s = self.new_section("measurements")

        def says(r):
            c = r["custom"]
            return (r["metric"], c and (c.name.casefold(), c.unit, c.screening), *(r[k] for k in measurements.AS_ENTERED))
        there = {says({**{k: getattr(r, k) for k in measurements.AS_ENTERED}, "metric": r.metric, "custom": r.custom})
                 for r in Reading.objects.filter(user=self.user).select_related("custom")}
        new, same = [], 0
        for i, row in enumerate(self.rows(given, "readings", "readings", LIMITS["readings"]), start=1):
            r = self.reading(row, f"readings {i}")
            if r is None:
                continue
            if says(r) in there:
                same += 1
                continue
            there.add(says(r))
            new.append(r)
        if same:
            s.notes.append(f"{_plural(same, 'value')} already in your account.")
        for r in sorted(new, key=lambda r: (r["date"], r["time"] or dt.time())):
            name = r["custom"].name if r["custom"] else catalog.BY_CODE[r["metric"]].label
            s.add(f"{_day(r['date'])}{f', {r['time']:%H:%M}' if r['time'] else ''}: {name}", measurements.value_text(SimpleNamespace(**r)),
                  more=self.more(fasting={"yes": "Yes", "no": "No"}.get(r["fasting"], ""), reported_range=r["reported_range"], source=r["source"], note=r["note"]))

        fresh = self.new_entries(s, entries, bool(given.get("reminders")))
        reminders = []
        mine = {self.cadence_key(c) for c in Cadence.objects.filter(user=self.user)}
        for i, row in enumerate(self.rows(given, "reminders", "reminders", LIMITS["reminders"]), start=1):
            c = self.reminder(row, f"reminders {i}")
            if c is None:
                continue
            if self.cadence_key(c) in mine:
                s.notes.append(f"The reminder “{c.title}” is already in your account.")
                continue
            mine.add(self.cadence_key(c))
            c.removed = sorted(d.isoformat() for d in self.taken_days(fresh, "measurements", c.title, c.time))
            reminders.append(c)
            s.add(f"Reminder: {c.title}", f"Every {c.every} {c.unit if c.every != 1 else c.unit[:-1]}, from {_day(max(c.start, self.today))}",
                  more=self.more(group=c.get_group_display(), time=c.time))

        shown = given.get("display_units") or {}
        if not isinstance(shown, dict) or any(not isinstance(u, str) or u not in catalog.UNIT_CHOICES.get(k, []) for k, u in shown.items()):
            self.error("measurements.display_units", "has a unit this app doesn't use.")
            shown = {}
        if shown and DisplayUnits.objects.filter(user=self.user).exists():
            shown = {}
        elif shown:
            s.add("Units to show", ", ".join(f"{k}: {u}" for k, u in shown.items()))
        s.todo = {"readings": new, "entries": fresh, "reminders": reminders, "units": shown}
        return s

    @staticmethod
    def cadence_key(c):
        return c.title.casefold(), c.group, c.every, c.unit, c.start, c.time

    def reading(self, row, path):
        fields = {"metric", "name", "screening", "value", "diastolic", "unit", "date", "time", "source", "note", "fasting", "reported_range"}
        if not self.known(row, fields, path):
            return None
        metric, custom, fasting = row.get("metric"), None, row.get("fasting")
        if metric is not None and (not isinstance(metric, str) or metric not in catalog.BY_CODE):
            self.error(path, "unknown metric. Leave it out and give a name and unit for something of your own.")
            return None
        if fasting not in (True, False, None) or not isinstance(row.get("screening") or False, bool):
            self.error(path, "fasting and screening must be true, false or left out.")
            return None
        if metric is None:
            form = self.clean(CustomForm, {"name": row.get("name"), "unit": row.get("unit"), "screening": "yes" if row.get("screening") else ""}, path)
            if form is None:
                return None
            custom = CustomMeasure(name=form.cleaned_data["name"], unit=form.cleaned_data["unit"], screening=bool(row.get("screening")))
        series = measurements.Series(catalog.BY_CODE.get(metric), custom)
        names = {"value": series.key, "unit": f"{series.key}_unit", "diastolic": f"{series.key}_2", "reported_range": f"{series.key}_range"}
        data = {"fasting": {True: "yes", False: "no"}.get(fasting, ""), "source": "" if row.get("source") == "manual" else row.get("source")}
        data |= {k: row.get(k) for k in ("date", "time", "note")} | {names[k]: row.get(k) for k in names}
        if any(isinstance(v, dict | list | bool) for v in data.values()) or (row.get("diastolic") is not None and not series.paired):
            self.error(path, "every value must be text or a number, and only blood pressure has a diastolic.")
            return None
        form = self.passed(ValuesForm(self.profile, [series], {series.metric.unit_key: series.units[0]} if series.metric else {},
                                      data={k: str(v) for k, v in data.items() if v is not None}), path, {v: k for k, v in names.items()})
        return form and {**form.values()[0], **form.common()}

    def reminder(self, row, path):
        if not self.known(row, {"title", "group", "every", "unit", "start", "time"}, path):
            return None
        try:
            start = dt.date.fromisoformat(row.get("start"))
        except (TypeError, ValueError):
            start = None
        if start is None or not EARLIEST <= start <= self.today + dt.timedelta(days=RANGE_DAYS):
            self.error(path, "start must be a day like 2027-01-11, within a year.")
            return None
        form = self.clean(CadenceForm, row, path, instance=Cadence(user=self.user, start=start))
        return form and form.instance

    # -- alcohol. Only what was drunk, so there is nothing planned here. What the member recorded for a day wins over the file

    def alcohol(self):
        given = self.section(self.wellness, "alcohol", "alcohol")
        if not given:
            return None
        self.known(given, {"episodes", "alcohol_free_days", "favorites"}, "alcohol")
        s, user = self.new_section("alcohol"), self.user
        kinds = dict(Episode.KINDS)
        mine = list(Episode.objects.filter(user=user))
        there = Counter(self.episode_says({f: getattr(e, f) for f in alcohol.FIELDS}) for e in mine)
        per_day = Counter(e.date for e in mine)
        my_free = set(AlcoholFreeDay.objects.filter(user=user).values_list("date", flat=True))
        rest, same, in_meals = [], 0, 0
        for i, row in enumerate(self.rows(given, "episodes", "alcohol.episodes", ALCOHOL_LIMITS["episodes"]), start=1):
            e = self.episode(row, f"alcohol.episodes {i}")
            if e is None:
                continue
            if there[self.episode_says(e)] > 0:
                there[self.episode_says(e)] -= 1
                same += 1
            else:
                rest.append((e, row.get("counted_in_meal") is True))
        left = Counter()  # mine that the file has nothing equal to, by when and what
        for says, n in there.items():
            left[says[:2]] += n
        new, differs, on_free = [], 0, 0
        for e, in_meal in rest:
            if left[(e["started_at"], e["kind"])] > 0:  # corrected since the export: a second one would count it twice
                left[(e["started_at"], e["kind"])] -= 1
                differs += 1
            elif e["date"] in my_free:
                on_free += 1
            else:
                new.append(e)
                in_meals += in_meal
        for date, n in sorted(Counter(e["date"] for e in new).items()):
            if n + per_day[date] > alcohol.MAX_PER_DAY:
                self.error("alcohol.episodes", f"{_day(date)} would have more than {alcohol.MAX_PER_DAY} entries.")
        days = self.free_days(given, {e["date"] for e, _in_meal in rest})
        recorded = {d for d in days if per_day[d]}
        free = sorted(days - my_free - recorded)
        for e in sorted(new, key=lambda e: e["started_at"]):
            tz = zone(e["timezone"])
            start, end = e["started_at"].astimezone(tz), e["finished_at"] and e["finished_at"].astimezone(tz)
            finished = end and (f"{end:%H:%M}" if end.date() == e["date"] else f"{_day(end.date())}, {end:%H:%M}")
            s.add(f"{_day(e['date'])}, {start:%H:%M}: {e['name'] or kinds[e['kind']]}", self.drink_text(e), more=self.more(
                finished=finished, drink_kcal=e["energy_kcal"], context=", ".join(label for c, label in Episode.TAGS if c in e["tags"]), note=e["notes"],
                timezone=e["timezone"] if e["timezone"] != str(self.profile.tz) else ""))
        for d in free:
            s.add(_day(d), "No alcohol")
        favorites, have = [], [{f: getattr(x, f) for f in alcohol.DRINK} for x in Favorite.objects.filter(user=user)]
        for i, row in enumerate(self.rows(given, "favorites", "alcohol.favorites", ALCOHOL_LIMITS["favorites"]), start=1):
            path = f"alcohol.favorites {i}"
            form = self.clean(DrinkForm, row, path, names=self.DRINK_NAMES) if self.known(row, self.DRINK_FIELDS, path) else None
            if form and form.drink() not in have + favorites:
                favorites.append(form.drink())
                s.add(f"Favorite: {form.drink()['name'] or kinds[form.drink()['kind']]}", self.drink_text(form.drink()), more=self.more(drink_kcal=form.drink()["energy_kcal"]))
        if favorites and len(have) + len(favorites) > alcohol.MAX_FAVORITES:
            self.error("alcohol.favorites", f"your account can have at most {alcohol.MAX_FAVORITES}, and has {len(have)}.")
        if same or days & my_free:
            s.notes.append(f"{_plural(same + len(days & my_free), 'record')} already in your account.")
        if differs or on_free or recorded:
            s.notes.append(f"{_plural(differs + on_free + len(recorded), 'record')} left out: you recorded something else for that day or time, which stays as it is.")
        if in_meals:
            s.notes.append(f"{_plural(in_meals, 'drink')} counted in a meal in the file. That link isn't imported: choose the meal again if you still want it.")
        s.todo = {"episodes": new, "free": free, "favorites": favorites}
        return s

    DRINK_NAMES = {"kind": "type", "abv": "abv_percent", "tags": "context"}
    DRINK_FIELDS = {"type", "name", "amount", "unit", "abv_percent", "energy_kcal"}

    @staticmethod
    def episode_says(e):
        return (e["started_at"], e["kind"], *(tuple(e[f]) if f == "tags" else e[f] for f in alcohol.FIELDS if f not in ("started_at", "kind")))

    def drink_text(self, d):
        unit = dict(Episode.UNITS)[d["unit"]]
        return " · ".join([dict(Episode.KINDS)[d["kind"]], f"{units.number(d['amount'])} {unit}" if d["amount"] is not None else "amount not known",
                           f"{units.number(d['abv'])}% ABV" if d["abv"] is not None else "strength not known"])

    def moment(self, row, key, path):
        """An ISO moment with its offset, or None with an error noted."""
        try:
            at = dt.datetime.fromisoformat(row[key])
            if at.tzinfo is None or not EARLIEST.year <= at.year <= self.today.year + 1:
                raise ValueError
            return at.astimezone(dt.UTC)
        except (KeyError, TypeError, ValueError, OverflowError):
            self.error(f"{path}.{key}", "must be a moment with its offset, like 2027-01-11T19:00:00+00:00, that isn't too far away.")

    def episode(self, row, path):
        if not self.known(row, self.DRINK_FIELDS | {"date", "timezone", "started_at", "finished_at", "notes", "context", "counted_in_meal"}, path):
            return None
        tz = zone(row.get("timezone") or str(self.profile.tz))
        if tz is None:
            self.error(f"{path}.timezone", "isn't a timezone this app knows.")
            return None
        if row.get("counted_in_meal") not in (True, False, None):
            self.error(f"{path}.counted_in_meal", "must be true or false.")
            return None
        form = self.clean(EpisodeRow, row, path, names=self.DRINK_NAMES)
        start = self.moment(row, "started_at", path)
        end = self.moment(row, "finished_at", path) if row.get("finished_at") is not None else None
        if form is None or start is None or (end is None and row.get("finished_at") is not None):
            return None
        date = start.astimezone(tz).date()
        if row.get("date") not in (None, date.isoformat()):
            self.error(f"{path}.date", "isn't the day it started in its timezone.")
            return None
        e = {**form.drink(), "date": date, "timezone": str(tz), "started_at": start, "finished_at": end, "notes": form.cleaned_data["notes"],
             "tags": [c for c, _label in Episode.TAGS if c in form.cleaned_data["tags"]]}
        if why := alcohol.problem(self.user, e):
            self.error(path, why)
            return None
        return e

    def free_days(self, given, drinking):
        """The file's alcohol-free days. One that also has a drink in the file is a mistake only the member can settle."""
        value, days = given.get("alcohol_free_days") or [], set()
        if not isinstance(value, list) or len(value) > ALCOHOL_LIMITS["alcohol_free_days"]:
            self.error("alcohol.alcohol_free_days", f"must be a list of at most {ALCOHOL_LIMITS['alcohol_free_days']} days.")
            return days
        for i, d in enumerate(value, start=1):
            try:
                day = dt.date.fromisoformat(d)
            except (TypeError, ValueError):
                day = None
            if day is None or not EARLIEST <= day <= self.today:
                self.error(f"alcohol.alcohol_free_days {i}", "must be a day like 2027-01-11, not later than today.")
            elif day in drinking:
                self.error(f"alcohol.alcohol_free_days {i}", "also has a drink in this file. A day can't be both.")
            else:
                days.add(day)
        return days

    # -- equipment and goals: checked here, then previewed and approved on the existing settings page

    def settings(self):
        p, d, changes = self.profile, self.data, {}
        if not any(d.get(k) for k in ("equipment", "goals", "full_body")):
            return None
        s = Section(SETTINGS, "Equipment and goals", chosen=self.revision)
        if d.get("equipment") is not None:
            given = d["equipment"] if isinstance(d["equipment"], list) else [None]
            codes = [x.get("id") if isinstance(x, dict) else x for x in given]
            if any(not isinstance(c, str) or c not in EQUIPMENT_LABELS for c in codes):
                self.error("equipment", "use only: " + ", ".join(EQUIPMENT_LABELS) + ".")
            elif sorted(set(codes)) != sorted(p.equipment or []):
                changes["equipment"] = sorted(set(codes))
                s.add("Equipment", ", ".join(EQUIPMENT_LABELS[c] for c in sorted(set(codes))) or "None", ", ".join(EQUIPMENT_LABELS.get(c, c) for c in p.equipment) or "None", "changed")
        goals = self.section(d, "goals", "goals")
        if goals and self.known(goals, {"pullups", "check_in_date"}, "goals"):
            n, day = goals.get("pullups", p.goal_pullups), goals.get("check_in_date")
            if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= 99:
                self.error("goals.pullups", "must be a whole number from 1 to 99.")
            elif n != p.goal_pullups:
                changes["goal_pullups"] = n
                s.add("Pull-up goal", str(n), str(p.goal_pullups), "changed")
            try:
                day = dt.date.fromisoformat(day) if day is not None else None
            except (TypeError, ValueError):
                self.error("goals.check_in_date", "must be a day like 2027-06-01.")
            else:
                if day and self.today <= day <= self.today + dt.timedelta(days=3660) and day != p.target_date:
                    changes["target_date"] = day.isoformat()
                    s.add("Check-in date", _day(day), _day(p.target_date) if p.target_date else "None", "changed")
        body = self.section(d, "full_body", "full_body")
        if body and self.known(body, {"focus", "weights"}, "full_body"):
            self.weights(s, self.section(body, "weights", "full_body.weights"), changes)
        s.todo = {"changes": changes}
        return s if s.rows or s.notes else None

    def weights(self, s, given, changes):
        if not given or not self.known(given, {"unit", "bench", *loads.KINDS}, "full_body.weights"):
            return
        unit = given.get("unit")
        lists = [given.get(k) or [] for k in loads.KINDS]
        if unit not in loads.UNITS or not isinstance(given.get("bench", False), bool) or not all(
                isinstance(x, list) and all(isinstance(w, int | float) and not isinstance(w, bool) for w in x) for x in lists):
            self.error("full_body.weights", "needs a unit (kg or lb), and lists of numbers.")
            return
        try:
            new = {"unit": unit, "bench": given.get("bench", False), **{k: loads.parse(loads.show(x), unit) for k, x in zip(loads.KINDS, lists, strict=True)}}
        except ValueError as e:
            self.error("full_body.weights", str(e))
            return
        if "strength" not in self.on:
            s.notes.append("Weights are left out: full-body strength training is off.")
        elif loads.count(new) and new != (self.profile.strength_gear or {}):
            changes["strength_gear"] = new
            s.add("Weights", weights_text(new), weights_text(self.profile.strength_gear), "changed")


def weights_text(gear):
    gear = gear or {}
    parts = [f"{word}: {loads.show(gear[k])} {gear['unit']}" for k, word in zip(loads.KINDS, ("pairs", "singles", "kettlebells"), strict=True) if gear.get(k)]
    return ", ".join(parts + (["bench"] if gear.get("bench") else [])) or "None"


def slots_text(slots):
    return ", ".join(units.slot_text(x) for x in slots)


def check(user, data):
    """What this file would do for this member. Nothing in it is written."""
    return Check(user, data).run()


# ---- the upload, its preview and applying it ------------------------------------------------------------------------------

def forget_previews(older_than=None, user=None):
    """Delete the contents of imports nobody applied. They hold what the member typed about their health."""
    waiting = ImportAudit.objects.filter(kind="wellness", status="previewed")
    if user is not None:
        waiting = waiting.filter(user=user)
    if older_than is not None:
        waiting = waiting.filter(created_at__lt=timezone.now() - older_than)
    return waiting.delete()[0]


def upload(user, data, filename):
    """Store a file behind a one-time token. Returns (audit or None, errors). Only one waits for an answer at a time."""
    keep = {"schema_version", "rationale", "wellness", "replace_planned_meals", "equipment", "goals", "full_body"}
    data = {k: v for k, v in data.items() if data.get("schema_version") == SCHEMA or k in keep}  # an export's workouts aren't kept
    result = check(user, data)
    if not result.errors and not result.sections:
        result.errors.append("There is nothing in this file that can be imported here." + (
            " Tick the optional features when you export." if data["schema_version"] == EXPORT_SCHEMA else ""))
    if result.errors:
        return None, result.errors
    forget_previews(user=user)
    return ImportAudit.objects.create(user=user, kind="wellness", token=secrets.token_urlsafe(24), filename=filename, payload=data,
                                      status="previewed"), []


class Changed(Exception):
    """What the import would do is no longer what the preview showed. Nothing was written."""


@transaction.atomic
def apply(user, token, chosen, digest):
    """Write the chosen sections, all or nothing. Returns the audit and the settings to review next, if any. An import that
    was applied before changes nothing."""
    for code in SECTIONS:  # first, and in this order: see services.set_enabled
        try:
            services.require_on(user, code)
        except services.ModuleOff:
            pass  # its section is shown as off and can't be chosen
    audit = ImportAudit.objects.select_for_update().get(token=token, user=user, kind="wellness")
    if audit.status != "previewed":
        return audit, {}
    result = check(user, audit.payload)
    if result.errors or result.digest != digest:
        raise Changed
    summary, settings = {}, {}
    for s in result.sections:
        if s.off or s.code not in chosen or not s.rows:
            continue
        if s.code == SETTINGS:
            settings = s.todo["changes"]
            continue
        WRITE[s.code](user, s.todo)
        summary[s.code] = dict(Counter(r["kind"] for r in s.rows))
    audit.status, audit.applied_at, audit.payload, audit.summary = "applied", timezone.now(), {}, summary
    audit.save(update_fields=["status", "applied_at", "payload", "summary"])
    return audit, settings


def _write_entries(user, module, rows):
    return DayEntry.objects.bulk_create([
        DayEntry(user=user, module=module, **{k: e[k] for k in ("title", "date", "time", "note", "status", "done_at")}) for e, _row, _path in rows])


def _write_nutrition(user, todo):
    if todo["remove"]:
        nutrition.ensure(user, max(e.date for e in todo["remove"]))  # a repeat's coming day is written first, so that it stays deleted
        mine = DayEntry.objects.filter(user=user, module="nutrition", status="planned", meal_photos__isnull=True)
        mine.filter(Q(pk__in=[e.pk for e in todo["remove"] if e.pk]) | Q(origin__in=[e.origin for e in todo["remove"] if not e.pk])).delete()
    recipes, made = {None: None}, {}
    for key, r in todo["recipes"].items():
        if isinstance(r, dict):
            says = tuple(r.values())
            made[says] = r = made.get(says) or nutrition.save_recipe(user, None, r)
        recipes[key] = r
    rows = todo["entries"]
    Meal.objects.bulk_create([Meal(entry=entry, **{**row["clean"], "recipe": recipes[row["clean"]["recipe"]]})
                              for entry, (_e, row, _path) in zip(_write_entries(user, "nutrition", rows), rows, strict=True) if "clean" in row])
    for d in todo["repeats"]:
        nutrition.restore_repeat(user, {**{k: v for k, v in d.items() if k != "taken"}, "recipe": recipes[d["recipe"]]}, d["taken"])
    if todo["preferences"]:
        nutrition.set_preferences(user)
        nutrition.set_preferences(user, **todo["preferences"])


def _write_supplements(user, todo):
    products = {None: None}
    for key, p in todo["products"].items():
        products[key] = supplements.restore(user, **p) if isinstance(p, dict) else p
    for have, slots in todo["retime"]:
        supplements.retime(user, have.pk, slots)
    rows = todo["entries"]
    Dose.objects.bulk_create([Dose(entry=entry, supplement=products[row["clean"]["product"]], **{k: v for k, v in row["clean"].items() if k != "product"})
                              for entry, (_e, row, _path) in zip(_write_entries(user, "supplements", rows), rows, strict=True) if "clean" in row])


def _write_measurements(user, todo):
    measurements.restore_readings(user, todo["readings"])
    _write_entries(user, "measurements", todo["entries"])
    for c in todo["reminders"]:
        measurements.save_cadence(user, c)
    for key, unit in todo["units"].items():
        measurements.set_display_unit(user, key, unit)


WRITE = {"nutrition": _write_nutrition, "supplements": _write_supplements, "measurements": _write_measurements, "alcohol": alcohol.restore}


# ---- the format, for people and AI assistants -----------------------------------------------------------------------------

ALCOHOL_RULES = [  # in the schema only where the feature is offered
    "wellness.alcohol.episodes: only what the member really drank, never a plan. type (" + ", ".join(c for c, _label in Episode.KINDS) + "), started_at "
    "and finished_at (ISO moments with their offset, finished_at may be left out), timezone, amount with unit (" + ", ".join(estimates.ML) + "), abv_percent, "
    "energy_kcal of the whole drink, name, notes, context (" + ", ".join(c for c, _label in Episode.TAGS) + "). Leave out what isn't known; never guess it.",
    "wellness.alcohol.alcohol_free_days: days the member says were without alcohol. A day without a record is unknown and must not be listed.",
    "wellness.alcohol.favorites: type, name, amount, unit, abv_percent, energy_kcal.",
]


def schema():
    return {
        "schema_version": SCHEMA,
        "rules": [
            "Every part is optional. An export of Project12 (project12.export.v1) with the optional features included is read too.",
            "An import adds; it never changes or deletes anything recorded. What is already there is recognised and left alone.",
            "Each feature must already be on in the member's profile. A file can't turn one on.",
            "wellness.entries: module (nutrition, supplements or measurements), title, date, time (HH:MM or null), note, status (planned, "
            "done or skipped). done_at, an ISO time with its offset, is needed for done entries and only for those.",
            "A meal entry may have meal: label, recipe (an id from nutrition.recipes), amount, unit, cook_for, adaptation.",
            "wellness.nutrition: recipes (id, title, servings, minutes, ingredients one per line, instructions), repeats (title, start, every 1, 7 or 14 "
            "days, until), food_preferences (used only when the member has none).",
            "replace_planned_meals (from, to): takes the meals that are still planned on those days off the plan before the new ones are added.",
            "wellness.supplements: only what the member already takes, exactly as they gave it. Never suggest a product, an amount or how often. "
            "For one that is already there, only its times can change, and only to the same number of times a day.",
            "List a supplement once per strength, with all its times. A planned dose its schedule already covers is left out.",
            "Supplement times: up to 3 clock times like 08:00, or " + ", ".join(c for c, _label in units.LABELS) + ".",
            "wellness.measurements.readings: metric and unit from the lists below, or a name and unit of the member's own; value, date.",
            *(ALCOHOL_RULES if settings.P12_ALCOHOL else []),
            "equipment, goals and full_body.weights are shown with what they do to the plan, and approved separately.",
            "Plain text only, no HTML. Photos are never included.",
            "Unknown fields are refused.",
        ],
        "metrics": {m.code: {"name": m.label, "units": m.units} for m in catalog.METRICS},
        "supplement_forms": [c for c, _label in units.FORMS],
        "equipment_ids": list(EQUIPMENT_LABELS),
        "limits": {**LIMITS, **(ALCOHOL_LIMITS if settings.P12_ALCOHOL else {})},
        "example": example(dt.date(2027, 1, 11)),
    }


def example(day):
    """Synthetic. Tests import it, so it always matches the format."""
    def on(n):
        return (day + dt.timedelta(days=n)).isoformat()
    return {
        "schema_version": SCHEMA, "rationale": "Synthetic example: two dinners, one of them every week.",
        "wellness": {
            "nutrition": {"recipes": [{"id": "soup", "title": "Lentil soup", "servings": 4, "minutes": 35,
                                       "ingredients": "300 g red lentils\n2 carrots\n1 onion", "instructions": "Simmer for 25 minutes."}],
                          "repeats": [{"id": "weekly", "title": "Lentil soup", "label": "Dinner", "recipe": "soup", "start": on(0), "every": 7, "time": "18:30"}]},
            "entries": [{"module": "nutrition", "title": "Baked potatoes and salad", "date": on(1), "time": "18:30", "status": "planned",
                         "meal": {"label": "Dinner"}}],
            "supplements": [{"name": "Sample supplement", "form": "tablet", "quantity": 1, "instructions": "As on the member's own label",
                             "repeat": "daily", "start_date": on(0), "times": ["breakfast"]}],
            "measurements": {"reminders": [{"title": "Waist", "group": "body", "every": 2, "unit": "weeks", "start": on(0)}]},
        },
        "goals": {"pullups": 10},
    }
