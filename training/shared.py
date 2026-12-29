"""Programs members share publicly (#68, docs/OWN-PROGRAM.md). A listing is a copy of the program file at the moment of sharing, with a
name to show and a description. It never holds or shows an account, answers, workouts or notes. It is public as soon as its owner shares it.
`manage.py shared_programs` lists them and hides or shows one (Bohdan, 2026-12-29: no approval, no pages for it)."""
import hashlib
import json
import re
import secrets

from django.conf import settings
from django.db import transaction

from accounts.models import EQUIPMENT_LABELS, Profile

from . import library, programs
from .program_file import bad_text
from .models import SharedProgram

MAX_OPEN = 5  # programs a member can share at a time
# an email address, a web address with or without https, an @name
CONTACT = re.compile(r"[\w.+-]+@[\w-]+\.\w+|https?://|www\.|\b[\w-]+\.[a-z]{2,}/\w|(?<!\w)@\w{2,}|"
                     r"\b[\w-]+\.(?:com|net|org|io|app|dev|info|tv|gg|ly|co|edu|gov|eu|us|uk|ca|de|fr|es|nl|pl|ua|ru|br|in|au)\b", re.I)
PHONE = re.compile(r"(?<!\d)(?:\+?\d[ ().-]{0,2}){9,}\d")
# worth a second look before it goes public; only pointed out, because the words can be about the program
PERSONAL = re.compile(r"\b\d{2}[- ]?(?:years?[- ]?old|y/?o)\b|\b(?:injur\w*|surger\w*|diagnos\w*|pregnan\w*|blood pressure|heart (?:condition|disease)|"
                      r"diabet\w*|asthma|arthritis|herniat\w*|rotator cuff|medication|overweight|obes\w*|kids|wife|husband)\b", re.I)


class Refused(Exception):
    """Nothing was shared. The message can be shown."""


def released():
    return bool(settings.P12_SHARED_PROGRAMS) and programs.released()


def public():
    """What everyone can see: not hidden, and its owner's account is still in use."""
    return SharedProgram.objects.filter(hidden=False, owner__is_active=True) if released() else SharedProgram.objects.none()


def mine(user):
    return SharedProgram.objects.filter(owner=user)


def _phone(text):
    """Digits written like a phone number. Not a ladder or a pyramid of reps, such as 10-9-8-7-6-5-4-3-2-1 or 12 10 8 10 12."""
    for m in PHONE.finditer(text):
        groups = re.findall(r"\d+", m[0])
        if max(map(len, groups)) > 2 or (m[0][0] in "+0" and min(map(len, groups)) == 2):
            return m[0]
    return None


def _named(user, text):
    name = user.display_name.strip()
    return len(name) > 1 and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text, re.I)


def look_at(user, data):
    """What in the program's own text may be about the member: the AI that wrote it knew their answers."""
    found = [m[0] for t in _texts(data) for m in PERSONAL.finditer(t)]
    if any(_named(user, t) for t in _texts(data)):
        found.insert(0, user.display_name.strip())
    return list(dict.fromkeys(found))[:8]


def _texts(data):
    yield from (data["name"], data.get("summary", ""))
    for s in data["stages"]:
        yield from (s["name"], s["purpose"], *(w["title"] for w in s["workouts"]))
    for e in data.get("exercises") or []:
        yield from (e["name"], e["other_equipment"], e["stop_if"], *e["steps"])


