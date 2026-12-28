"""Executable stage definitions (issue #12). Data only: `training/engine.py` reads it, nothing else decides a
prescription. Every number here is a project design choice inside the general principles cited in
docs/TRAINING-ENGINE.md; none of it is clinical guidance.

Review status (shown to staff and in the docs, and enforced by `active_stages()`):
- Stage 1 comes from the owner's starter program (docs/TRAINING.md). It is the only stage active by default.
- Stages 2–5 are DRAFT. They are implemented and tested end to end, but a member is only ever moved into them
  when the server lists them in P12_ACTIVE_STAGES. That is the site owner's decision. No exercise professional
  has reviewed any stage, and the app says so where a draft is shown.

Bump RULES_VERSION whenever a number or rule below changes; it is stored with every plan version.
"""
from django.conf import settings

RULES_VERSION = "rules.2026-12.v1"
FULL_BODY_VERSION = "full-body.2026-12.v2"  # stored too when the plan includes full-body training (#29)

# One variable at a time: `inc` is the step for the target (reps or seconds); sets change by one.
# lo/hi bound the target, min_sets/max_sets bound the set count. `evidence` = comfortable comparable sessions
# needed before a step up (2, or 3 for strict pull-ups, which are the hardest movement in the program).
LIMITS = {
    "low-bar-row": dict(lo=5, hi=12, inc=1, min_sets=2, max_sets=3),
    "ring-row": dict(lo=5, hi=12, inc=1, min_sets=2, max_sets=3),
    "wall-push-up": dict(lo=6, hi=15, inc=1, min_sets=2, max_sets=3),
    "incline-push-up": dict(lo=5, hi=12, inc=1, min_sets=2, max_sets=3),
    "push-up": dict(lo=3, hi=12, inc=1, min_sets=2, max_sets=3),
    "sit-to-stand": dict(lo=6, hi=12, inc=1, min_sets=2, max_sets=3),
    "squat": dict(lo=8, hi=15, inc=1, min_sets=2, max_sets=3),
    "band-external-rotation": dict(lo=8, hi=15, inc=1, min_sets=2, max_sets=2),
    "side-lying-external-rotation": dict(lo=8, hi=15, inc=1, min_sets=2, max_sets=2),
    "plank": dict(lo=15, hi=45, inc=5, min_sets=2, max_sets=3),
    "dead-bug": dict(lo=4, hi=10, inc=1, min_sets=2, max_sets=3),
    "wall-slide": dict(lo=6, hi=10, inc=1, min_sets=2, max_sets=2),
    "thoracic-rotation": dict(lo=6, hi=10, inc=1, min_sets=2, max_sets=2),
    "scapular-pull": dict(lo=4, hi=8, inc=1, min_sets=2, max_sets=3),
    "assisted-pull-up": dict(lo=3, hi=8, inc=1, min_sets=2, max_sets=3),
    "negative-pull-up": dict(lo=1, hi=4, inc=1, min_sets=2, max_sets=3),
    "pull-up": dict(lo=1, hi=6, inc=1, min_sets=2, max_sets=5, evidence=3),
    # full-body training (#29), draft. Weighted lifts climb 6 → 12 reps, then take the next listed weight from 6 again.
    "goblet-squat": dict(lo=6, hi=12, inc=2, min_sets=2, max_sets=3),
    "romanian-deadlift": dict(lo=6, hi=12, inc=2, min_sets=2, max_sets=3),
    "dumbbell-floor-press": dict(lo=6, hi=12, inc=2, min_sets=2, max_sets=3),
    "dumbbell-bench-press": dict(lo=6, hi=12, inc=2, min_sets=2, max_sets=3),
    "dumbbell-row": dict(lo=6, hi=12, inc=2, min_sets=2, max_sets=3),
    "split-squat": dict(lo=6, hi=12, inc=1, min_sets=2, max_sets=3),
    "step-up": dict(lo=6, hi=12, inc=1, min_sets=2, max_sets=3),
    "reverse-lunge": dict(lo=5, hi=12, inc=1, min_sets=2, max_sets=3),
    "side-plank": dict(lo=15, hi=40, inc=5, min_sets=2, max_sets=3),
    "suitcase-carry": dict(lo=20, hi=40, inc=5, min_sets=2, max_sets=3),
    "chin-up": dict(lo=1, hi=5, inc=1, min_sets=2, max_sets=2, evidence=3),
    "glute-bridge": dict(lo=6, hi=15, inc=1, min_sets=2, max_sets=3),
    "band-row": dict(lo=6, hi=15, inc=1, min_sets=2, max_sets=3),
}
GENERIC_LIMITS = {"reps": dict(lo=1, hi=15, inc=1, min_sets=1, max_sets=3),
                  "seconds": dict(lo=10, hi=60, inc=5, min_sets=1, max_sets=3)}

