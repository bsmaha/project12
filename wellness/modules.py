"""The optional modules (#25). Code here is the contract the module issues build on: see docs/WELLNESS.md."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Module:
    code: str
    label: str
    note: str
    entry: str = ""  # what one dated entry is called; empty = this module puts nothing in the day
    done: str = "Done"  # the button and status for one that happened
    missed: str = "Missed"  # shown for a past day with nothing recorded
    home: str = ""  # URL name of the module's own page, if it has one
    home_label: str = ""


MODULES = [
    Module("nutrition", "Nutrition and meal planning", "Plan meals on a day and mark them eaten or skipped.", "Meal"),
    Module("supplements", "Supplement tracking", "Plan what you already take and mark it taken or skipped. It never suggests a dose.",
           "Supplement", done="Taken", missed="Not logged",
           home="supplements:home", home_label="Your supplements"),
    Module("measurements", "Body measurements and health screenings", "Plan when to measure or book a check. Recording values comes later.",
           "Measurement"),
    Module("photos", "Progress photographs", "Add dated front, side and back photos and compare two dates. Only you can see them.",
           "Photo check-in", missed="No photos", home="photos:journal", home_label="Your progress photos"),
    Module("strength", "Full-body strength training", "Coming later. Turning it on saves your choice and changes nothing in your pull-up plan."),
]
BY_CODE = {m.code: m for m in MODULES}
CODES = [m.code for m in MODULES]
DAY_CODES = [m.code for m in MODULES if m.entry]
