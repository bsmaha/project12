"""Programs members share publicly (#68, docs/OWN-PROGRAM.md). A listing is a copy of the program file at the moment of sharing, with a
name to show and a description. It never holds or links to an account, answers, workouts or notes, and nothing is public before an
admin approves that exact copy."""
import re
import secrets

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from accounts.models import EQUIPMENT_LABELS, Profile

from . import library, programs
from .models import SharedProgram, SharedReport

MAX_OPEN = 5  # listings a member can have waiting or public
CONTACT = re.compile(r"[\w.+-]+@[\w-]+\.\w+|https?://|www\.|(?<!\d)(?:\+?\d[ ().-]?){9,}\d", re.I)


class Refused(Exception):
    """Nothing was shared. The message can be shown."""


def released():
    return bool(settings.P12_SHARED_PROGRAMS) and programs.released()


def public():
    """What everyone can see: approved, and its owner's account is still in use."""
    return SharedProgram.objects.filter(status="approved", owner__is_active=True) if released() else SharedProgram.objects.none()


def mine(user):
    return SharedProgram.objects.filter(owner=user)


def _texts(data):
    yield from (data["name"], data.get("summary", ""))
    for s in data["stages"]:
        yield from (s["name"], s["purpose"], *(w["title"] for w in s["workouts"]))
    for e in data.get("exercises") or []:
        yield from (e["name"], e["other_equipment"], e["stop_if"], *e["steps"])


def problems(user, alias, description, data):
    """Why this can't be shared as it is. Contact details and the account's own names never go public by accident."""
    out, texts = [], [alias, description, *_texts(data)]
    if not 1 <= len(alias) <= 40:
        out.append("Choose a name to show, up to 40 characters.")
    if not 1 <= len(description) <= 300:
        out.append("Write a short description, up to 300 characters.")
    found = next((m[0] for t in texts if (m := CONTACT.search(t))), None)
    if found:
        out.append(f"\"{found[:40]}\" looks like contact details or a link. Take it out before sharing.")
    if any(user.email.lower() in t.lower() for t in texts):
        out.append("Your email address is in it. Take it out before sharing.")
    if any("<" in t and ">" in t for t in (alias, description)):
        out.append("Use plain text only.")
    return out


@transaction.atomic
def share(user, alias, description, seen):
    """Send a copy of the program the member follows for review. `seen`: the digest of the copy they looked at."""
    Profile.objects.select_for_update().get(user=user)  # one at a time per member
    program = programs.current(user)
    if not released() or program is None:
        raise Refused("There is no program to share right now.")
    if programs.digest(program) != seen:
        raise Refused("Your program changed since this preview. Look at it again before you share it.")
    alias, description = (" ".join(x.replace("\x00", "").split()) for x in (alias, description))
    errors = problems(user, alias, description, program.data)
    if errors:
        raise Refused(" ".join(errors))
    same = mine(user).filter(status__in=["pending", "approved"])
    twin = same.filter(alias=alias, description=description, data=program.data).first()
    if twin:
        return twin  # pressed twice
    same.filter(status="pending", data__name=program.data["name"]).update(status="withdrawn")  # the newer copy waits instead
    if same.filter(status__in=["pending", "approved"]).count() >= MAX_OPEN:
        raise Refused(f"You can share {MAX_OPEN} programs at a time. Take one down first.")
    return SharedProgram.objects.create(owner=user, key=secrets.token_urlsafe(9), alias=alias, description=description, data=program.data)


def withdraw(user, key):
    """Take it down now. Copies people already started or downloaded stay with them."""
    return mine(user).filter(key=key, status__in=["pending", "approved"]).update(status="withdrawn")


@transaction.atomic
def decide(listing, status, admin):
    """An admin's decision. Approving a newer copy of the same program replaces the older one."""
    listing = SharedProgram.objects.select_for_update().get(pk=listing.pk)
    if listing.status == "withdrawn":
        return False  # its owner took it down: only they can share it again
    listing.status, listing.decided_at, listing.decided_by = status, timezone.now(), admin
    listing.save(update_fields=["status", "decided_at", "decided_by"])
    if status == "approved":
        SharedProgram.objects.filter(owner=listing.owner, status="approved", data__name=listing.data["name"]).exclude(pk=listing.pk).update(status="withdrawn")
    return True


def report(user, listing, reason):
    reason = reason if reason in dict(SharedReport.REASONS) else "other"
    SharedReport.objects.get_or_create(user=user, listing=listing, defaults={"reason": reason})


def use(user, listing):
    """Put an independent copy in the member's own draft, checked with their own equipment and safety answers. Returns the errors."""
    import json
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