# Easier → harder versions of the same movement. A variant change is a step of its own (one variable), and a
# harder variant is only offered when the current one is at its ceiling and the stage allows it. The first ladder that
# lists an exercise decides; the weighted steps are usable only in full-body training (engine.usable).
LADDERS = [
    ["wall-push-up", "incline-push-up", "push-up"],
    ["sit-to-stand", "squat", "goblet-squat"],
    ["glute-bridge", "romanian-deadlift"],
    ["band-row", "dumbbell-row"],
    ["split-squat", "step-up", "reverse-lunge"],
    ["side-plank", "suitcase-carry"],
    ["incline-push-up", "dumbbell-floor-press"],
    ["incline-push-up", "dumbbell-bench-press"],
]

# Day templates. Items are in priority order: when the time budget is short, the last non-required items go first.
# `required` items stay (shoulder care while overhead pulling is in the plan); `main` marks the stage's key lift.
def _i(exercise, sets, target, **kw):
    return {"exercise": exercise, "sets": sets, "target": target, **kw}


MOBILITY = [{"title": "Mobility", "items": [_i("wall-slide", 2, 8), _i("thoracic-rotation", 2, 8)]}]

STAGES = {
    1: {
        "name": "Foundations", "review": "starter",
        "what": "Rows, incline push-ups, squats, shoulder care and core. Weeks 1–4, then repeat until it feels comfortable.",
        "next": "Rows feel comfortable at 10 reps for two sessions in a row, with no symptoms the next day.",
        "needs_equipment": [], "overhead": False,
        "days3": [
            {"title": "Rows and shoulders", "items": [_i("low-bar-row", 2, 6, main=True), _i("scapular-pull", 2, 5, from_week=3),
                                                       _i("band-external-rotation", 2, 10), _i("plank", 2, 20)]},
            {"title": "Push, legs and core", "items": [_i("incline-push-up", 2, 8), _i("squat", 2, 12),
                                                        _i("band-external-rotation", 2, 10), _i("dead-bug", 2, 6)]},
            {"title": "Rows and push-ups", "items": [_i("low-bar-row", 2, 6, main=True), _i("scapular-pull", 2, 5, from_week=3),
                                                      _i("incline-push-up", 2, 6), _i("plank", 2, 20)]},
        ],
        "days2": [
            {"title": "Rows, push and core", "items": [_i("low-bar-row", 3, 6, main=True), _i("incline-push-up", 2, 8),
                                                        _i("scapular-pull", 2, 5, from_week=3), _i("band-external-rotation", 2, 10),
                                                        _i("plank", 2, 20)]},
            {"title": "Rows, legs and core", "items": [_i("low-bar-row", 3, 6, main=True), _i("squat", 2, 12),
                                                        _i("incline-push-up", 2, 6), _i("band-external-rotation", 2, 10),
                                                        _i("dead-bug", 2, 6)]},
        ],
        # leaving: rows comfortable at 10+ reps and enough sessions in the stage
        "exit": {"item": ("low-bar-row", "ring-row"), "target": 10, "sets": 2, "sessions": 8},
    },
    2: {
        "name": "Assisted pull-ups", "review": "draft",
        "what": "Foot-assisted pull-ups, 2–3 sets of 3–8, with rows, push-ups and shoulder care continuing.",
        "next": "Assisted pull-ups feel comfortable at 3 × 6, and you've recorded at least one strict pull-up.",
        "needs_equipment": ["high_bar", "step"], "overhead": True,
        "days3": [
            {"title": "Assisted pull-ups and rows", "items": [_i("assisted-pull-up", 2, 4, main=True), _i("band-external-rotation", 2, 12, required=True),
                                                             _i("low-bar-row", 2, 10), _i("plank", 2, 30)]},
            {"title": "Push, legs and core", "items": [_i("incline-push-up", 3, 8), _i("squat", 2, 12),
                                                        _i("band-external-rotation", 2, 12, required=True), _i("dead-bug", 2, 8)]},
            {"title": "Assisted pull-ups and push-ups", "items": [_i("assisted-pull-up", 2, 4, main=True), _i("scapular-pull", 2, 6),
                                                                 _i("incline-push-up", 2, 8), _i("band-external-rotation", 2, 12, required=True)]},
        ],
        "days2": [
            {"title": "Pull, push and core", "items": [_i("assisted-pull-up", 3, 4, main=True), _i("band-external-rotation", 2, 12, required=True),
                                                        _i("incline-push-up", 2, 8), _i("low-bar-row", 2, 10), _i("plank", 2, 30)]},
            {"title": "Pull, legs and core", "items": [_i("assisted-pull-up", 3, 4, main=True), _i("band-external-rotation", 2, 12, required=True),
                                                        _i("squat", 2, 12), _i("scapular-pull", 2, 6), _i("dead-bug", 2, 8)]},
        ],
        "exit": {"item": ("assisted-pull-up",), "target": 6, "sets": 3, "sessions": 8, "test": 1},
    },
    3: {
        "name": "First strict reps", "review": "draft",
        "what": "Small, submaximal sets of strict pull-ups, slow lowering from the top, and assisted reps for practice.",
        "next": "Strict pull-ups feel comfortable at 4 × 2, or a recorded check of 3.",
        "needs_equipment": ["high_bar"], "overhead": True,
        "days3": [
            {"title": "Strict singles", "items": [_i("pull-up", 3, 1, main=True), _i("band-external-rotation", 2, 12, required=True),
                                                  _i("negative-pull-up", 2, 2), _i("low-bar-row", 2, 10)]},
            {"title": "Push, legs and core", "items": [_i("push-up", 2, 5), _i("squat", 2, 12),
                                                        _i("band-external-rotation", 2, 12, required=True), _i("plank", 2, 30)]},
            {"title": "Strict singles and assisted reps", "items": [_i("pull-up", 3, 1, main=True), _i("band-external-rotation", 2, 12, required=True),
                                                                   _i("assisted-pull-up", 2, 5), _i("dead-bug", 2, 8)]},
        ],
        "days2": [
            {"title": "Strict singles, push", "items": [_i("pull-up", 3, 1, main=True), _i("band-external-rotation", 2, 12, required=True),
                                                         _i("negative-pull-up", 2, 2), _i("push-up", 2, 5), _i("plank", 2, 30)]},
            {"title": "Strict singles, legs", "items": [_i("pull-up", 3, 1, main=True), _i("band-external-rotation", 2, 12, required=True),
                                                         _i("assisted-pull-up", 2, 5), _i("squat", 2, 12), _i("dead-bug", 2, 8)]},
        ],
        "exit": {"item": ("pull-up",), "target": 2, "sets": 4, "sessions": 8, "test_or": 3},
    },
    4: {
        "name": "Building volume", "review": "draft",
        "what": "Several sets of clean pull-ups, well short of failure; rows and push-ups keep pace.",
        "next": "Strict pull-ups feel comfortable at 3 × 5, or a recorded check of 6.",
        "needs_equipment": ["high_bar"], "overhead": True,
        "days3": [
            {"title": "Pull-up sets", "items": [_i("pull-up", 3, 2, main=True), _i("band-external-rotation", 2, 12, required=True),
                                                _i("low-bar-row", 3, 10), _i("plank", 2, 30)]},
            {"title": "Push, legs and core", "items": [_i("push-up", 3, 6), _i("squat", 3, 12),
                                                        _i("band-external-rotation", 2, 12, required=True), _i("dead-bug", 2, 8)]},
            {"title": "Pull-up sets and push-ups", "items": [_i("pull-up", 3, 2, main=True), _i("band-external-rotation", 2, 12, required=True),
                                                             _i("push-up", 2, 6), _i("negative-pull-up", 2, 2)]},
        ],
        "days2": [
            {"title": "Pull-ups, push, core", "items": [_i("pull-up", 4, 2, main=True), _i("band-external-rotation", 2, 12, required=True),
                                                         _i("push-up", 3, 6), _i("low-bar-row", 2, 10), _i("plank", 2, 30)]},
            {"title": "Pull-ups, legs, core", "items": [_i("pull-up", 4, 2, main=True), _i("band-external-rotation", 2, 12, required=True),
                                                         _i("squat", 3, 12), _i("push-up", 2, 6), _i("dead-bug", 2, 8)]},
        ],
        "exit": {"item": ("pull-up",), "target": 5, "sets": 3, "sessions": 8, "test_or": 6},
    },
    5: {
        "name": "Toward your goal", "review": "draft",
        "what": "Pull-up volume toward your own number, then a two-day maintenance plan once you reach it.",
        "next": "Your goal, at your pace. A recorded check at your goal offers maintenance or a new goal.",
        "needs_equipment": ["high_bar"], "overhead": True,
        "days3": [
            {"title": "Pull-up volume", "items": [_i("pull-up", 4, 4, main=True), _i("band-external-rotation", 2, 12, required=True),
                                                  _i("low-bar-row", 3, 10), _i("plank", 2, 40)]},
            {"title": "Push, legs and core", "items": [_i("push-up", 3, 8), _i("squat", 3, 15),
                                                        _i("band-external-rotation", 2, 12, required=True), _i("dead-bug", 3, 8)]},
            {"title": "Pull-ups and push-ups", "items": [_i("pull-up", 4, 4, main=True), _i("band-external-rotation", 2, 12, required=True),
                                                         _i("push-up", 3, 8)]},
        ],
        "days2": [
            {"title": "Pull-ups, push, core", "items": [_i("pull-up", 5, 4, main=True), _i("band-external-rotation", 2, 12, required=True),
                                                         _i("push-up", 3, 8), _i("plank", 2, 40)]},
            {"title": "Pull-ups, legs, core", "items": [_i("pull-up", 5, 4, main=True), _i("band-external-rotation", 2, 12, required=True),
                                                         _i("squat", 3, 15), _i("low-bar-row", 2, 10), _i("dead-bug", 2, 8)]},
        ],
        "exit": None,
    },
}