def problems(user, alias, description, data):
    """Why this can't be shared as it is. Contact details and the account's email address are refused
    everywhere, its name in the description. A name in the program's own text is pointed out by `look_at`: it can be a common word."""
    out, texts = [], [alias, description, *_texts(data)]
    if not 1 <= len(alias) <= 40:
        out.append("Choose a name to show, up to 40 characters.")
    if not 1 <= len(description) <= 300:
        out.append("Write a short description, up to 300 characters.")
    found = next((m[0] for t in texts if (m := CONTACT.search(t))), None) or next((p for t in texts if (p := _phone(t))), None)
    if found:
        out.append(f"\"{found[:40]}\" looks like contact details or a link. Take it out before sharing.")
    if any(user.email.lower() in t.lower() for t in texts):
        out.append("Your email address is in it. Take it out before sharing.")
    if _named(user, description) and not _named(user, alias):
        out.append("Your account name is in the description. Take it out, or use it as the name to show if you want people to see it.")
    if any(bad_text(t) or ("<" in t and ">" in t) for t in (alias, description)):
        out.append("Use plain text only.")
    return out


def digest(program):
    """What the member saw before sharing: the button sends it back."""
    return hashlib.sha256(json.dumps(program.data, sort_keys=True).encode()).hexdigest()


def _same(user, program):
    """The listing this program already has: made from it, or with the same name or stages, so loading the file again changes nothing."""
    return next((x for x in SharedProgram.objects.select_for_update().filter(owner=user).order_by("-hidden", "pk")
                 if x.source_id == program.pk or x.data["name"].casefold() == program.data["name"].casefold() or x.data["stages"] == program.data["stages"]), None)


@transaction.atomic
def share(user, alias, description, seen):
    """Make a copy of the program the member follows public, now. Sharing it again puts the newer copy in the same place."""
    Profile.objects.select_for_update().get(user=user)  # one at a time per member
    program = programs.current(user)
    if not released() or program is None:
        raise Refused("There is no program to share right now.")
    if digest(program) != seen:
        raise Refused("Your program changed since this preview. Look at it again before you share it.")
    alias, description = " ".join(alias.split()), " ".join(description.split())
    errors = problems(user, alias, description, program.data)
    if errors:
        raise Refused(" ".join(errors))
    x = _same(user, program)
    if x and x.hidden:
        raise Refused("This program was hidden by Project12, so it can't be shared again.")
    if x is None:
        if SharedProgram.objects.filter(owner=user).count() >= MAX_OPEN:
            raise Refused(f"You can share {MAX_OPEN} programs at a time. Take one down first.")
        x = SharedProgram(owner=user, key=secrets.token_urlsafe(9))
    x.source, x.alias, x.description, x.data = program, alias, description, program.data
    x.save()
    return x


def withdraw(user, key):
    """Take it down now. Copies people already started or downloaded stay with them. A hidden one is kept, so that it stays hidden."""
    return mine(user).filter(key=key, hidden=False).delete()[0]


def use(user, listing):
    """Put an independent copy in the member's own draft, checked with their own equipment and safety answers. Returns the errors."""
    return programs.save_file(user, json.dumps(listing.data))


def facts(data):
    """What anyone can work out from the file."""
    words = []
    with library.using(data.get("exercises")):
        for x in dict.fromkeys(x["id"] for s in data["stages"] for w in s["workouts"] for x in w["exercises"]):
            e = library.EXERCISES.get(x) or {}
            if e.get("own"):
                continue
            if e.get("equipment_any") and e.get("equipment_label"):
                words.append(e["equipment_label"])
    for d in data.get("exercises") or []:
        words += [{"bench": "Sturdy bench"}.get(c) or EQUIPMENT_LABELS[c] for c in d["equipment"]]
        words += [{"pair": "Two dumbbells", "dumbbell": "Dumbbell", "kettlebell": "Kettlebell"}[k] for k in d["weights"]]
        words += [d["other_equipment"]] if d["other_equipment"] else []
    days = sorted({len(s["workouts"]) for s in data["stages"]})
    return {"weeks": sum(s["weeks"] for s in data["stages"]), "stages": len(data["stages"]), "minutes": data["minutes"],
            "days": str(days[0]) if len(days) == 1 else f"{days[0]} to {days[-1]}", "equipment": list(dict.fromkeys(words)),
            "own": len(data.get("exercises") or [])}
