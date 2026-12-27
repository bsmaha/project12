"""The optional modules (#25). Code here is the contract the module issues build on: see docs/WELLNESS.md."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Module:
    code: str
    label: str
    note: str
    entry: str = ""  # what one dated entry is called; empty = this module puts nothing in the day


MODULES = [
    Module("nutrition", "Nutrition and meal planning", "Plan meals on a day and mark them eaten or skipped.", "Meal"),
    Module("supplements", "Supplement tracking", "Plan what you already take and mark it taken or skipped. It never suggests a dose.",
           "Supplement"),
    Module("measurements", "Body measurements and health screenings", "Plan when to measure or book a check. Recording values comes later.",
           "Measurement"),
    Module("photos", "Progress photographs", "Plan a photo check-in. Adding photos comes later.", "Photo check-in"),
    Module("strength", "Full-body strength training", "Adds legs, pressing and core to your pull-up plan, with weights if you have them. You choose and preview it first."),
]
BY_CODE = {m.code: m for m in MODULES}
CODES = [m.code for m in MODULES]
DAY_CODES = [m.code for m in MODULES if m.entry]
