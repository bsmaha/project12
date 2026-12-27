"""The optional modules (#25). Code here is the contract the module issues build on: see docs/WELLNESS.md."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Module:
    code: str
    label: str
    note: str
    entry: str = ""  # what one dated entry is called; empty = this module puts nothing in the day
    home: str = ""  # URL name of the module's own page, linked from the day; empty = it has none
    home_label: str = ""


MODULES = [
    Module("nutrition", "Nutrition and meal planning", "Plan meals and repeats, keep recipes and make a shopping list. No calorie targets.", "Meal",
           "nutrition:week", "Meals, recipes and shopping list"),
    Module("supplements", "Supplement tracking", "Plan what you already take and mark it taken or skipped. It never suggests a dose.",
           "Supplement"),
    Module("measurements", "Body measurements and health screenings", "Plan when to measure or book a check. Recording values comes later.",
           "Measurement"),
    Module("photos", "Progress photographs", "Plan a photo check-in. Adding photos comes later.", "Photo check-in"),
    Module("strength", "Full-body strength training", "Coming later. Turning it on saves your choice and changes nothing in your pull-up plan."),
]
BY_CODE = {m.code: m for m in MODULES}
CODES = [m.code for m in MODULES]
DAY_CODES = [m.code for m in MODULES if m.entry]
