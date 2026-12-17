"""Executable stage definitions (issue #12). Data only: `training/engine.py` reads it, nothing else decides a
prescription. Every number here is a project design choice inside the general principles cited in
docs/TRAINING-ENGINE.md; none of it is clinical guidance.

Review status (shown to staff and in the docs, and enforced by `active_stages()`):
- Stage 1 comes from the owner's starter program (docs/TRAINING.md). It is the only stage active by default.
- Stages 2–5 are DRAFT. They are implemented and tested end to end, but a member is only ever moved into them
  when the server lists them in P12_ACTIVE_STAGES, which should happen only after a qualified exercise
  professional has reviewed the prescriptions (especially the overhead work).

Bump RULES_VERSION whenever a number or rule below changes; it is stored with every plan version.
"""
from django.conf import settings

RULES_VERSION = "rules.2026-12.v1"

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
    "pull-up": dict(lo=1, hi=6, inc=1, min_sets=3, max_sets=5, evidence=3),
}
GENERIC_LIMITS = {"reps": dict(lo=1, hi=15, inc=1, min_sets=1, max_sets=3),
                  "seconds": dict(lo=10, hi=60, inc=5, min_sets=1, max_sets=3)}

# Easier → harder versions of the same movement. A variant change is a step of its own (one variable), and a
# harder variant is only offered when the current one is at its ceiling and the stage allows it.
LADDERS = [
    ["wall-push-up", "incline-push-up", "push-up"],
    ["sit-to-stand", "squat"],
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

MIN_DAYS, MAX_DAYS = 2, 3  # strength days a week; rest between them is enforced by planner.back_to_back


def stage(n):
    return STAGES[max(1, min(5, int(n or 1)))]


def limits(slug, unit="reps"):
    return LIMITS.get(slug) or GENERIC_LIMITS["seconds" if unit == "seconds" else "reps"]


def ladder_step(slug, direction):
    """The next easier (-1) or harder (+1) variant of the same movement, or None."""
    for ladder in LADDERS:
        if slug in ladder:
            i = ladder.index(slug) + direction
            return ladder[i] if 0 <= i < len(ladder) else None
    return None


def active_stages():
    """Stages members may be moved into. Stage 1 is always active; later ones need P12_ACTIVE_STAGES after review."""
    raw = getattr(settings, "P12_ACTIVE_STAGES", "1")
    out = {1}
    for part in str(raw).replace(" ", "").split(","):
        if part.isdigit() and 1 <= int(part) <= 5:
            out.add(int(part))
    # a stage is only usable if every stage below it is too: no jumping over an unreviewed one
    n = 1
    while n + 1 in out:
        n += 1
    return set(range(1, n + 1))