# Optional full-body training (#29), draft: what joins the pull-up work on each strength day, in priority order. The
# stage keeps deciding the key lift, required shoulder care, push-up version and gates; see `day_specs`.
# `weekly` marks the core exercise that stays every week: when time is short, optional work goes before it.
# FULL_BODY_NEW is what changes from a stage on, so each stage brings something new. A slot keeps its place in the day.
FULL_BODY = {
    "days3": [
        {"title": "Pull, squat and push", "items": [_i("goblet-squat", 2, 8), "push", _i("dead-bug", 2, 6)]},
        {"title": "Hinge, press and row", "items": [_i("romanian-deadlift", 2, 8), _i("dumbbell-bench-press", 2, 8),
                                                     _i("dumbbell-row", 2, 8), _i("plank", 2, 20, weekly=True)]},
        {"title": "Pull, legs and push", "items": [_i("split-squat", 2, 6), "push", _i("plank", 2, 20)]},
    ],
    "days2": [
        {"title": "Pull, squat and push", "items": [_i("goblet-squat", 2, 8), "push", _i("plank", 2, 20, weekly=True)]},
        {"title": "Pull, hinge and press", "items": [_i("romanian-deadlift", 2, 8), _i("dumbbell-bench-press", 2, 8),
                                                      _i("dead-bug", 2, 6), _i("dumbbell-row", 2, 8)]},
    ],
}

