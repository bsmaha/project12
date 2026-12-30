"""What the public home page says Project12 does (#49), in five groups.

Each feature says whether it is part of the app from the start or something a member turns on. A feature whose server
switch is off shows as "Coming soon", so the page never offers what this installation doesn't. The exception is bringing your
own program (#66): it changes what the whole page says, so while it is off the page doesn't mention it at all. The community (#87) isn't
announced before it opens either."""
from django.conf import settings

from health import downloads
from training import stages

INCLUDED, OPTIONAL, SOON = "Included", "Optional", "Coming soon"
TAG_STYLE = {INCLUDED: "ok", OPTIONAL: "rest", SOON: "current"}


def _released():
    ai = settings.PROJECT12_COACH_ENABLED
    apps = ai and settings.P12_MCP_ENABLED
    return {"full_body": stages.full_body_released(), "photos": settings.P12_PHOTOS, "phone": downloads.current() is not None,
            "ai": ai, "apps": apps, "food_ai": apps and settings.P12_PHOTOS, "own": settings.P12_OWN_PROGRAM,
            "shared": settings.P12_OWN_PROGRAM and settings.P12_SHARED_PROGRAMS, "community": settings.P12_COMMUNITY}


OWN_PROGRAM = ("own", "shared")  # not on the page at all while P12_OWN_PROGRAM is off


# (code, title, icon in includes/_icon.html, intro, [(name, what it does, INCLUDED or OPTIONAL, server switch or "")])
GROUPS = [
    ("training", "Training", "dumbbell", "Pull-ups, full-body strength, indoor workouts and progress tracking.", [
        ("Pull-up program", "Five stages from easy rows to your own number, fitted to your level, equipment and time.", INCLUDED, ""),
        ("Your own program", "Have your own AI write a year of training around your goal. You check the whole year before it "
         "starts.", OPTIONAL, "own"),
        ("Shared programs", "Give your program a name and share it if you like, or start from one that another member shared.", OPTIONAL, "shared"),
        ("Guided workouts", "Written steps, exercise videos, rest and hold timers, and one tap to log a set.", INCLUDED, ""),
        ("Indoor alternatives", "Bad weather or away from your bar? Switch that one session to what you have indoors, or to bodyweight only. "
         "It may be shorter, and some have no pulling.", INCLUDED, ""),
        ("A plan that moves with you", "Shorten, swap, postpone or skip a session. Rest days stay, and missed days never pile up.", INCLUDED, ""),
        ("Progress and Your year", "Pull-up tests, best sets and history, and an estimate of how the next twelve months could go.", INCLUDED, ""),
        ("Full-body strength", "Adds legs, pressing and core to your pull-up plan, with weights if you have them.", OPTIONAL, "full_body"),
        ("Community", "Ask questions, share what worked and cheer others on, under a name you choose. Nothing from your records is ever posted for you.",
         OPTIONAL, "community"),
        ("Email reminders", "A reminder on training days and a weekly summary.", OPTIONAL, ""),
    ]),
    ("nutrition", "Nutrition", "utensils", "Plan and record what you eat. No calorie targets.", [
        ("Meal planning", "Plan the week, repeat the meals you like, and mark what you ate. It shares one calendar with your workouts.", OPTIONAL, ""),
        ("Recipes", "Keep your own recipes and use them in any meal.", OPTIONAL, ""),
        ("Shopping lists", "Made from the week's recipes, scaled to the servings you need.", OPTIONAL, ""),
        ("Meal photos", "Take a photo of your plate. It is saved in your own Google Drive, not on our server.", OPTIONAL, "photos"),
        ("AI-assisted food logging", "Let ChatGPT or Claude look at a meal photo and draft what was on the plate, with estimated portions and "
         "nutrition. You correct it, and nothing is saved until you approve.", OPTIONAL, "food_ai"),
    ]),
    ("supplements", "Supplements", "pill", "For what you already take. It never suggests a supplement or a dose.", [
        ("Schedules", "Set the days and times, next to your meals and workouts.", OPTIONAL, ""),
        ("Tracking", "Mark each one taken or skipped, and look back at your history.", OPTIONAL, ""),
        ("Refills", "See an estimate of what is left, and add refills to your shopping list.", OPTIONAL, ""),
    ]),
    ("health", "Health and progress", "heart", "See how things change over time. No scores and no diagnosis.", [
        ("Body measurements", "Weight, waist, arms and more, or something you name yourself, with charts and reminders.", OPTIONAL, ""),
        ("Health screenings", "Keep the blood pressure, cholesterol and glucose results you were given, and see them over time.", OPTIONAL, ""),
        ("Progress photos", "Front, side and back photos, with two dates side by side. They stay in your own Google Drive.", OPTIONAL, "photos"),
        ("Health Connect", "On Android, see sleep, heart rate, steps and weight beside your training, and send your workouts to your "
         "other health apps.", OPTIONAL, "phone"),
    ]),
    ("ai", "AI coaching", "chat", "Project12 is complete without AI. If you want a coach, you choose which one and what it sees.", [
        ("ChatGPT and Claude", "Connect the AI app you already use and talk about your training there. Your plan with that app must allow "
         "custom connectors.", OPTIONAL, "apps"),
        ("Coach in the app", "Weekly reviews and answers to your questions, with your own OpenAI API key. OpenAI bills you for what you use.",
         OPTIONAL, "ai"),
        ("Personalized suggestions", "Based on the results you logged. AI can only draft a change, and nothing happens until you approve it.",
         OPTIONAL, "ai"),
        ("Privacy controls", "Meals, supplements, measurements, screenings and each kind of photo have their own switch, off to start with. "
         "What an AI has already received can't be taken back.", OPTIONAL, "ai"),
        ("Your data", "Export it, import it, or delete your account and your data here, whenever you like.", INCLUDED, ""),
    ]),
]


def groups():
    released = _released()

    def item(name, text, kind, switch):
        tag = kind if not switch or released[switch] else SOON
        return {"name": name, "text": text, "tag": tag, "style": TAG_STYLE[tag]}
    return [{"code": code, "title": title, "icon": icon, "intro": intro,
             "items": [item(*i) for i in items if (released["own"] or i[3] not in OWN_PROGRAM) and (released["community"] or i[3] != "community")]} for code, title, icon, intro, items in GROUPS]
