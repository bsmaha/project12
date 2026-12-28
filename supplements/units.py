"""Words for quantities, strengths and timing. Values are shown as entered: nothing is converted between units."""

# code, choice on the form, one, several
_FORMS = [
    ("capsule", "Capsule", "capsule", "capsules"), ("tablet", "Tablet", "tablet", "tablets"), ("softgel", "Softgel", "softgel", "softgels"),
    ("gummy", "Gummy", "gummy", "gummies"), ("sachet", "Sachet", "sachet", "sachets"), ("scoop", "Powder, by the scoop", "scoop", "scoops"),
    ("g", "Powder, by the gram", "g", "g"), ("ml", "Liquid, by the ml", "ml", "ml"), ("drop", "Drops", "drop", "drops"),
    ("spray", "Spray", "spray", "sprays"), ("serving", "Something else, by the serving", "serving", "servings"),
]
FORMS = [(c, choice) for c, choice, _one, _many in _FORMS]
_WORDS = {c: (one, many) for c, _choice, one, many in _FORMS}
STRENGTHS = [(u, u) for u in ("mg", "mcg", "g", "IU", "ml", "mmol", "mEq", "billion CFU", "%")]

# code, label, short form for the narrow time column. They have no clock time, so none is ever shown for them.
_LABELS = [("breakfast", "With breakfast", "Meal"), ("lunch", "With lunch", "Meal"), ("dinner", "With dinner", "Meal"),
           ("before_workout", "Before workout", "Workout"), ("after_workout", "After workout", "Workout"), ("bedtime", "Before bed", "Bedtime"),
           ("any", "Any time that day", "Any time")]
LABELS = [(c, label) for c, label, _short in _LABELS]
_LABEL, _SHORT = dict(LABELS), {c: short for c, _label, short in _LABELS}


def number(value):
    return "" if value is None else f"{value.normalize():f}"


def unit(form, value):
    one, many = _WORDS[form]
    return one if value == 1 else many


def amount(value, form):
    return f"{number(value)} {unit(form, value)}"


def strength(value, strength_unit, form):
    if value is None:
        return ""
    space = "" if strength_unit == "%" else " "
    return f"{number(value)}{space}{strength_unit} per {_WORDS[form][0]}"


def label(slot):
    """The timing label of a slot, or "" for a clock time and for any time that day."""
    return "" if slot == "any" else _LABEL.get(slot, "")


def short(slot):
    return _SHORT.get(slot, slot)


def slot_text(slot):
    return _LABEL.get(slot, slot)