FULL_BODY_NEW = {
    2: {"split-squat": _i("step-up", 2, 6), "plank": _i("side-plank", 2, 15)},
    3: {"plank": _i("suitcase-carry", 2, 20)},
    4: {"split-squat": [_i("chin-up", 2, 1), _i("step-up", 2, 6)]},  # on a pull-up day, so pulling from the bar stays on the same days
    5: {"split-squat": [_i("chin-up", 2, 1), _i("reverse-lunge", 2, 6)]},
}

MIN_DAYS, MAX_DAYS = 2, 3  # strength days a week; rest between them is enforced by planner.back_to_back


def stage(n):
    return STAGES[max(1, min(5, int(n or 1)))]


def day_specs(n, freq, full_body=False):
    """The stage's strength days. With full body, each day keeps the stage's key lift and required items first, then
    adds the full-body ones; an exercise the stage already prescribes keeps the stage's own numbers."""
    key = "days2" if freq == 2 else "days3"
    days = stage(n)[key]
    if not full_body:
        return days
    own = {}
    for day in days:
        for it in day["items"]:
            own.setdefault(it["exercise"], {k: v for k, v in it.items() if k != "from_week"})
    push = own.get("push-up") or own["incline-push-up"]
    new = {}
    for k in range(2, n + 1):
        new.update(FULL_BODY_NEW[k])
    out = []
    for day, extra in zip(days, FULL_BODY[key], strict=True):
        items = [i for i in day["items"] if i.get("main") or i.get("required")]
        for i in extra["items"]:
            if i == "push":
                items.append(push)
                continue
            keep = {"weekly": True} if i.get("weekly") else {}
            swap = new.get(i["exercise"], i)
            items += [{**own.get(j["exercise"], j), **keep} for j in (swap if isinstance(swap, list) else [swap])]
        if n == 1 and extra is FULL_BODY[key][1]:
            items.append(own["band-external-rotation"])  # optional in Stage 1, required in every later stage
        out.append({"title": extra["title"], "items": items})
    return out


def limits(slug, unit="reps"):
    return LIMITS.get(slug) or GENERIC_LIMITS["seconds" if unit == "seconds" else "reps"]


def ladder_step(slug, direction):
    """The next easier (-1) or harder (+1) variant of the same movement, or None."""
    for ladder in LADDERS:
        if slug in ladder:
            i = ladder.index(slug) + direction
            return ladder[i] if 0 <= i < len(ladder) else None
    return None


def full_body_released():
    """Whether this server may prescribe the full-body exercises at all (P12_FULL_BODY, off by default). A member's own
    choice never stands in for it."""
    return bool(getattr(settings, "P12_FULL_BODY", False))


def active_stages():
    """Stages members may be moved into. Stage 1 is always active; later ones need P12_ACTIVE_STAGES."""
    raw = getattr(settings, "P12_ACTIVE_STAGES", "1")
    out = {1}
    for part in str(raw).replace(" ", "").split(","):
        if part.isdigit() and 1 <= int(part) <= 5:
            out.add(int(part))
    # a stage is only usable if every stage below it is too: no jumping over an inactive one
    n = 1
    while n + 1 in out:
        n += 1
    return set(range(1, n + 1))
