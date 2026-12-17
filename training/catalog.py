"""Exercise catalog, from docs/TRAINING.md. Stage templates and progression rules live in `training/stages.py`.

General fitness, not treatment. `review_status`: "starter" = the owner's starter program; "draft" = later-stage
content implemented and tested but awaiting qualified review (TRAINING-ENGINE.md); "reviewed" once signed off.
`load_catalog()` is idempotent: it updates exercises by slug and never deletes one; it removes alternative links
the catalog no longer lists.
"""

EXERCISES = [
    dict(slug="low-bar-row", name="Low-bar row", pattern="Pull", stage=1, equipment_any=["low_bar"],
         equipment_label="Low bar or sturdy railing", default_rest_seconds=75,
         cue="Body straight, pull your chest to the bar, lower slowly.",
         summary="An upright row on a low bar. The first pulling strength you build toward a pull-up.",
         steps=["Grip a hip-height bar, hands shoulder-width.", "Walk your feet forward until your body leans back, arms straight.",
                "Keep a straight line from head to heels.", "Pull your chest toward the bar, squeezing shoulder blades together.",
                "Lower slowly until your arms are straight."],
         cues=["Stand more upright to make it easier.", "Shoulders down, away from the ears.", "Leave 2–3 reps in reserve."],
         mistakes=["Hips sagging.", "Shrugging toward the ears.", "Dropping fast on the way down."],
         stop_if="Sharp pain in the shoulder, elbow or back."),
    dict(slug="ring-row", name="Ring row", pattern="Pull", stage=1, equipment_any=["rings"],
         equipment_label="Rings or suspension straps", default_rest_seconds=75,
         cue="Walk your feet back to make it easier; keep the body straight.",
         summary="The same row on rings or straps, which let your wrists turn naturally.",
         steps=["Hold the rings at chest height, arms straight, standing tall.", "Lean back with a straight body.",
                "Pull until your hands reach your ribs.", "Lower slowly."],
         cues=["Start standing quite upright.", "Thumbs turn out slightly as you pull."],
         mistakes=["Rings swinging out wide.", "Bending at the hips."], stop_if="Pain in the shoulder or elbow."),
    dict(slug="incline-push-up", name="Incline push-up", pattern="Push", stage=1, equipment_any=[],
         equipment_label="Countertop, bench or bar", default_rest_seconds=75,
         cue="Hands on a stable edge, body straight, chest to the edge.",
         summary="A push-up with your hands raised on something stable. Higher is easier.",
         steps=["Put your hands on a stable countertop or bar, a little wider than your shoulders.",
                "Step back until your body is in a straight line.", "Lower your chest to the edge with elbows angled back.",
                "Push back up."],
         cues=["Squeeze your glutes to keep a straight line.", "Use a higher surface if the last rep slows down."],
         mistakes=["Elbows flared straight out.", "Head dropping forward."], stop_if="Shoulder or wrist pain."),
    dict(slug="wall-push-up", name="Wall push-up", pattern="Push", stage=1, equipment_any=[],
         equipment_label="A wall", default_rest_seconds=60, cue="Hands on the wall at shoulder height, body straight.",
         summary="The gentlest push-up: hands on a wall.",
         steps=["Stand an arm's length from a wall.", "Put your hands on it at shoulder height.", "Bend your elbows to bring your chest toward the wall.", "Push back."],
         cues=["Step further back to make it harder."], mistakes=["Hips leading the movement."], stop_if="Shoulder pain."),
    dict(slug="squat", name="Bodyweight squat", pattern="Legs", stage=1, equipment_any=[], equipment_label="None",
         default_rest_seconds=60, cue="Sit back and down, knees follow toes, stand tall.",
         summary="A comfortable-depth squat. Hold something stable for balance if you like.",
         steps=["Feet shoulder-width, toes slightly out.", "Sit back and down to a comfortable depth.", "Stand up tall, pushing through the whole foot."],
         cues=["Only go as deep as is comfortable.", "Hold a counter for balance if needed."],
         mistakes=["Knees caving in.", "Heels lifting."], stop_if="Knee or hip pain."),
    dict(slug="sit-to-stand", name="Sit to stand", pattern="Legs", stage=1, equipment_any=[], equipment_label="A sturdy chair",
         default_rest_seconds=60, cue="Stand up from a chair without using your hands, sit back with control.",
         summary="A squat to a chair: the easier version.",
         steps=["Sit near the front of a sturdy chair.", "Lean forward slightly and stand up.", "Sit back down slowly."],
         cues=["Use your hands on your knees if needed."], mistakes=["Dropping into the chair."], stop_if="Knee or hip pain."),
    dict(slug="band-external-rotation", name="Band external rotation", pattern="Shoulder care", stage=1, equipment_any=["band"],
         equipment_label="Light resistance band", default_rest_seconds=45,
         cue="Elbow tucked at your side, rotate the forearm out slowly.",
         summary="Light work for the small muscles that keep your shoulders healthy for pulling.",
         steps=["Anchor a light band at elbow height.", "Stand side-on, elbow bent 90° and tucked against your side.",
                "Rotate your forearm away from your body.", "Return slowly. Do both sides."],
         cues=["Use a really light band.", "A small towel between elbow and ribs helps."],
         mistakes=["Elbow drifting away from the body.", "Using a heavy band."], stop_if="Any pinching or pain in the shoulder.", per_side=True),
    dict(slug="side-lying-external-rotation", name="Side-lying external rotation", pattern="Shoulder care", stage=1,
         equipment_any=["dumbbell"], equipment_label="Light dumbbell", default_rest_seconds=45,
         cue="Lying on your side, elbow on your ribs, lift the weight a short way.",
         summary="The same shoulder-care movement with a light dumbbell, only in this lying position.",
         steps=["Lie on your side with a light dumbbell in the top hand.", "Elbow bent 90° and resting on your ribs.",
                "Rotate the forearm up, keeping the elbow in place.", "Lower slowly. Do both sides."],
         cues=["Very light: 0.5–2 kg."], mistakes=["Lifting the elbow off the ribs."], stop_if="Pain in the shoulder.", per_side=True),
    dict(slug="plank", name="Plank", pattern="Core", stage=1, equipment_any=[], equipment_label="Floor", unit="seconds",
         default_rest_seconds=45, cue="Forearms down, straight line from head to heels, breathe.",
         summary="A forearm plank, or on your knees for an easier version.",
         steps=["Forearms on the floor, elbows under shoulders.", "Lift your hips to a straight line.", "Hold and breathe normally."],
         cues=["Drop to your knees to make it easier."], mistakes=["Hips sagging or piking.", "Holding your breath."], stop_if="Low back pain."),
    dict(slug="dead-bug", name="Dead bug", pattern="Core", stage=1, equipment_any=[], equipment_label="Floor",
         default_rest_seconds=45, per_side=True, cue="Low back down, reach one arm and the opposite leg away slowly.",
         summary="Core control lying on your back.",
         steps=["Lie on your back, arms up, knees bent over hips.", "Press your low back gently into the floor.",
                "Slowly reach one arm back and the opposite leg out.", "Return and switch sides."],
         cues=["Start by moving only the legs.", "Slow is the point."], mistakes=["Back arching off the floor."], stop_if="Low back pain."),
    dict(slug="wall-slide", name="Wall slide", pattern="Mobility", stage=1, equipment_any=[], equipment_label="A wall",
         default_rest_seconds=30, cue="Back and arms against the wall, slide up only as far as is comfortable.",
         summary="Gentle shoulder mobility for overhead reach.",
         steps=["Stand with your back against a wall.", "Arms in a W shape against the wall.", "Slide them up to a comfortable height.", "Slide back down."],
         cues=["Comfortable range only."], mistakes=["Forcing the range."], stop_if="Pinching in the shoulder."),
    dict(slug="thoracic-rotation", name="Thoracic rotation", pattern="Mobility", stage=1, equipment_any=[], equipment_label="Floor",
         default_rest_seconds=30, per_side=True, cue="Rotate through your upper back, follow your hand with your eyes.",
         summary="Upper-back rotation for posture and shoulder movement.",
         steps=["On hands and knees, one hand behind your head.", "Rotate the elbow down toward the other arm.",
                "Rotate up toward the ceiling.", "Switch sides."],
         cues=["Keep your hips still."], mistakes=["Rotating from the low back."], stop_if="Back pain."),
    dict(slug="scapular-pull", name="Supported scapular pull", pattern="Pull", stage=1, equipment_any=["high_bar"],
         equipment_label="High bar with feet supported", overhead=True, default_rest_seconds=75,
         cue="Arms straight, feet supported, pull your shoulder blades down.",
         summary="From week 3–4, and only if overhead movement is comfortable: a small shoulder-blade pull with feet on the ground.",
         steps=["Hold the bar with your feet still supported on the ground or a step.", "Keep your arms straight.",
                "Pull your shoulder blades down and back, lifting a little.", "Return slowly."],
         cues=["Small movement.", "Feet take as much weight as you need."], mistakes=["Bending the elbows.", "Jumping into a hang."],
         stop_if="Any shoulder pain or discomfort overhead."),
    dict(slug="assisted-pull-up", name="Foot-assisted pull-up", pattern="Pull", stage=2, equipment_any=["high_bar"],
         equipment_label="Secure bar with stable foot support", overhead=True, default_rest_seconds=90,
         cue="Feet on a stable step, use your legs only as much as you need.",
         summary="Stage 2, after review: a pull-up with your feet helping.", published=True, review_status="draft",
         steps=["Place a stable step under a secure bar.", "Grip the bar, feet on the step.", "Pull up using legs as little as you can.", "Lower slowly."],
         cues=["2–3 reps in reserve."], mistakes=["Kipping or jumping."], stop_if="Shoulder or elbow pain."),
    dict(slug="negative-pull-up", name="Slow lowering pull-up", pattern="Pull", stage=3, equipment_any=["high_bar"],
         equipment_label="Secure bar and a stable step", overhead=True, default_rest_seconds=90, review_status="draft",
         cue="Step up to the top position, then lower yourself slowly over 3–5 seconds.",
         summary="Stage 3, draft pending review: the lowering half of a pull-up, starting from a step at the top.",
         steps=["Stand on a stable step under a secure bar.", "Step up so your chin is above the bar, hands gripping it.",
                "Take your feet off and lower yourself slowly, 3–5 seconds, until your arms are straight.",
                "Put your feet back on the step. Never drop into a hang."],
         cues=["Control the whole way down.", "Stop the set when you can't control the lowering."],
         mistakes=["Dropping fast.", "Jumping up to the top."], stop_if="Shoulder or elbow pain."),
    dict(slug="pull-up", name="Strict pull-up", pattern="Pull", stage=3, equipment_any=["high_bar"],
         equipment_label="Secure pull-up bar", overhead=True, default_rest_seconds=120, review_status="draft",
         cue="From a still hang, pull until your chin clears the bar, lower slowly. No swinging.",
         summary="Stages 3–5, draft pending review: strict pull-ups in small sets, always a rep or two short of your limit.",
         steps=["Step up to the bar and take an overhand grip a little wider than your shoulders.",
                "Hang still with your feet off the ground, shoulders gently pulled down.",
                "Pull until your chin clears the bar.", "Lower slowly until your arms are straight."],
         cues=["Leave 1–2 reps in reserve: never grind out a rep.", "A rep only counts without swinging or kicking."],
         mistakes=["Kipping or swinging.", "Half reps at the top.", "Dropping from the top."],
         stop_if="Shoulder, elbow or back pain."),
    dict(slug="push-up", name="Push-up", pattern="Push", stage=3, equipment_any=[], equipment_label="Floor",
         default_rest_seconds=90, review_status="draft", cue="Hands under shoulders, body straight, chest to the floor.",
         summary="Stage 3 onward, draft pending review: a full push-up on the floor.",
         steps=["Hands slightly wider than your shoulders, body straight from head to heels.",
                "Lower your chest toward the floor with elbows angled back.", "Push back up."],
         cues=["Go back to incline push-ups if the last rep slows down."], mistakes=["Hips sagging.", "Elbows flared out."],
         stop_if="Shoulder or wrist pain."),
]

