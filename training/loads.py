"""Dumbbell and kettlebell weights for optional full-body training (#29). Pure functions, no database.

The app never works out a weight from age, sex or body size. A weight is one of those the member listed, written as
one label ("8 kg dumbbell", "2 × 8 kg dumbbells", "12 kg kettlebell") that is stored as is in the plan and in every
logged set, so what was planned and what was lifted always compare exactly.
"""
import re

UNITS = ("kg", "lb")
MAX_WEIGHTS = 20
LIMIT = {"kg": 100, "lb": 220}
KINDS = ("pairs", "singles", "kettlebells")
LABEL = re.compile(r"(?:2 × )?(\d+(?:\.\d+)?) (kg|lb) (?:dumbbells?|kettlebell)")
# The next weight up may be this much heavier at most; a bigger gap between the weights someone owns is not a step.
STEP_RATIO, STEP_MIN = 1.5, {"kg": 2.5, "lb": 5}


def parse(text, unit):
    """Weights typed as "5 7.5 10" → [5, 7.5, 10]. Raises ValueError with a message that can be shown."""
    text = re.sub(r",(?=\s|$)", " ", text or "")
    out = set()
    for part in text.split():
        if not re.fullmatch(r"\d{1,3}(\.\d{1,2})?", part):
            raise ValueError("Write weights as numbers with a space between them and a dot for halves, like 5 7.5 10.")
        w = float(part)
        if not 0.5 <= w <= LIMIT[unit]:
            raise ValueError(f"Weights go from 0.5 to {LIMIT[unit]} {unit}.")
        out.add(int(w) if w == int(w) else w)
    if len(out) > MAX_WEIGHTS:
        raise ValueError(f"List at most {MAX_WEIGHTS} weights.")
    return sorted(out)


def show(weights):
    return " ".join(f"{w:g}" for w in weights or [])


def count(gear):
    """How many things are listed: each weight, plus the bench."""
    return sum(len((gear or {}).get(k) or []) for k in KINDS) + bool((gear or {}).get("bench"))


def codes(gear):
    """Equipment codes the list stands for, in the catalog's `equipment_any` vocabulary."""
    gear = gear or {}
    out = set()
    if gear.get("pairs"):
        out |= {"dumbbells", "dumbbell_pair"}
    if gear.get("singles"):
        out.add("dumbbells")
    if gear.get("kettlebells"):
        out.add("kettlebell")
    if gear.get("bench"):
        out.add("bench")
    return out


def needs(kinds):
    """The equipment codes of which one is enough for an exercise that takes these kinds of weight."""
    return sorted({{"pair": "dumbbell_pair", "dumbbell": "dumbbells", "kettlebell": "kettlebell"}[k] for k in kinds})


def options(slug, gear):
    """The listed weights this exercise can use, lightest first. Empty for an exercise that takes no weight."""
    from .library import takes
    kinds, gear = takes(slug), gear or {}
    unit = gear.get("unit") or "kg"
    found = []
    if "pair" in kinds:
        found += [(w, f"2 × {w:g} {unit} dumbbells") for w in gear.get("pairs") or []]
    if "dumbbell" in kinds:
        found += [(w, f"{w:g} {unit} dumbbell") for w in {*(gear.get("pairs") or []), *(gear.get("singles") or [])}]
    if "kettlebell" in kinds:
        found += [(w, f"{w:g} {unit} kettlebell") for w in gear.get("kettlebells") or []]
    return [label for _, label in sorted(found)]


def carry(slug, label, gear):
    """The same weight on another exercise if that one can use it, else none."""
    return label if label and label in options(slug, gear) else ""


def weight(label):
    """(number, unit) of one dumbbell or kettlebell."""
    m = LABEL.fullmatch(label or "")
    if m is None:
        raise ValueError(label)
    return float(m[1]), m[2]


def is_heavier(a, b):
    kg = {"kg": 1, "lb": 0.45359237}
    (wa, ua), (wb, ub) = weight(a), weight(b)
    return wa * kg[ua] > wb * kg[ub] + 1e-6


def heavier(slug, label, gear):
    """The next listed weight up, or None when there is none or the gap is too big to be one step."""
    up = [o for o in options(slug, gear) if is_heavier(o, label)]
    if not up:
        return None
    (new, unit), (old, old_unit) = weight(up[0]), weight(label)
    if unit != old_unit or new > max(old * STEP_RATIO, old + STEP_MIN[unit]):
        return None
    return up[0]


def lighter(slug, label, gear):
    down = [o for o in options(slug, gear) if is_heavier(label, o)]
    return down[-1] if down else None
