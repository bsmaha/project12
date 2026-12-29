"""Exercise catalog, from docs/TRAINING.md. Stage templates and progression rules live in `training/stages.py`.

General fitness, not treatment. `review_status`: "starter" = the owner's starter program; "draft" = later-stage
and full-body content that no exercise professional has reviewed (TRAINING-ENGINE.md); "reviewed" = one has.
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
         summary="A pull-up with your feet on a step, so your legs take part of the weight.", published=True, review_status="draft",
         steps=["Place a stable step under a secure bar.", "Grip the bar, feet on the step.", "Pull up using legs as little as you can.", "Lower slowly."],
         cues=["2–3 reps in reserve."], mistakes=["Kipping or jumping."], stop_if="Shoulder or elbow pain."),
    dict(slug="negative-pull-up", name="Slow lowering pull-up", pattern="Pull", stage=3, equipment_any=["high_bar"],
         equipment_label="Secure bar and a stable step", overhead=True, default_rest_seconds=90, review_status="draft",
         cue="Step up to the top position, then lower yourself slowly over 3–5 seconds.",
         summary="The lowering half of a pull-up, starting from a step at the top.",
         steps=["Stand on a stable step under a secure bar.", "Step up so your chin is above the bar, hands gripping it.",
                "Take your feet off and lower yourself slowly, 3–5 seconds, until your arms are straight.",
                "Put your feet back on the step. Never drop into a hang."],
         cues=["Control the whole way down.", "Stop the set when you can't control the lowering."],
         mistakes=["Dropping fast.", "Jumping up to the top."], stop_if="Shoulder or elbow pain."),
    dict(slug="pull-up", name="Strict pull-up", pattern="Pull", stage=3, equipment_any=["high_bar"],
         equipment_label="Secure pull-up bar", overhead=True, default_rest_seconds=120, review_status="draft",
         cue="From a still hang, pull until your chin clears the bar, lower slowly. No swinging.",
         summary="The movement the program builds toward: strict pull-ups in small sets, always a rep or two short of your limit.",
         steps=["Step up to the bar and take an overhand grip a little wider than your shoulders.",
                "Hang still with your feet off the ground, shoulders gently pulled down.",
                "Pull until your chin clears the bar.", "Lower slowly until your arms are straight."],
         cues=["Leave 1–2 reps in reserve: never grind out a rep.", "A rep only counts without swinging or kicking."],
         mistakes=["Kipping or swinging.", "Half reps at the top.", "Dropping from the top."],
         stop_if="Shoulder, elbow or back pain."),
    dict(slug="push-up", name="Push-up", pattern="Push", stage=3, equipment_any=[], equipment_label="Floor",
         default_rest_seconds=90, review_status="draft", cue="Hands under shoulders, body straight, chest to the floor.",
         summary="A full push-up on the floor.",
         steps=["Hands slightly wider than your shoulders, body straight from head to heels.",
                "Lower your chest toward the floor with elbows angled back.", "Push back up."],
         cues=["Go back to incline push-ups if the last rep slows down."], mistakes=["Hips sagging.", "Elbows flared out."],
         stop_if="Shoulder or wrist pain."),
    # Optional full-body training (#29): prescribed only when the member chose it.
    # `published=False` keeps them out of the core list; the public pages show them once the server offers them (public()).
    dict(slug="goblet-squat", name="Goblet squat", pattern="Legs", stage=1, equipment_any=["dumbbells", "kettlebell"],
         equipment_label="One dumbbell or kettlebell", default_rest_seconds=75, review_status="draft", published=False,
         cue="Hold the weight close to your chest, sit down between your knees, stand tall.",
         summary="A squat holding one weight in front of your chest.",
         steps=["Hold one weight against your chest with both hands.", "Feet shoulder-width, toes slightly out.",
                "Sit down between your knees to a comfortable depth, chest up.", "Stand up through the whole foot."],
         cues=["Finish every set feeling you could do 3 or more extra reps.", "Keep the weight touching your chest."],
         mistakes=["Knees caving in.", "Leaning forward as you stand."], stop_if="Knee, hip or back pain."),
    dict(slug="split-squat", name="Supported split squat", pattern="Legs", stage=1, equipment_any=[],
         equipment_label="A wall or counter for balance", default_rest_seconds=60, per_side=True, review_status="draft", published=False,
         cue="One foot forward, a hand on something steady, lower straight down.",
         summary="A one-leg-at-a-time squat with a hand on a wall or counter.",
         steps=["Stand beside a wall or counter and rest a hand on it.", "Step one foot forward and stay on the ball of the back foot.",
                "Lower straight down to a comfortable depth.", "Push up through the front foot. Do both sides."],
         cues=["Go only as deep as feels steady.", "Most of your weight stays on the front foot."],
         mistakes=["Front knee caving in.", "Dropping the back knee onto the floor."], stop_if="Knee or hip pain."),
    dict(slug="step-up", name="Step-up", pattern="Legs", stage=2, equipment_any=["step"],
         equipment_label="A sturdy step, a wall or rail for balance", default_rest_seconds=60, per_side=True, review_status="draft", published=False,
         cue="Whole foot on the step, stand up with that leg, step down slowly.",
         summary="Climbing onto a step one leg at a time, like a stair with control.",
         steps=["Stand in front of a step that can't move or tip, a hand near a wall or rail.", "Put one whole foot on the step.",
                "Lean slightly forward and stand up with that leg.", "Lower yourself slowly with the same leg. Do both sides."],
         cues=["Start low: below knee height.", "Push as little as you can with the back foot."],
         mistakes=["Bouncing off the back foot.", "Knee caving in.", "Dropping down."], stop_if="Knee or hip pain."),
    dict(slug="reverse-lunge", name="Reverse lunge", pattern="Legs", stage=5, equipment_any=[],
         equipment_label="None, a wall or counter for balance", default_rest_seconds=60, per_side=True, review_status="draft", published=False,
         cue="Step back, lower straight down, push through the front foot to stand.",
         summary="A split squat with a step: you go back and return to standing on every rep.",
         steps=["Stand tall, feet hip-width, a hand near a wall or counter.", "Step one foot back and stay on the ball of that foot.",
                "Lower straight down to a comfortable depth.", "Push through the front foot and step back to standing. Do both sides."],
         cues=["Take a wide enough stance to stay steady.", "Most of your weight stays on the front foot."],
         mistakes=["Front knee caving in.", "Stepping back onto a narrow line.", "Dropping the back knee onto the floor."], stop_if="Knee or hip pain."),
    dict(slug="side-plank", name="Side plank", pattern="Core", stage=2, equipment_any=[], equipment_label="Floor", unit="seconds",
         default_rest_seconds=45, per_side=True, review_status="draft", published=False,
         cue="Elbow under your shoulder, hips up, straight line, breathe.",
         summary="A plank on one side, for the muscles that stop you bending sideways. Knees on the floor is a full version, not a lesser one.",
         steps=["Lie on your side, elbow under your shoulder, knees bent.", "Lift your hips until you are straight from shoulder to knees.",
                "Hold and breathe normally.", "When that is easy, straighten your legs and lift from the feet. Do both sides."],
         cues=["Push the floor away with your forearm."], mistakes=["Hips sinking.", "Rolling the top shoulder forward."],
         stop_if="Shoulder or low back pain."),
    dict(slug="suitcase-carry", name="Suitcase carry", pattern="Core", stage=3, equipment_any=["dumbbells", "kettlebell"],
         equipment_label="One dumbbell or kettlebell, room to walk", unit="seconds", default_rest_seconds=45, per_side=True,
         review_status="draft", published=False,
         cue="One weight at your side, walk slowly, stay as upright as without it.",
         summary="Walking with a weight in one hand. It trains your grip and the core muscles that keep you upright.",
         steps=["Clear a path. Stand beside the weight and pick it up with bent knees and a flat back.", "Stand tall, weight at your side.",
                "Walk slowly with small steps, turning as you need to.", "Put it down with bent knees. Do both sides."],
         cues=["Finish feeling you could walk twice as long.", "Shoulders level."],
         mistakes=["Leaning away from the weight.", "Rounding the back to pick it up."], stop_if="Back, shoulder or elbow pain."),
    dict(slug="chin-up", name="Chin-up", pattern="Pull", stage=4, equipment_any=["high_bar"],
         equipment_label="Secure pull-up bar", overhead=True, default_rest_seconds=90, review_status="draft", published=False,
         cue="Palms facing you, pull until your chin clears the bar, lower slowly.",
         summary="A pull-up with your palms facing you, which gives the arms more of the work. It is extra practice and doesn't count toward your pull-up goal.",
         steps=["Step up to the bar and take a shoulder-width grip, palms facing you.", "Hang still, shoulders gently pulled down.",
                "Pull until your chin clears the bar.", "Lower slowly until your arms are straight."],
         cues=["Leave 1–2 reps in reserve."], mistakes=["Swinging or kicking.", "Dropping from the top."],
         stop_if="Elbow, shoulder or wrist pain."),
    dict(slug="glute-bridge", name="Glute bridge", pattern="Legs", stage=1, equipment_any=[], equipment_label="Floor",
         default_rest_seconds=60, review_status="draft", published=False,
         cue="On your back, feet flat, lift your hips until your body is straight from shoulders to knees.",
         summary="Hip strength lying on the floor, with nothing to lift but yourself.",
         steps=["Lie on your back, knees bent, feet flat and hip-width.", "Tighten your glutes and lift your hips.",
                "Pause when shoulders, hips and knees are in line.", "Lower slowly."],
         cues=["Push through your heels.", "Keep your ribs down."], mistakes=["Arching the low back at the top."],
         stop_if="Back or knee pain."),
    dict(slug="romanian-deadlift", name="Romanian deadlift", pattern="Legs", stage=1, equipment_any=["dumbbells", "kettlebell"],
         equipment_label="One dumbbell or kettlebell", default_rest_seconds=75, review_status="draft", published=False,
         cue="Soft knees, push your hips back, back flat, then stand tall.",
         summary="A hip hinge with one weight held in both hands, for the back of the legs.",
         steps=["Stand tall with one weight in both hands in front of your thighs.", "Bend your knees slightly and keep them there.",
                "Push your hips back and slide the weight down your legs, back flat.",
                "Stop when you feel the back of your legs, then stand up by pushing your hips forward."],
         cues=["Knee height is low enough.", "Finish every set feeling you could do 3 or more extra reps."],
         mistakes=["Rounding the back.", "Letting the weight drift away from the legs.", "Turning it into a squat."],
         stop_if="Any back pain, or pain down a leg."),
    dict(slug="dumbbell-floor-press", name="Dumbbell floor press", pattern="Push", stage=1, equipment_any=["dumbbell_pair"],
         equipment_label="A pair of dumbbells, floor", default_rest_seconds=75, review_status="draft", published=False,
         cue="On your back, press both dumbbells up, lower until your upper arms touch the floor.",
         summary="A press lying on the floor, which keeps the shoulders in an easy range.",
         steps=["Sit with a dumbbell on each thigh, then lie back with your knees bent.", "Start with your upper arms on the floor and forearms upright.",
                "Press both dumbbells up over your chest.", "Lower slowly until your upper arms touch the floor."],
         cues=["Elbows about halfway between your sides and straight out.", "Finish every set feeling you could do 3 or more extra reps."],
         mistakes=["Bouncing the elbows off the floor.", "Bending the wrists back."], stop_if="Shoulder, elbow or wrist pain."),
    dict(slug="dumbbell-bench-press", name="Dumbbell bench press", pattern="Push", stage=1, equipment_any=["dumbbell_pair"],
         equipment_label="A pair of dumbbells, sturdy bench", default_rest_seconds=75, review_status="draft", published=False,
         cue="Feet flat, press both dumbbells over your chest, lower with control.",
         summary="A dumbbell press on a flat bench.",
         steps=["Sit on the bench with a dumbbell on each thigh, then lie back.", "Feet flat on the floor, dumbbells beside your chest.",
                "Press both up over your chest.", "Lower slowly to a comfortable depth. To finish, bring them to your thighs and sit up."],
         cues=["Use a weight you can bring back down safely on your own.", "Finish every set feeling you could do 3 or more extra reps."],
         mistakes=["Elbows flared straight out.", "Lowering deeper than is comfortable."], stop_if="Shoulder, elbow or wrist pain."),
    dict(slug="dumbbell-row", name="One-arm row", pattern="Pull", stage=1, equipment_any=["dumbbells", "kettlebell"],
         equipment_label="One dumbbell or kettlebell", default_rest_seconds=60, per_side=True, review_status="draft", published=False,
         cue="One hand on a sturdy support, back flat, pull the weight toward your hip.",
         summary="A row with one weight while the other hand rests on something sturdy.",
         steps=["Rest one hand on a sturdy bench, chair or counter and hinge forward, back flat.", "Let the other arm hang with the weight.",
                "Pull it toward your hip, elbow close to your side.", "Lower slowly. Do both sides."],
         cues=["Shoulder away from the ear.", "Finish every set feeling you could do 3 or more extra reps."],
         mistakes=["Twisting the body to lift.", "Rounding the back."], stop_if="Back, shoulder or elbow pain."),
    dict(slug="band-row", name="Band row", pattern="Pull", stage=1, equipment_any=["band"], equipment_label="Resistance band, fixed at waist height",
         default_rest_seconds=60, review_status="draft", published=False,
         cue="Stand tall, pull the band to your ribs, squeeze your shoulder blades, return slowly.",
         summary="A standing row with a band when there is no weight to lift.",
         steps=["Fix the band at waist height to something that can't move.", "Step back until it is lightly stretched, arms straight.",
                "Pull your hands to your ribs.", "Return slowly."],
         cues=["Check the band for tears and the anchor before every set.", "Step closer to make it easier."],
         mistakes=["Leaning back to pull.", "Shrugging."], stop_if="Shoulder or elbow pain."),
]

ALTERNATIVES = [
    ("low-bar-row", "ring-row", "Same movement on rings or straps."),
    ("ring-row", "low-bar-row", "Same movement on a low bar."),
    ("incline-push-up", "wall-push-up", "Easier: hands on a wall."),
    ("squat", "sit-to-stand", "Easier: stand up from a chair."),
    ("band-external-rotation", "side-lying-external-rotation", "Light dumbbell, lying on your side only."),
    ("side-lying-external-rotation", "band-external-rotation", "With a light band."),
    ("push-up", "incline-push-up", "Easier: hands raised on a stable edge."),
    ("goblet-squat", "squat", "No weight."),
    ("goblet-squat", "sit-to-stand", "Easier: stand up from a chair."),
    ("split-squat", "sit-to-stand", "Easier: both legs, from a chair."),
    ("step-up", "split-squat", "Both feet stay on the floor."),
    ("reverse-lunge", "split-squat", "Easier: your feet stay in place."),
    ("side-plank", "plank", "Both forearms on the floor."),
    ("suitcase-carry", "side-plank", "No weight, on the floor."),
    ("romanian-deadlift", "glute-bridge", "No weight, lying on the floor."),
    ("dumbbell-bench-press", "dumbbell-floor-press", "Same press from the floor."),
    ("dumbbell-bench-press", "incline-push-up", "No weight: hands raised on a stable edge."),
    ("dumbbell-floor-press", "incline-push-up", "No weight: hands raised on a stable edge."),
    ("dumbbell-row", "band-row", "With a band."),
]

# Optional full-body training (#29). Exercises only it may prescribe; what each weighted one can be done with
# (training/loads.py); and equipment needed on top of `equipment_any`.
FULL_BODY = {"goblet-squat", "split-squat", "glute-bridge", "romanian-deadlift", "dumbbell-floor-press",
             "dumbbell-bench-press", "dumbbell-row", "band-row", "step-up", "reverse-lunge", "side-plank", "suitcase-carry", "chin-up"}
LOADED = {"goblet-squat": ("dumbbell", "kettlebell"), "romanian-deadlift": ("dumbbell", "kettlebell"),
          "dumbbell-row": ("dumbbell", "kettlebell"), "suitcase-carry": ("dumbbell", "kettlebell"), "dumbbell-floor-press": ("pair",), "dumbbell-bench-press": ("pair",)}
ALSO_NEEDS = {"dumbbell-bench-press": ["bench"]}


def public(qs):
    """The exercises this server offers, for the public pages: the core program, plus full-body ones once released."""
    from django.db.models import Q

    from .stages import full_body_released
    core = Q(published=True)
    return qs.filter(core | Q(slug__in=FULL_BODY) if full_body_released() else core)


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
