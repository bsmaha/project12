"""The one file a member's own program travels in (#66, docs/OWN-PROGRAM.md): its format, the check every file passes and
the prompt that asks an AI for one. Pure functions, no database and no network.

A file holds a year as a few stages. Each stage has one typical week, how each exercise progresses (one of RULES) and when
to move on. The app fills the calendar; the file never lists days of the year. The check never repairs a file: what the
engine can't do exactly as written is an error, in words the member can send back to their AI.
"""
import json
import math
import re
import unicodedata

from . import catalog, engine, library, loads
from . import stages as S

FORMAT = "project12.program.v1"
MAX_BYTES = 128 * 1024
MINUTES = (10, 15, 20, 30, 45, 60, 75, 90, 120)  # to choose from; a file may have any number up to the longest workout
MAX_MINUTES = engine.OWN_MAX_MINUTES
MIN_STAGES, MAX_STAGES = 1, 8
MIN_STAGE_WEEKS, MAX_STAGE_WEEKS = 1, 52
MIN_WEEKS, MAX_WEEKS, YEAR_WEEKS = 4, 60, 52
MAX_EXERCISES = 15
REST = (10, 600)
MAX_ERRORS = 25
# When the preview points something out. These start a note, nothing else: they are not limits, and no professional set them.
WEEKLY_SETS, JUMP, FEW_SETS = 20, 1.5, 10
FULL_SHARE = 0.75  # of a stage's planned workouts done in full before the next stage can open
STRICT = ("pull-up", "chin-up")
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DAY_NAMES = dict(zip(DAYS, ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"), strict=True))
# Every progression the engine can do. Each step needs comfortable sessions and the member's own yes: never time alone.
RULES = {
    "hold": "Stays the same.",
    "add_reps": "Adds reps up to up_to, then stays.",
    "add_time": "Adds seconds up to up_to, then stays.",
    "add_weight": "Adds reps up to up_to, then takes the next weight I own and starts again at reps.",
    "add_sets": f"Adds reps or seconds up to up_to, then adds a set, up to {engine.OWN_MORE_SETS} more than at the start, while the workout still fits my time.",
}
TIME_RULE = ("Time: 180 seconds of warm-up, plus for each exercise 30 seconds + sets x work + (sets - 1) x rest. Work is 3 seconds per rep, "
             "or the seconds of a hold, and double when it says \"each side\".")
TOP_KEYS = {"format", "name", "summary", "minutes", "stages", "exercises"}
MAX_OWN = 40
OWN_ID = re.compile(r"my-[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?")
TYPES = ("Pull", "Push", "Legs", "Core", "Shoulder care", "Mobility", "Full body", "Cardio")
GEAR_CODES = ("high_bar", "low_bar", "rings", "parallel_bars", "band", "dumbbell", "step", "bench")
WEIGHTS = ("dumbbell", "pair", "kettlebell")
OWN_KEYS = {"id", "name", "type", "unit", "each_side", "equipment", "other_equipment", "weights", "overhead", "steps", "stop_if", "rest_seconds", "video"}
OVERHEAD_WORDS = re.compile(r"\b(hang(?:s|ing)?|overhead|(?:above|over) (?:(?:your|the) )?head|(?:pull|chin|muscle)[ -]?ups?|handstands?|pull[ -]?downs?)\b", re.I)
STAGE_KEYS = {"name", "purpose", "weeks", "workouts", "move_on_when"}


class Unreadable(ValueError):
    """Not JSON at all. The message can be shown."""


# ---- reading --------------------------------------------------------------------------------------------------------

def parse(raw):
    """The JSON object in a file or in a pasted answer, which may have words or a code fence around it."""
    from wellness import exchange
    if isinstance(raw, bytes):
        if len(raw) > MAX_BYTES:
            raise Unreadable(f"A program file can't be larger than {MAX_BYTES // 1024} KB.")
        try:
            raw = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise Unreadable("That file isn't text. Save it as a .json file.") from None
    if len(raw.encode("utf-8", "replace")) > MAX_BYTES:
        raise Unreadable(f"A program can't be larger than {MAX_BYTES // 1024} KB.")
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end < start:
        raise Unreadable("There is no program in that. It starts with { and ends with }.")
    text = raw[start:end + 1]
    # phones turn quotes and spaces into typographic ones when an answer is copied
    for attempt in (text, text.translate({0x201c: '"', 0x201d: '"', 0xa0: " "})):
        try:
            return exchange.read_json(attempt.encode("utf-8", "replace"))
        except exchange.Unreadable:
            continue
    raise Unreadable("That isn't complete, valid JSON. Part of it may be missing.")


# ---- checking -------------------------------------------------------------------------------------------------------

def allowed(inp):
    """The exercises this member may be given, in catalog order: usable with their equipment, safety answers and this server."""
    return [e for e in catalog.EXERCISES if e["stage"] in S.active_stages() and engine.usable(e["slug"], inp)
            and (not library.takes(e["slug"]) or loads.options(e["slug"], inp.get("gear")))]


def usual(slug, inp):
    """The sets and amounts the Project12 plan itself uses: a guide for the prompt, not a limit."""
    return engine.item_limits(slug, unit_of(slug), {"stage": max(S.active_stages()), "inputs": inp})


def unit_of(slug):
    return engine.EXERCISES[slug].get("unit", "reps")


def rules_for(slug):
    first = "add_time" if unit_of(slug) == "seconds" else "add_reps"
    return ["hold", first] + (["add_weight"] if library.takes(slug) else []) + ["add_sets"]


def bad_text(s):
    """Whether text holds something that can't be saved or shown: control characters, half characters (surrogates), marks that turn
    the reading direction around, and code points that aren't characters."""
    return any((unicodedata.category(c) in ("Cc", "Cs") and c not in "\n\r\t") or c in "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
               or ord(c) & 0xfffe == 0xfffe for c in s)


def _bad_place(data):
    """Where the first unusable text in a file is, in words, or None."""
    stack = [(data, "The file")]
    while stack:
        value, where = stack.pop()
        if isinstance(value, str) and bad_text(value):
            return where
        if isinstance(value, dict):
            if any(bad_text(k) for k in value):
                return where + ", a field name"
            stack += [(v, f"{where}, {k[:30]}") for k, v in value.items()]
        elif isinstance(value, list):
            stack += [(v, f"{where} {n}") for n, v in enumerate(value, start=1)]
    return None


def _whole(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _short(v):
    return str(v)[:40]


def _flag(v):
    return v is True or v is False


class _Check:
    def __init__(self, inp, known):
        self.inp, self.known, self.errors, self.warnings = inp, known, [], []
        self.allowed = {e["slug"] for e in allowed(inp)}

    def error(self, where, text):
        self.errors.append(f"{where}: {text}" if where else text)

    def keys(self, row, known, where):
        if not isinstance(row, dict):
            self.error(where, "must be a JSON object.")
            return False
        extra = sorted(str(k)[:30] for k in set(row) - known)
        if extra:
            self.error(where, f"has fields this format doesn't have: {', '.join(extra[:5])}. Remove them.")
        return True

    def text(self, row, key, where, most, required=True):
        v = row.get(key, "")
        v = " ".join(v.split()) if isinstance(v, str) else v
        if not isinstance(v, str) or len(v) > most or (required and not v):
            self.error(where, f"\"{key}\" must be plain text of {'1 to' if required else 'up to'} {most} characters.")
            return ""
        return v

    def run(self, data):
        from .exchange import _has_html
        if not isinstance(data, dict):
            self.error("", "The file must be one JSON object.")
            return None
        place = _bad_place(data)
        if place:  # first, so that no message repeats it
            self.error(place, "has characters that can't be saved, such as a control character or half of an emoji. Write it again as plain text.")
            return None
        if data.get("format") != FORMAT:
            self.error("", f"\"format\" must be exactly \"{FORMAT}\".")
            return None
        if _has_html(data):
            self.error("", "HTML or script content isn't allowed. Use plain text only.")
            return None
        self.keys(data, TOP_KEYS, "The file")
        out = {"format": FORMAT, "name": self.text(data, "name", "The file", 60),
               "summary": self.text(data, "summary", "The file", 400, required=False), "minutes": data.get("minutes")}
        if not _whole(out["minutes"]) or not MINUTES[0] <= out["minutes"] <= MAX_MINUTES:
            self.error("The file", f"\"minutes\" must be {_range(MINUTES[0], MAX_MINUTES)}.")
            out["minutes"] = None
        own = self.own_exercises(data.get("exercises"))
        if own is None:
            return None
        with library.using(own):
            self.allowed |= {d["id"] for d in own if engine.usable(d["id"], self.inp)}
            return self.program(data, out, own)

    def own_exercises(self, rows):
        """The checked definitions of the exercises the file brings itself, or None when one of them is wrong."""
        if rows is None:
            return []
        if not isinstance(rows, list) or len(rows) > MAX_OWN:
            self.error("The file", f"\"exercises\" must be a list of at most {MAX_OWN} exercises of your own.")
            return None
        before = len(self.errors)
        found = [self.own_exercise(d) for d in rows]
        if len(self.errors) > before:
            return None
        ids = [d["id"] for d in found]
        for i in sorted({i for i in ids if ids.count(i) > 1}):
            self.error("exercises", f"{i} is defined twice. Give each exercise its own ID.")
        return found if len(self.errors) == before else None

    def own_exercise(self, d):
        if not self.keys(d, OWN_KEYS, "exercises, one of them"):
            return None
        slug, before = d.get("id"), len(self.errors)
        if not isinstance(slug, str) or not OWN_ID.fullmatch(slug):
            self.error("exercises", f"\"{_short(slug)}\" can't be an ID. Start with my- and use small letters, numbers and dashes, up to 42 characters.")
            return None
        out = {"id": slug, "name": self.text(d, "name", slug, 60), "type": d.get("type"), "unit": d.get("unit"), "each_side": d.get("each_side", False),
               "equipment": d.get("equipment"), "other_equipment": self.text(d, "other_equipment", slug, 80, required=False),
               "weights": d.get("weights", []), "overhead": d.get("overhead"), "stop_if": self.text(d, "stop_if", slug, 200, required=False),
               "rest_seconds": d.get("rest_seconds", 75), "video": ""}
        if out["type"] not in TYPES:
            self.error(slug, f"\"type\" must be one of {', '.join(TYPES)}.")
        if out["unit"] not in ("reps", "seconds"):
            self.error(slug, "\"unit\" must be reps or seconds.")
        if not _flag(out["each_side"]):
            self.error(slug, "\"each_side\" must be true or false.")
        if not _flag(out["overhead"]):
            self.error(slug, "\"overhead\" is needed: true when I hang from something or my hands go above my head, otherwise false.")
        for key, known in (("equipment", GEAR_CODES), ("weights", WEIGHTS)):
            v = out[key]
            if not isinstance(v, list) or any(x not in known for x in v if isinstance(x, str)) or not all(isinstance(x, str) for x in v):
                self.error(slug, f"\"{key}\" must be a list with none or some of {', '.join(known)}.")
            else:
                out[key] = sorted(set(v))
        if not _whole(out["rest_seconds"]) or not REST[0] <= out["rest_seconds"] <= REST[1]:
            self.error(slug, f"\"rest_seconds\" must be from {REST[0]} to {REST[1]}.")
        steps = d.get("steps")
        if not isinstance(steps, list) or not 2 <= len(steps) <= 10 or not all(isinstance(x, str) and 0 < len(x.strip()) <= 300 for x in steps):
            self.error(slug, "\"steps\" must list 2 to 10 short steps that say how to do it, each up to 300 characters.")
            return None
        out["steps"] = [" ".join(x.split()) for x in steps]
        if len(self.errors) > before:
            return None
        words = OVERHEAD_WORDS.search(" ".join([out["name"], *out["steps"]]))
        if self.inp["overhead_restricted"] and (out["overhead"] or words):
            self.error(slug, "my safety answers rule out hanging and work above the head" + (
                "." if out["overhead"] else f", and its text says \"{words[0]}\". If it means something else, write it differently.") + " Otherwise use another exercise.")
            return None
        out["overhead"] = out["overhead"] or bool(words)  # so that safety answers given later leave it out as well
        gear = set(self.inp["equipment"])
        if not set(out["equipment"]) <= gear:
            self.error(slug, f"needs equipment I didn't list ({', '.join(sorted(set(out['equipment']) - gear))}). Use another exercise.")
        elif out["weights"] and not set(loads.needs(out["weights"])) & gear:
            self.error(slug, f"needs a weight I didn't list ({' or '.join(out['weights'])}). Use another exercise.")
        if d.get("video"):
            from .videos import linked_id
            found = linked_id(d["video"])
            if found:
                out["video"] = f"https://www.youtube.com/watch?v={found}"
            else:
                self.warnings.append(f"The video link of {out['name']} is left out: only a full https link to one YouTube video works.")
        return out if len(self.errors) == before else None

    def program(self, data, out, own):
        stages = data.get("stages")
        if not isinstance(stages, list) or not MIN_STAGES <= len(stages) <= MAX_STAGES:
            self.error("The file", f"\"stages\" must list {MIN_STAGES} to {MAX_STAGES} stages.")
            return None
        out["stages"] = [self.stage(s, i, len(stages)) for i, s in enumerate(stages, start=1)]
        if self.errors:
            return None
        self.whole(out)
        used = {x["id"] for s in out["stages"] for w in s["workouts"] for x in w["exercises"]}
        kept = [d for d in own if d["id"] in used]
        if kept:
            out["exercises"] = kept
        names = {e["name"].lower(): e["slug"] for e in catalog.EXERCISES}
        for d in own:
            if d["id"] not in used:
                self.warnings.append(f"{d['name']} isn't in any workout, so it's left out.")
            elif d["name"].lower() in names:
                self.warnings.append(f"{d['name']} is also in the Project12 library, with its own steps. This program uses the one from the file.")
            elif d["other_equipment"]:
                self.warnings.append(f"{d['name']} needs: {d['other_equipment']}. Project12 can't check that you have it.")
        return None if self.errors else out

    def whole(self, out):
        weeks = sum(s["weeks"] for s in out["stages"])
        if not MIN_WEEKS <= weeks <= MAX_WEEKS:
            self.error("The file", f"the stages add up to {weeks} weeks. Use {MIN_WEEKS} to {MAX_WEEKS}, about {YEAR_WEEKS} for a year.")
        elif weeks < 44:
            self.warnings.append(f"This program covers about {weeks} weeks, not a whole year.")
        now = sorted(self.inp["days"], key=DAYS.index)
        for i, s in enumerate(out["stages"], start=1):
            days = [w["day"] for w in s["workouts"]]
            if days != now:
                self.warnings.append(f"Training days change to {', '.join(DAY_NAMES[d] for d in days)}" + (f" in stage {i}." if i > 1 else "."))
            now = days
        self.warnings += self.long_days(out)
        best = self.known
        for i, s in enumerate(out["stages"]):
            self.warnings += stage_notes(out["stages"], i, self.inp, best, planned=i > 0 and best != self.known)
            best = max([best or 0, *(x.get("up_to", x["reps"]) for w in s["workouts"] for x in w["exercises"] if x["id"] in STRICT)]) or best

    def long_days(self, out):
        """One note per stage with workouts over the time the member has. They decide: it never stops a file."""
        have, notes = self.inp.get("limit_minutes") or out["minutes"], []
        for i, s in enumerate(out["stages"], start=1):
            days = []
            for w in s["workouts"]:
                now, later = engine.day_seconds([stored(x) for x in w["exercises"]]), engine.fullest([stored(x, s.get("move_on_when")) for x in w["exercises"]])
                start, top = math.ceil(now / 60), math.ceil(later / 60)
                if now > have * 60 or later > have * 60 * engine.OWN_TIME:  # a minute more at the very top isn't worth a note
                    days.append(f"{DAY_NAMES[w['day']]} {start}" + (f" to {top}" if top > start else ""))
            if days:
                notes.append(f"Stage {i} takes longer than your {have} minutes: {', '.join(days)} minutes.")
        return notes

    def stage(self, s, n, of):
        where = f"Stage {n}"
        if not self.keys(s, STAGE_KEYS, where):
            return None
        out = {"name": self.text(s, "name", where, 60), "purpose": self.text(s, "purpose", where, 300), "weeks": s.get("weeks")}
        if not _whole(out["weeks"]) or not MIN_STAGE_WEEKS <= out["weeks"] <= MAX_STAGE_WEEKS:
            self.error(where, f"\"weeks\" must be a whole number from {MIN_STAGE_WEEKS} to {MAX_STAGE_WEEKS}.")
        workouts = s.get("workouts")
        if not isinstance(workouts, list) or not 1 <= len(workouts) <= 7:
            self.error(where, "\"workouts\" must list 1 to 7 workouts, the ones of one week.")
            return None
        found = [self.workout(w, where) for w in workouts]
        if any(w is None for w in found):
            return None
        found.sort(key=lambda w: DAYS.index(w["day"]))
        if len({w["day"] for w in found}) < len(found):
            self.error(where, "has two workouts on the same day. Put them in one workout, or on different days.")
        out["workouts"] = found
        done = s.get("move_on_when")
        if done is not None or n < of:
            out["move_on_when"] = self.move_on(done, found, where)
        for w in found:  # what the workout grows to counts as well
            secs = engine.fullest([stored(i, out.get("move_on_when")) for i in w["exercises"]])
            if secs > MAX_MINUTES * 60 >= engine.day_seconds([stored(i) for i in w["exercises"]]):
                self.error(f"{where}, {w['day']}", f"grows to about {math.ceil(secs / 60)} minutes once every exercise is at its up_to. A workout can't be longer "
                                                   f"than {MAX_MINUTES} minutes, at any point.")
        return out

    def workout(self, w, where):
        if not self.keys(w, {"day", "title", "exercises"}, where + ", a workout"):
            return None
        day = w.get("day").strip().lower()[:3] if isinstance(w.get("day"), str) else None
        if day not in DAYS:
            self.error(where, f"\"day\" must be one of {', '.join(DAYS)}, not \"{_short(w.get('day'))}\".")
            return None
        where = f"{where}, {day}"
        title, items = self.text(w, "title", where, 60), w.get("exercises")
        if not isinstance(items, list) or not 1 <= len(items) <= MAX_EXERCISES:
            self.error(where, f"\"exercises\" must list 1 to {MAX_EXERCISES} exercises.")
            return None
        found = [self.item(i, where) for i in items]
        if any(i is None for i in found):
            return None
        twice = sorted({i["id"] for i in found if sum(j["id"] == i["id"] for j in found) > 1})
        if twice:
            self.error(where, f"{', '.join(twice)} is listed twice. List each exercise once in a workout.")
        secs = engine.day_seconds([stored(i) for i in found])
        if secs > MAX_MINUTES * 60:
            self.error(where, f"takes about {math.ceil(secs / 60)} minutes with warm-up and rests. A workout can't be longer than {MAX_MINUTES} minutes.")
        return {"day": day, "title": title, "exercises": found}

    def item(self, it, where):
        if not self.keys(it, {"id", "sets", "reps", "seconds", "progress", "up_to", "rest_seconds"}, where + ", an exercise"):
            return None
        slug = it.get("id")
        if not isinstance(slug, str) or slug.startswith(library.STORED) or slug not in engine.EXERCISES:
            self.error(where, f"\"{_short(slug)}\" isn't an exercise ID in my list, and \"exercises\" doesn't define it.")
            return None
        where = f"{where}, {slug}"
        if slug not in self.allowed:
            overhead = engine.EXERCISES[slug].get("overhead") and self.inp["overhead_restricted"]
            self.error(where, "my safety answers rule out hanging and overhead pulling. Use another exercise from my list." if overhead
                       else "needs equipment or a weight I didn't list. Use another exercise from my list.")
            return None
        lim, before = engine.own_range(slug), len(self.errors)
        unit = unit_of(slug)
        other = "reps" if unit == "seconds" else "seconds"
        if other in it:
            self.error(where, f"is measured in {unit}, so write \"{unit}\", not \"{other}\".")
        sets, amount, progress, rest = it.get("sets"), it.get(unit), it.get("progress"), it.get("rest_seconds")
        if not _whole(sets) or not lim["min_sets"] <= sets <= lim["max_sets"]:
            self.error(where, f"\"sets\" must be {_range(lim['min_sets'], lim['max_sets'])}.")
        if other not in it and (not _whole(amount) or not lim["lo"] <= amount <= lim["hi"]):
            self.error(where, f"\"{unit}\" must be {_range(lim['lo'], lim['hi'])}.")
        if progress not in rules_for(slug):
            self.error(where, f"\"progress\" must be one of {', '.join(rules_for(slug))}.")
        if rest is not None and (not _whole(rest) or not REST[0] <= rest <= REST[1]):
            self.error(where, f"\"rest_seconds\" must be from {REST[0]} to {REST[1]}.")
        up_to = it.get("up_to")
        if progress == "hold":
            if up_to not in (None, amount):
                self.error(where, "\"hold\" stays the same, so leave out \"up_to\".")
        elif len(self.errors) == before and (not _whole(up_to) or not amount <= up_to <= lim["hi"]):
            self.error(where, f"\"up_to\" must be from {amount} to {lim['hi']}.")
        if len(self.errors) > before:
            return None
        out = {"id": slug, "sets": sets, unit: amount, "progress": progress}
        if progress != "hold":
            out["up_to"] = up_to
        if rest is not None:
            out["rest_seconds"] = rest
        return out

    def move_on(self, done, workouts, where):
        where += ", move_on_when"
        if not self.keys(done, {"exercise", "sets", "reps", "seconds"}, where):
            return None
        slug = done.get("exercise")
        mine = [i for w in workouts for i in w["exercises"] if i["id"] == slug]
        if not mine:
            self.error(where, f"\"{_short(slug)}\" isn't in this stage. Name one of this stage's exercises.")
            return None
        unit = unit_of(slug)
        if set(done) != {"exercise", "sets", unit} or not all(_whole(done[k]) and done[k] > 0 for k in ("sets", unit)):
            self.error(where, f"needs \"exercise\", \"sets\" and \"{unit}\", as whole numbers.")
            return None
        if not any(done[unit] <= i.get("up_to", i[unit]) and done["sets"] <= (
                min(engine.OWN_MAX_SETS, i["sets"] + engine.OWN_MORE_SETS) if i["progress"] == "add_sets" else i["sets"]) for i in mine):
            self.error(where, f"asks for {done['sets']} × {done[unit]} of {slug}, which this stage never reaches with its sets, "
                              "progress and up_to. Lower it, or raise up_to.")
        return {"exercise": slug, "sets": done["sets"], unit: done[unit]}


def _range(lo, hi):
    return f"a whole number from {lo} to {hi}" if lo != hi else f"exactly {lo}"


def check(data, inp, known=None):
    """(errors, warnings, the file in its canonical form or None). `inp`: engine.inputs of the member as they would train,
    plus `limit_minutes` when they said how long they have. `known`: strict pull-ups they can do, None when never checked.
    Errors are what the app can't read or run, or what equipment and safety answers rule out. How long, how often and how much is the
    member's own choice, so that is only a warning."""
    c = _Check(inp, known)
    out = c.run(data)
    errors = list(dict.fromkeys(c.errors))
    if len(errors) > MAX_ERRORS:
        errors = errors[:MAX_ERRORS] + [f"And {len(errors) - MAX_ERRORS} more problems of the same kind."]
    return errors, c.warnings, out if not errors else None


def _tops(it):
    """(sets, amount) an exercise can grow to in its stage."""
    more = engine.OWN_MORE_SETS if it["progress"] == "add_sets" else 0
    return min(engine.OWN_MAX_SETS, it["sets"] + more), it.get("up_to", it[unit_of(it["id"])])


def _listed(words):
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def _by_type(stage, grown):
    out = {}
    for w in stage["workouts"]:
        for x in w["exercises"]:
            kind = engine.EXERCISES[x["id"]]["pattern"].lower()
            out[kind] = out.get(kind, 0) + (_tops(x)[0] if grown else x["sets"])
    return out


def stage_notes(stages, i, inp, known, planned=False):
    """What stands out in stage i (from 0): more than the Project12 plan's usual numbers, little recovery, a big step up from before.
    Shown before the program starts and again before the stage opens. Notes only: it's the member's choice, and no note doesn't mean it's
    right for them. `known`: strict pull-ups they can do, or with `planned` what the stages before reach."""
    s, n, out = stages[i], i + 1, []
    items = [x for w in s["workouts"] for x in w["exercises"]]

    def dose(sets, amount, slug):
        return f"{sets} × {amount}{'s' if unit_of(slug) == 'seconds' else ''}"
    above = {}
    for x in items:
        (sets, amount), lim = _tops(x), usual(x["id"], inp)
        if sets > lim["max_sets"] or amount > lim["hi"]:
            above[x["id"]] = max(above.get(x["id"], (0, 0)), (sets, amount), key=lambda t: t[0] * t[1])
    if above:
        out.append(f"Stage {n} goes above Project12's usual numbers: " + "; ".join(
            f"{engine.EXERCISES[slug]['name']} up to {dose(*top, slug)} (usually up to {dose(usual(slug, inp)['max_sets'], usual(slug, inp)['hi'], slug)})"
            for slug, top in above.items()) + ".")
    many = [f"{sets} sets of {kind}" for kind, sets in _by_type(s, True).items() if sets > WEEKLY_SETS]
    if many:
        out.append(f"Stage {n} grows to {_listed(many)} exercises a week, which is a lot to recover from.")
    days = {w["day"]: {x["id"] for x in w["exercises"]} for w in s["workouts"]}
    pairs = [(a, b) for a, b in zip(DAYS, DAYS[1:] + DAYS[:1], strict=True) if a in days and b in days]
    if len(days) == 7:
        out.append(f"Stage {n} has a workout on all seven days, so there is no rest day.")
    elif pairs:
        same = [engine.EXERCISES[x]["name"].lower() for x in dict.fromkeys(x["id"] for x in items) if any(x in days[a] & days[b] for a, b in pairs)]
        out.append(f"Stage {n} has workouts on days in a row ({'; '.join(f'{DAY_NAMES[a]} and {DAY_NAMES[b]}' for a, b in pairs)}), without a rest day between them"
                   + (f". They repeat {_listed(same)}" if same else "") + ".")
    if i:
        jumps = []
        for slug in dict.fromkeys(x["id"] for x in items):
            before = next((found for t in reversed(stages[:i]) if (found := [x for w in t["workouts"] for x in w["exercises"] if x["id"] == slug])), [])
            now = max((x for x in items if x["id"] == slug), key=lambda x: x["sets"] * x[unit_of(slug)])
            top = max((_tops(x) for x in before), key=lambda t: t[0] * t[1], default=None)
            if top and now["sets"] * now[unit_of(slug)] >= JUMP * top[0] * top[1]:
                jumps.append(f"{engine.EXERCISES[slug]['name']} starts at {dose(now['sets'], now[unit_of(slug)], slug)}, after at most {dose(*top, slug)}")
        if jumps:
            out.append(f"Stage {n} is a big step up: {'; '.join(jumps)}.")
        was, starts = sum(_by_type(stages[i - 1], True).values()), sum(_by_type(s, False).values())
        if starts >= max(FEW_SETS, JUMP * was):
            out.append(f"Stage {n} starts with {starts} sets a week, after at most {was} in stage {i}.")
    ask = max(((x["reps"], w["day"]) for w in s["workouts"] for x in w["exercises"] if x["id"] in STRICT), key=lambda t: t[0], default=None)
    if ask and ask[0] > (known or 0):
        out.append(f"{DAY_NAMES[ask[1]]} in stage {n} asks for sets of {ask[0]} strict pull-ups or chin-ups. " + (
            f"The stages before it reach {known}." if planned else f"The most you've told us or logged is {known}." if known else "You haven't told us or logged any yet."))
    return out


def stored(it, done=None):
    """A file's exercise as the engine keeps it in a plan. `start` and `start_sets` are where a step back or a new weight returns to,
    `aim_sets` the sets its stage is left with, which keep their place in the workout. `done`: the stage's move_on_when."""
    amount = it[unit_of(it["id"])]
    out = {"exercise": it["id"], "sets": it["sets"], "target": amount, "progress": it["progress"], "up_to": it.get("up_to", amount),
           "start": amount, "start_sets": it["sets"]}
    if it.get("rest_seconds"):
        out["rest_seconds"] = it["rest_seconds"]
    if done and done["exercise"] == it["id"] and it["progress"] == "add_sets":
        out["aim_sets"] = done["sets"]
    return out


def sessions_needed(stage):
    return math.ceil(stage["weeks"] * len(stage["workouts"]) * FULL_SHARE)


# ---- the prompt -----------------------------------------------------------------------------------------------------

def _span(lo, hi):
    return f"{lo}-{hi}" if lo != hi else str(lo)


def compact(data):
    """JSON with one exercise per line: short enough to read, and to paste on a phone."""
    text = json.dumps(data, indent=1, ensure_ascii=False)
    return re.sub(r"\{[^{}\[\]]*\}", lambda m: re.sub(r"\s*\n\s*", " ", m[0]).replace("{ ", "{").replace(" }", "}"), text)


def _library(inp):
    rows = []
    for e in allowed(inp):
        slug, unit = e["slug"], unit_of(e["slug"])
        lim = usual(slug, inp)
        rows.append(" | ".join([
            slug, e["name"], e["pattern"], f"{_span(lim['min_sets'], lim['max_sets'])} sets", f"{_span(lim['lo'], lim['hi'])} {unit}" + (" each side" if e.get("per_side") else ""),
            f"rest {e.get('default_rest_seconds', 75)} s", ", ".join(rules_for(slug))]))
    return "\n".join(rows)


def _pick(have, *choices):
    return next((c for c in choices if c in have), None)


def example(inp, days, minutes):
    """A short made-up program that passes `check` for this member: it shows the shape, not what to train."""
    have = [e["slug"] for e in allowed(inp)]
    pull = _pick(have, "low-bar-row", "ring-row", "dumbbell-row", "band-row")
    base = [x for x in (pull, _pick(have, "incline-push-up"), _pick(have, "squat"), "plank") if x]
    turns = [base, base[1:] + base[:1], base[2:] + base[:2]]

    def item(slug, step):
        unit, lim = unit_of(slug), usual(slug, inp)
        start = min(lim["hi"], lim["lo"] + step * lim["inc"])
        return {"id": slug, "sets": lim["min_sets"], unit: start, "progress": rules_for(slug)[1], "up_to": min(lim["hi"], start + 2 * lim["inc"])}

    def stage(name, purpose, step):
        workouts = []
        for i, day in enumerate(sorted(days, key=DAYS.index)):
            items = []
            for slug in turns[i % 3]:
                trial = [*items, item(slug, step)]
                if items and engine.day_seconds([stored(x) for x in trial]) > minutes * 60:
                    break
                items = trial
            workouts.append({"day": day, "title": f"Workout {'ABCDEFG'[i]}", "exercises": items})
        key = workouts[0]["exercises"][0]
        unit = unit_of(key["id"])
        return {"name": name, "purpose": purpose, "weeks": 8, "workouts": workouts,
                "move_on_when": {"exercise": key["id"], "sets": key["sets"], unit: key["up_to"]}}
    return {"format": FORMAT, "name": "Example program", "summary": "One or two sentences about the program.", "minutes": minutes,
            "stages": [stage("Learn the movements", "Get used to training and move well.", 0),
                       stage("Build strength", "The same movements with more work.", 2)]}


SEX = {"female": "Female", "male": "Male"}
AGES = ("Under 18", "18-29", "30-39", "40-49", "50-59", "60-69", "70 or older")


def about(answers, inp, known):
    """What the prompt says about the member, one line each. The page shows the whole prompt, so nothing leaves unseen."""
    from accounts.models import EQUIPMENT_LABELS, EXPERIENCE_CHOICES
    gear = inp.get("gear") or {}
    have = [EQUIPMENT_LABELS[c] for c in inp["equipment"] if c in EQUIPMENT_LABELS]
    have += [f"{word}: {loads.show(gear[k])} {gear.get('unit', 'kg')}" for k, word in
             zip(loads.KINDS, ("dumbbell pairs", "single dumbbells", "kettlebells"), strict=True) if gear.get(k)]
    have += ["sturdy flat bench"] if gear.get("bench") else []
    lines = [f"Goal: {answers['goal']}"]
    if answers.get("age"):
        lines.append(f"Age: {answers['age']}")
    if answers.get("sex") in SEX:
        lines.append(f"Sex: {SEX[answers['sex']]}")
    lines.append(f"Strength training so far: {dict(EXPERIENCE_CHOICES).get(answers.get('experience'), 'New to strength training')}")
    lines.append(f"Strict pull-ups I can do: {'not checked' if known is None else known}")
    lines.append(f"Training days: {', '.join(DAY_NAMES[d] for d in answers['days'])}")
    lines.append(f"Time per workout, with warm-up: {answers['minutes']} minutes")
    lines.append(f"Equipment: {', '.join(have) or 'none, only the floor, a wall, a chair and a counter'}")
    if inp["overhead_restricted"]:
        lines.append("Safety: no hanging and no overhead pulling")
    if answers.get("notes"):
        lines.append(f"Also good to know: {answers['notes']}")
    return lines


def prompt(answers, inp, known):
    days, minutes = answers["days"], answers["minutes"]
    fits = max(1, (minutes * 60 - engine.WARMUP_S) // 155)
    return f"""Build me a training program for about one year. I will load it into Project12, a training app, as one JSON file.

ABOUT ME
{chr(10).join('- ' + line for line in about(answers, inp, known))}

HOW TO WORK
1. If something important is missing, ask me a few short questions first. Otherwise start right away.
2. Show me the plan in a few lines and let me change it.
3. When I agree, give me the whole program as one JSON file that I can download, or in one code block. No comments inside the JSON.
4. If the app finds a problem, I will paste its message here. Then send the whole corrected JSON again, not only the changed part.

THE PROGRAM
- Use 4 to 6 stages that add up to about {YEAR_WEEKS} weeks. Each stage is {MIN_STAGE_WEEKS} to {MAX_STAGE_WEEKS} weeks and has one typical week. Do not write out every week: the app repeats the week and fills my calendar.
- I train on {', '.join(days)}, with one workout on each of these days.
- The app adds light mobility or rest on the other days. Do not list those.
- Choose the difficulty and amount of work for me: my goal, my experience and my time. Unless I ask for something harder, start with sets that end with 2 or 3 reps still possible. Each stage should build on the one before.
- Weeks are an estimate. The app opens the next stage only when I have done most of its workouts, reached "move_on_when" comfortably twice, and have no pain. It asks me first.
- Never write weights. I pick them from what I own, and the app raises them from my results.
- This is general fitness, not treatment. If something I wrote needs a doctor or physiotherapist, tell me.

EXERCISES
Prefer these. Use their IDs exactly as written. Each line: ID | name | type | usual sets | usual reps or seconds | usual rest | progress allowed
{_library(inp)}
The usual numbers suit most beginners. You may go outside them when that fits me: 1 to {engine.OWN_MAX_SETS} sets, {engine.OWN_AMOUNT['reps'][0]} to {engine.OWN_AMOUNT['reps'][1]} reps, {engine.OWN_AMOUNT['seconds'][0]} to {engine.OWN_AMOUNT['seconds'][1]} seconds. That is only what the app can store, not advice.

If my goal needs an exercise that is not in the list, define it yourself in "exercises" (see FORMAT). Up to {MAX_OWN}, only real, well-known exercises with clear steps.

PROGRESS
Every exercise has one "progress" rule. Each step happens only after comfortable workouts.
{chr(10).join(f'- {k}: {v}' for k, v in RULES.items())}

TIME
Plan each workout for my {minutes} minutes, worked out like this: {TIME_RULE[6:]} Check every workout, with its starting numbers and with every exercise at its up_to. The app shows me each workout that takes longer. For {minutes} minutes that is usually about {fits} exercise{'s' if fits > 1 else ''} of 2 sets.

FORMAT
- "format": always "{FORMAT}".
- Put nothing about me in the file: no name, age, sex, health, injuries or other personal details, in any text. I may share the program with others.
- "name": a short name for the program, up to 60 characters.
- "summary": one or two sentences, up to 400 characters. Say what the program is, not who it is for.
- "minutes": {minutes}
- "stages": in order. Each has "name" (up to 60 characters), "purpose" (up to 300), "weeks", "workouts" and "move_on_when".
- "workouts": one per training day, with "day" ({', '.join(days)}), "title" (up to 60 characters) and "exercises", 1 to {MAX_EXERCISES}, in the order I do them.
- Each exercise: "id", "sets", "reps" (or "seconds" when it is measured in seconds), "progress" and "up_to", the most reps or seconds in this stage. Leave out "up_to" for hold. "rest_seconds" is optional, {REST[0]} to {REST[1]}.
- "move_on_when": one exercise of this stage with the "sets" and "reps" (or "seconds") that show I am ready. It must be reachable with that exercise's sets and up_to. Optional in the last stage.
- "exercises": only if you use exercises of your own, otherwise leave it out. A list next to "stages", one entry for each of them:
  - "id": starts with my-, like my-reverse-crunch. Use it in the workouts like the other IDs.
  - "name" (up to 60 characters), "type" ({', '.join(TYPES)}), "unit" ("reps" or "seconds"), "each_side" (true or false).
  - "equipment": a list with none or some of {', '.join(c for c in GEAR_CODES if c in inp['equipment']) or 'nothing (I have none)'}. Every one listed is needed. Anything else it needs goes in "other_equipment" as text, only if I told you that I have it.
  - "weights": [] or some of {', '.join(WEIGHTS)}, when it uses one of the weights I listed.
  - "overhead": true when I hang from something or my hands go above my head, otherwise false.{' My safety answers rule those out.' if inp['overhead_restricted'] else ''}
  - "steps": 2 to 10 short steps for a beginner. "stop_if": when to stop. "rest_seconds": the usual rest.
  - "video": optional, one full YouTube link. Only if you are sure that the video exists and shows this exercise. Otherwise leave it out.
- Add no other fields. Use whole numbers and plain text, no HTML.

EXAMPLE
This only shows the shape, with two short stages. Do not copy its content.
{compact(example(inp, days, minutes))}
"""


def fix_message(errors):
    """What the member pastes back to their AI."""
    return ("Project12 couldn't load the program. Please fix this and send the whole corrected JSON again, not only the changed part:\n"
            + "\n".join(f"- {e}" for e in errors))


def shorter_message(warnings):
    """The same, for a member who wants a program that loaded to fit their time. Empty when every workout does."""
    long = [w for w in warnings if " takes longer than your " in w]
    return long and ("Some workouts in this program are longer than I want:\n" + "\n".join(f"- {w}" for w in long).replace("your", "my")
                     + f"\nPlease shorten them, also with every exercise at its up_to and its last number of sets. {TIME_RULE}\n"
                       "Then send the whole corrected JSON again, not only the changed part.")


def schema():
    """JSON Schema (2020-12) of the format. `check` also applies the limits that depend on the member."""
    def obj(props, optional=()):
        return {"type": "object", "additionalProperties": False, "required": [k for k in props if k not in optional], "properties": props}

    def text(most, least=1):
        return {"type": "string", "minLength": least, "maxLength": most}
    flag, some = {"type": "boolean"}, lambda codes: {"type": "array", "items": {"enum": list(codes)}}
    own = obj({"id": {"type": "string", "pattern": f"^{OWN_ID.pattern}$"}, "name": text(60), "type": {"enum": list(TYPES)}, "unit": {"enum": ["reps", "seconds"]},
               "each_side": flag, "equipment": some(GEAR_CODES), "other_equipment": text(80, 0), "weights": some(WEIGHTS), "overhead": flag,
               "steps": {"type": "array", "minItems": 2, "maxItems": 10, "items": text(300)}, "stop_if": text(200, 0),
               "rest_seconds": {"type": "integer", "minimum": REST[0], "maximum": REST[1]}, "video": text(300, 0)},
              ("each_side", "other_equipment", "weights", "stop_if", "rest_seconds", "video"))
    count = {"type": "integer", "minimum": 1}
    amount = [{"required": ["reps"], "not": {"required": ["seconds"]}}, {"required": ["seconds"], "not": {"required": ["reps"]}}]
    exercise = obj({"id": {"anyOf": [{"type": "string", "pattern": f"^{OWN_ID.pattern}$"}, {"enum": [e["slug"] for e in catalog.EXERCISES if e["stage"] in S.active_stages() and (
        e["slug"] not in catalog.FULL_BODY or S.full_body_released())]}]}, "sets": count, "reps": count, "seconds": count,
        "progress": {"enum": list(RULES)}, "up_to": count, "rest_seconds": {"type": "integer", "minimum": REST[0], "maximum": REST[1]}},
        ("reps", "seconds", "up_to", "rest_seconds"))
    done = obj({"exercise": {"type": "string"}, "sets": count, "reps": count, "seconds": count}, ("reps", "seconds"))
    workout = obj({"day": {"enum": list(DAYS)}, "title": text(60),
                   "exercises": {"type": "array", "minItems": 1, "maxItems": MAX_EXERCISES, "items": {**exercise, "oneOf": amount}}})
    stage = obj({"name": text(60), "purpose": text(300), "weeks": {"type": "integer", "minimum": MIN_STAGE_WEEKS, "maximum": MAX_STAGE_WEEKS},
                 "workouts": {"type": "array", "minItems": 1, "maxItems": 7, "items": workout},
                 "move_on_when": {**done, "oneOf": amount}}, ("move_on_when",))
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", "title": FORMAT, **obj({
        "format": {"const": FORMAT}, "name": text(60), "summary": text(400, 0), "minutes": {"type": "integer", "minimum": MINUTES[0], "maximum": MAX_MINUTES},
        "stages": {"type": "array", "minItems": MIN_STAGES, "maxItems": MAX_STAGES, "items": stage},
        "exercises": {"type": "array", "maxItems": MAX_OWN, "items": own}}, ("summary", "exercises"))}