ALTERNATIVES = [
    ("low-bar-row", "ring-row", "Same movement on rings or straps."),
    ("ring-row", "low-bar-row", "Same movement on a low bar."),
    ("incline-push-up", "wall-push-up", "Easier: hands on a wall."),
    ("squat", "sit-to-stand", "Easier: stand up from a chair."),
    ("band-external-rotation", "side-lying-external-rotation", "Light dumbbell, lying on your side only."),
    ("side-lying-external-rotation", "band-external-rotation", "With a light band."),
    ("push-up", "incline-push-up", "Easier: hands raised on a stable edge."),
]


def item(exercise, sets, target, **kw):
    return {"exercise": exercise, "sets": sets, "target": target, **kw}


STAGE1_TEMPLATE = {
    "schema": "project12.template.v1",
    "strength": [
        {"title": "Rows and shoulders", "items": [item("low-bar-row", 2, 6), item("scapular-pull", 2, 5, from_week=3),
                                                   item("band-external-rotation", 2, 10), item("plank", 2, 20)]},
        {"title": "Push, legs and core", "items": [item("incline-push-up", 2, 8), item("squat", 2, 12),
                                                    item("band-external-rotation", 2, 10), item("dead-bug", 2, 6)]},
        {"title": "Rows and push-ups", "items": [item("low-bar-row", 2, 6), item("scapular-pull", 2, 5, from_week=3),
                                                  item("incline-push-up", 2, 6), item("plank", 2, 20)]},
    ],
    "mobility": [
        {"title": "Mobility", "items": [item("wall-slide", 2, 8), item("thoracic-rotation", 2, 8)]},
    ],
}

def _stages():
    from .stages import STAGES as DEFS
    return [{"n": n, "name": d["name"], "what": d["what"], "next": d["next"], "review": d["review"]} for n, d in DEFS.items()]


STAGES = _stages()


def load_catalog(Exercise, ExerciseAlternative):
    by_slug = {}
    for data in EXERCISES:
        data = dict(data)
        data.setdefault("instructions", "\n".join(data.get("steps", [])))
        obj, _ = Exercise.objects.update_or_create(slug=data["slug"], defaults=data)
        by_slug[obj.slug] = obj
    keep = set()
    for rank, (a, b, note) in enumerate(ALTERNATIVES, start=1):
        link, _ = ExerciseAlternative.objects.update_or_create(exercise=by_slug[a], alternative=by_slug[b],
                                                               defaults={"note": note, "rank": rank})
        keep.add(link.pk)
    # links the catalog no longer lists (e.g. the old plank <-> dead-bug pair, seconds <-> reps) are removed;
    # past sessions keep their exercises, since a link is only an option for the future
    ExerciseAlternative.objects.exclude(pk__in=keep).delete()
    return by_slug
