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
    tile: str = ""  # the shorter name on its button on Today and Plan, with an icon from includes/_icon.html
    icon: str = ""
    reminds: bool = False  # can be counted in the daily email although it has no dated entries
    needs: str = ""  # another module it adds to: off while that one is off. That one comes first in MODULES


MODULES = [
    Module("nutrition", "Nutrition and meal planning", "Plan meals and repeats, keep recipes and make a shopping list. No calorie targets.", "Meal",
           home="nutrition:week", home_label="Meals, recipes and shopping list", tile="Meals & recipes", icon="utensils"),
    Module("supplements", "Supplement tracking", "Plan what you already take and mark it taken or skipped. It never suggests a dose.",
           "Supplement", done="Taken", missed="Not logged",
           home="supplements:home", home_label="Your supplements", tile="Supplements", icon="pill"),
    Module("measurements", "Body measurements and health screenings", "Record measurements and results you were given, and see how they change. No targets, scores or advice.",
           "Measurement", home="measurements:home", home_label="Your measurements", tile="Measurements", icon="ruler"),
    Module("photos", "Progress photographs", "Add dated front, side and back photos and compare two dates. Only you can see them, and an AI app if you allow it.",
           "Photo check-in", missed="No photos", home="photos:journal", home_label="Your progress photos", tile="Progress photos", icon="image"),
    Module("meal_photos", "Meal photos", "Take a photo of what you eat, in your own Google Drive. Needs Nutrition and meal planning. "
           "Only you can see them, and an AI app if you allow it.", needs="nutrition"),
    Module("strength", "Full-body strength training", "Adds legs, pressing and core to your pull-up plan, with weights if you have them. You choose and preview it first."),
    Module("alcohol", "Alcohol tracking", "Record drinks, or days without any, and look back. No limits, scores or advice. Only you see it, and AI if you allow it.", reminds=True,
           home="alcohol:day_today", home_label="Your alcohol journal", tile="Alcohol", icon="glass"),
]
BY_CODE = {m.code: m for m in MODULES}
CODES = [m.code for m in MODULES]
DAY_CODES = [m.code for m in MODULES if m.entry]
REMINDER_CODES = [m.code for m in MODULES if m.entry or m.reminds]
