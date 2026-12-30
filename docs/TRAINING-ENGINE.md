# Training engine (#12)

Project12's training plan is deterministic. The same answers and the same training log always produce the same plan
and the same suggestions. No AI, wearable or network call is involved. The AI Coach (#5) and the MCP connector (#6)
read the engine's output and may *propose* changes. Every change, whoever proposes it, goes through the same
validator and the same preview-and-approve step described here.

**Status: engineering draft. This is not exercise or medical advice.** Stage 1 runs the starter prescriptions Project12
has always used. Stages 2–5 are written, executable and tested, but they are **draft content**. No exercise
professional has reviewed any stage. The site owner decides which ones to offer (see [Activation](#activation)).

Code: `training/stages.py` (data), `training/engine.py` (rules), `training/adjust.py` (suggestions and approval),
`training/planner.py` (scheduling). Rules version: `rules.2026-12.v1`, which is stored on every plan version.

## 1. Inputs

`engine.inputs(profile)` returns a versioned snapshot. That snapshot is stored in `template.meta.inputs` on every plan
version, so a past plan can always be explained.

| Input | Source | Effect |
|---|---|---|
| Baseline strict pull-ups | onboarding step 1; *"I'm not sure"* stores `pullups_known=False` | entry stage and the starting pull-up numbers. Unknown is **not** zero: it starts at Stage 1 with its own reason, and no starting test is recorded |
| Goal (1–99) | onboarding, Profile → Goal | Stage 5 volume ceiling; maintenance when the goal is met. **Never** load or frequency |
| Aspiration date | optional | shown only. Never a deadline, and never changes the prescription |
| Experience | new / some / regular | regular: rows start mid-range in Stage 1 |
| Days | 2–3 strength days, never consecutive | 2 days uses each stage's `days2` templates; 3 days uses `days3` |
| Session minutes | 10 / 15 / 20 | items are added in priority order until the estimate is full; sets are trimmed before anything required is dropped |
| Equipment | onboarding, Profile → Equipment | stage gates (high bar, step) and exercise substitutions |
| Overhead restriction | onboarding, Profile → Safety answers | blocks Stages 2–5 and every overhead item |

**Safety answers.** An injury that isn't fully recovered, current overhead pain or restriction, or a clinician's advice sets the
restriction. An old, fully recovered injury doesn't. The member can answer again at any time in Profile → Safety answers
(`views.rules_out_overhead` is the one rule for both forms). A change to the restriction goes through the plan preview like any
other setting: setting it moves the plan to Stage 1, and lifting it, which needs all three answers, keeps the current stage, so
later stages still open by results. Setting it also closes the open overhead sets of a workout already
started (logged sets stay) and skips a missed session that has overhead work. A preview made before the latest answers is refused. Answers saved before "fully recovered" existed keep the restriction until the member changes
them. No clinician has reviewed these questions.

No max test is needed to start.

## 2. Stages

| # | Name | Review | Needs | Key lift | Exit criterion (all must hold) |
|---|---|---|---|---|---|
| 1 | Foundations | **starter** (live) | low bar or rings | low-bar / ring row | rows 2 × 10 comfortable, 8 sessions in stage, no recent pain |
| 2 | Assisted pull-ups | draft | high bar + step | foot-assisted pull-up | 3 × 6 comfortable, 8 sessions, **and** a recorded check of ≥ 1 strict rep |
| 3 | First strict reps | draft | high bar | strict pull-up | 4 × 2 comfortable **or** a check of ≥ 3; 8 sessions |
| 4 | Building volume | draft | high bar | strict pull-up | 3 × 5 comfortable **or** a check of ≥ 6; 8 sessions |
| 5 | Toward your goal | draft | high bar | strict pull-up | none; a check at the goal offers maintenance or a new goal |

**Entry from a baseline:** 0 or unknown → 1; 1–2 → 3; 3–5 → 4; 6+ → 5. Gates then apply in this order: overhead
restriction, missing equipment, inactive stage. Each gate lowers the entry stage and says why. Entering a later stage
needs a self-reported count, and the first stage check then requires recorded evidence.

**Starting numbers** (`engine._first_prescription`):
- Pull-up target is about half the reported count, never more than one below it, and at least 1.
- At Stages 4–5 a goal under 6 removes one set.
- Maintenance uses the minimum sets, and a target of at most half the goal.

All numbers are clamped to the limits below.

### Limits (per exercise)

| Exercise | Target range | Step | Sets | Comfortable sessions needed |
|---|---|---|---|---|
| Strict pull-up | 1–6 reps (Stage 5: ceil(0.6 × goal), clamped 4–10) | +1 | 2–5 (Stage 5: ≤ 4, or ≤ 5 if goal ≥ 10) | 3 |
| Foot-assisted pull-up | 3–8 | +1 | 2–3 | 2 |
| Slow lowering pull-up | 1–4 | +1 | 2–3 | 2 |
| Low-bar / ring row | 5–12 | +1 | 2–3 | 2 |
| Wall → incline → push-up | 6–15 / 5–12 / 3–12 | +1 | 2–3 | 2 |
| Sit-to-stand → squat | 6–12 / 8–15 | +1 | 2–3 | 2 |
| Plank | 15–45 s | +5 s | 2–3 | 2 |
| Shoulder care, mobility | fixed small ranges | +1 | 2 | 2 |

Ladders: wall push-up → incline push-up → push-up, and sit-to-stand → squat. A harder variant is offered only if its
stage is at or below the member's current stage.

## 3. Progression: one variable, comparable evidence

For each prescription `(exercise, sets, target)` in the current plan, `engine.comparable()` collects completed attempts
that:

- were logged under **this** prescription, from the plan version that introduced it onward (evidence from an older
  prescription is never reused);
- are within the last 28 days (freshness);
- were not shortened, swapped or substituted, and had every planned set logged; extra sets are ignored.

Each attempt is then classified:

| Class | Meaning |
|---|---|
| pain | pain stop, or next-day check-in "pain" |
| incomplete | a set was skipped or unlogged, or no difficulty rating was given |
| under | target missed on a set |
| hard | met, but rated hard, or next day "sore" |
| comfortable | met, and rated easy/OK |

`engine.decide_item` turns that evidence into one decision, changing **one** variable at a time:

1. Any pain → hold. Progression after pain or illness is never automatic.
2. The newest *N* attempts are all comfortable → raise the target by one step. At the top of the range, add a set
   instead. At max sets, offer the harder variant if it is allowed. Otherwise the item is at its ceiling. In
   maintenance → hold.
3. The two newest attempts are both under → lower the target by one step. At the floor, remove a set. At min sets,
   offer the easier variant. Otherwise the item is at its floor.
4. Anything else → hold ("not enough comparable evidence").

A skipped day is not evidence of weakness. It produces no attempt, so it changes nothing.

## 4. Stage checks and decisions

`engine.stage_status(user)` returns the stage, its review status, and checks with reason codes. Each check is `met`,
`missing`, `blocked` or `not_yet`:

| Code | What it checks |
|---|---|
| `sessions` | at least 8 completed strength sessions since entering this stage |
| `key_lift` | the stage's exit prescription met comfortably on the last comparable sessions |
| `strict_rep` | the recorded check that some exits require (or allow instead) |
| `no_pain` | no pain within 14 days |
| `equipment`, `overhead` | the next stage's gates |
| `reviewed` | the next stage is active (see Activation) |

Its single **decision** is what Today and Plan show:

| Decision | Label shown | When |
|---|---|---|
| `paused` | Plan paused | the member paused, or pain paused the plan |
| `time_away` | Review after time away | ≥ 14 days since the last session (or since the plan started) |
| `goal_reached` | Goal reached | a recorded check at or above the goal |
| `ready` | Ready to review next stage | every check met |
| `not_yet` | Not ready yet | otherwise; the missing checks are listed |
| `top` | Keep current plan | Stage 5 with the goal not yet reached |

While item suggestions exist, Plan shows "Adjust next workouts".

## 5. Suggestions and approval

`adjust.suggestions(user)` lists what the member may approve. Every suggestion has a deterministic key, so a declined
suggestion stays declined until the evidence or the plan changes.

| Kind | Trigger | Change |
|---|---|---|
| `restart` | ≥ 14 days away | listed alone; the next three strength sessions are one set each. No catch-up |
| `progress` / `reduce` / `variant` | `decide_item` as above | one item |
| `stage_up` | decision `ready` | the next stage's template, carrying progress already earned |
| `stage_down` | key lift at its floor and still under, no recent pain | the previous stage |
| `maintain` | goal reached | maintenance mode: minimum sets, and no progressions offered |
| `frequency` | 3 days a week, and ≥ 4 missed in 28 days that are at least half of the planned days | two days with the same rest between them; asked once per plan version |

Before anything is applied, each suggestion has a **Now / After** preview. `adjust.decide()` then:

- locks the member's profile row;
- re-derives the suggestion from current data, so a stale or forged key is refused;
- checks the base plan version, so a concurrent change is refused;
- writes a new plan version that takes effect **from today**;
- regenerates only future, unstarted sessions;
- records the decision under a unique key, so a double tap or replay does nothing.

All of this happens in one transaction. Past sessions and logged sets never change. A pain pause cannot be approved
away: while paused only suggestions that make the plan easier are offered, and accepting one leaves the plan paused.

Settings changes (goal, equipment, days, minutes) follow the same path:
- A change that removes what the current stage needs (the high bar, or a new overhead restriction) rebuilds the plan at
  the highest stage whose gates still pass, keeping earned progress on shared exercises and saying why.
- Raising the goal above the last recorded check (within a year) moves a maintenance plan back to building.
- Profile → change → **Review your plan** (Now / After / Why) → *Apply from today* or *Keep my plan*.
- A preview whose base version has moved is refused.
- Goal history is kept as plan versions that carry their inputs.

## 6. Scheduling real life

| Situation | What happens |
|---|---|
| Missed days | stay in history as skipped; nothing is made up, and they are not counted as weakness |
| Away ≥ 14 days | "Review after time away", then a gentle restart (one set of each exercise for three sessions) |
| Vacation, pain, illness | Pause: nothing can be trained, and the calendar goes on. The member and an AI's approved drafts can still change coming sessions, only to easier ones. Resume keeps those changes and skips the days in between |
| Repeated missed days | frequency review (3 → 2 days), never more days |
| Ambitious goal or near date | no extra load, frequency or volume |
| Short on time | 10-minute sessions keep the key lift and required shoulder care, and list what was left out |

## 7. Sources and design assumptions

**Sourced principles** (cited as general principles, not as validation of these numbers):
- Progressive overload in small steps, with progression of one variable at a time. ACSM position stand, *Progression
  models in resistance training for healthy adults*, 2009, PMID 19204579.
- 2–3 non-consecutive resistance days a week, and multi-joint work. ACSM, *Quantity and quality of exercise…*, 2011,
  PMID 21694556.
- Conservative progression and individualization for older adults. NSCA position statement, 2019, PMID 31343601.
- Strength can be maintained with much less volume than building it needs (the maintenance mode). Spiering et al.,
  *Maintaining physical performance: the minimal dose of exercise needed…*, 2021, PMID 33629972.
- Regulating load from logged performance and perceived effort. Helms et al., *Methods for regulating and monitoring
  resistance training*, 2020, PMID 33312273.
- Short sessions can still be effective (the session-length fitting). Iversen et al., *No time to lift? Designing
  time-efficient training programs…*, 2021, PMID 34125411.

**Design assumptions** (not from those sources; these need review):
- the specific stage boundaries and exit numbers;
- 8 sessions per stage;
- the evidence counts (2, and 3 for strict pull-ups) and the 28-day window;
- the 14-day absence and pain windows;
- the half-the-count starting rule and the Stage 5 ceiling of 0.6 × goal;
- the frequency-review thresholds;
- the time estimates (3-minute warm-up, 30 s setup, about 3 s per rep).

## 8. Reviewed vs draft

| Content | Status | Live for members |
|---|---|---|
| Stage 1 templates and limits | starter (unchanged Phase 1 content) | yes |
| Stages 2–5 templates, limits, exits | **draft** | those listed in `P12_ACTIVE_STAGES` |
| Exercises: foot-assisted pull-up, slow lowering pull-up, strict pull-up, push-up | **draft** (`review_status`) | only through an active stage at or below the member's own; refused everywhere else, and marked *Draft* on its public page |
| Shoulder care, mobility, rows, incline push-up, squat, plank, dead bug | starter | yes |
| Full-body exercises and their progression numbers (section 12) | **draft** | only with `P12_FULL_BODY=1`, for members who choose it |
| Demo videos for strict pull-up, slow lowering, push-up, wall push-up, sit-to-stand, side-lying rotation | picked by Claude, not watched by a person or checked by a professional ([VIDEO.md](VIDEO.md)) | shown after `publish_videos`; written instructions stay available |
| Decision rules (sections 3–6) | engineering draft, fully tested | for every stage in `P12_ACTIVE_STAGES` |

## One rule set for every path

`training/safety.py` holds the rules every path that writes a plan or a session must apply:
- the engine's build;
- import preview **and** apply;
- rollback;
- session materialization;
- manual swaps;
- AI drafts from the coach or MCP.

A path may be stricter, never looser. The rules:
- **Stage gate:** an exercise is prescribed only if its stage is active and no higher than the member's plan stage.
  An imported file's own `meta` is never trusted for this.
- **Bounds:** sets and target are within that exercise's limits (`stages.LIMITS`, stage-5 pull-up rule included).
  Session building clamps stored data to them as a backstop.
- **Units:** an alternative is measured like the exercise it replaces, so a swap keeps the target. The catalog has no
  cross-unit pairs, and `load_catalog` removes links it no longer lists.
- **Session length:** a strength day fits the member's minutes. The one exception is a day of only key or required
  items at their minimum sets: the engine never cuts those. Which items are key or required comes from the stage
  definitions; flags in an uploaded file are ignored.
- **Mobility days** hold only mobility exercises and take at most 15 minutes, so strength work never lands on a
  recovery day. Session building drops anything else from a stored mobility day, and trims a stored strength day
  that no longer fits from the end (never a key or required item).
- **Swaps** carry the target over unchanged, so the remaining sets and target must fit the alternative's own limits
  (a squat at 15 can't become sit-to-stand at 15, whose limit is 12).
- **One writer at a time:** import apply, rollback, settings changes and AI proposals all lock the member's profile
  row first, then re-check against the fresh profile and plan before writing.
- **Days:** 2–3 strength days with a rest day between them.

Import apply and rollback re-check all of this against the member's settings at that moment. A preview that no longer
fits is rejected; nothing is half-applied. Stage checks count only sessions completed in full. A session without a
difficulty rating gives no credit toward a step up; a skipped next-day check-in is never held against anyone.

## Activation

`P12_ACTIVE_STAGES` (environment, default `1`) lists the stages that may be prescribed. It must be contiguous from 1.
Inactive stages are never entered: onboarding caps the entry stage (and says so), and stage checks report `reviewed`
as blocked.

The owner decides which stages to offer. On 2026-12-28 the owner of p12.fit chose all five, with sign-ups open, and dropped the earlier condition of a professional review first. The deployment example lists all five; the application fallback remains `1`. Activation is not a claim of review, and does not bypass member-specific progression, equipment, recovery or pain gates.

To change it, set `P12_ACTIVE_STAGES` on the server and restart; no migration is needed. If a professional ever reviews a
stage, record it in `docs/reviews/stage-N.md` (who, date, changes, rules version), then change `review` in `training/stages.py`
and the exercises' `review_status`, and run the tests.

## 9. Sample plans

These come from `engine.build()` with all stages enabled, for illustration. The format is *day (minutes) | items*.

- **A: zero, 3 days, 15 min → Stage 1.**
  - Rows and shoulders (13): low-bar row 2×6, supported scapular pull 2×5, band external rotation 2×10, plank 2×20s.
  - Push, legs and core (14): incline push-up 2×8, squat 2×12, band ER 2×10, dead bug 2×6.
  - Rows and push-ups (12): row 2×6, scapular pull 2×5, incline push-up 2×6, plank 2×20s.
- **B: not sure, 2 days, 10 min, low bar and band → Stage 1.**
  - Rows, push and core (10): row 3×6, incline push-up 2×8.
  - Rows, legs and core (10): row 3×6, squat 2×12.
  - Its rationale lists what was left out to fit 10 minutes.
- **C: 1 pull-up, 3 days, 20 min → Stage 3.**
  - Strict singles (17): pull-up 3×1, band ER 2×12, slow lowering 2×2, row 2×10.
  - Push, legs and core (15): push-up 2×5, squat 2×12, band ER 2×12, plank 2×30s.
  - Strict singles and assisted reps (17): pull-up 3×1, band ER, foot-assisted 2×5, dead bug 2×8.
- **D: 4 pull-ups, goal 12 → Stage 4.**
  - Pull-up sets: pull-up 3×2, band ER 2×12, plank.
  - Push, legs and core: push-up 3×6, band ER, dead bug.
  - Pull-ups and push-ups: pull-up 3×2, band ER, push-up 2×6.
- **E: 8 pull-ups, goal 8 → Stage 5, maintenance.**
  - Pull-up 2×4 (minimum sets, half the goal), plus rows and push-ups.
- **F: 3 pull-ups, overhead restricted → Stage 1.**
  - Its rationale says "your count suggests Stage 4, but…", and no overhead items are included.

## 10. Test evidence

Run locally (`P12_TESTING=1 pytest`). `tests/test_engine.py`:
- prescriptions are deterministic;
- baseline and goal each change the plan, while an ambitious goal or date never does;
- unknown is not zero;
- gates, minutes and 2 days are honoured;
- `decide_item` table tests;
- comparable-evidence exclusions (old prescription, swaps, shortened sessions, unlogged sets, stale evidence).

It also runs simulated members:
- **walks every stage 1 → 5 to maintenance** with invariants checked at every approval (history unchanged, exactly
  one variable changed per item suggestion);
- reaches the goal early and moves to maintenance;
- starts higher;
- struggles and gets `stage_down`;
- pain blocks progression;
- misses days without being marked weak;
- gets a frequency review that keeps recovery spacing;
- has a stage change that is atomic, future-only and never applied twice;
- changes goal mid-plan (maintenance → building, history untouched);
- loses the high bar or gains an overhead restriction mid-plan (drops to Stage 1, no overhead items, no stage-up offered).

It also checks each set outcome as a distinct signal (explicit zero, unlogged, skipped, stopped, extra and over-target
sets, missing rating, hard, sore, pain), offline replay (a flushed queue never counts twice, and an entry queued against
a replaced session is refused rather than moved), and that every planned exercise has a demo candidate or a logged need.

`tests/test_engine_web.py` covers:
- onboarding with an unknown baseline and 2 days;
- settings preview, apply, keep, replay and stale;
- the plan status API and per-user isolation;
- a v2 template export → import round trip;
- v1 (pre-engine) accounts;
- schedules across both US and EU DST changes.

The browser suite adds a phone-width stage card and previewed schedule change, and phone-width onboarding with
"Not sure" and two days.

`deploy/rehearse.sh 7854561 HEAD` (local PostgreSQL, gunicorn) rehearses the update from the Phase 1 RC with the two
engine migrations: an account made on the old release still plans and gets suggestions afterwards, and rollback with
database restore returns exactly the base's applied migrations and tables.

Simulations test the algorithm on synthetic data. **They are not predictions about real people.**

## 11. Limitations

- Stages 2–5 and the numbers above are unreviewed drafts.
- The engine knows only what is logged. It cannot see form, grip, bar height or band strength beyond the selected
  equipment.
- Self-reported baselines are trusted for the entry stage only. Moving on needs logged evidence or a recorded check.
- Time estimates are approximate.
- Only one program (pull-ups) exists; goals are counts of strict pull-ups.
- The AI Coach and MCP read `stage_status` through the shared coaching context. Their proposals for stage moves use
  the same `adjust.decide()` path once the #5/#6 branches merge with this one.

## 12. Optional full-body training (#29)

**Draft content. No exercise professional has reviewed it**, and the app says so on the settings page and in the plan. It needs all three of:

1. the server release switch `P12_FULL_BODY=1` (environment, **off by default**, `stages.full_body_released()`);
2. the member's `strength` module turned on;
3. "Pull-ups and full body" chosen in Profile → Full-body training, through the usual Now / After preview.

Without all three, every plan is built exactly as before.

**While the switch is off**, members can still save their choice and weights, and the page says it isn't available yet.
No full-body exercise can be planned, imported, rolled back to, swapped to, progressed or started. If the switch is turned
off after plans were made, `planner.withdraw_full_body` runs before every app page, API or MCP call, training write and workout reminder:
future sessions go back to pull-ups, missed full-body days close as skipped, and full-body sets still open in a started
workout close as skipped. Logged sets, finished sessions, the saved choice and the weights stay. Turning the switch on
later changes no plan by itself: the member reviews and applies it again.

**Turning it on** is the owner's decision: set `P12_FULL_BODY=1` and restart. `deploy/update.sh` loads the exercises; on a local
server, run `load_catalog`. The public Exercises, Program and Equipment pages then show it too (`catalog.public`). The owner of p12.fit turned it on there on 2026-12-28, without a professional review.
If there ever is one, record it in `docs/reviews/full-body.md` (who, date, changes, rules version).

**Same engine.** `stages.day_specs` keeps each stage's key lift and required shoulder care first, then adds the items in
`stages.FULL_BODY`. An exercise the stage already prescribes keeps the stage's numbers. Stage gates, exits, days, session
length, evidence rules, approval and pain pauses are unchanged. The rationale states the weekly sets next to the pull-up
plan's; a new plan has at most 1.5 times as many, in the
same minutes. (With no bar and no band the pull-up plan is mostly empty, about 12 sets a week; full body then has up to 20.)

| Slot | First choice | Without that equipment |
|---|---|---|
| Squat | goblet squat | bodyweight squat |
| Hinge | Romanian deadlift | glute bridge |
| Press | dumbbell bench press (pair and bench) | floor press (pair), then incline push-up |
| Row | one-arm row | band row, or left out |
| One leg | supported split squat | none needed |

**Something new in each stage** (`stages.FULL_BODY_NEW`), so the year doesn't repeat itself. No exercise professional has reviewed these.

| From stage | New | Takes the place of | Without that equipment |
|---|---|---|---|
| 2 | step-up, side plank | split squat, plank | split squat |
| 3 | suitcase carry | side plank | side plank |
| 4 | chin-up, next to the step-up | none | left out |
| 5 | reverse lunge | step-up | none needed |

Chin-ups are only on a pull-up day, so pulling from the bar stays on two days a week. They are extra practice: the stage exits and the goal
still count strict pull-ups. A two-day plan has no one-leg slot, so of these it gets only the side plank and the carry.

**Core work every week, when the time allows.** One core exercise is marked `weekly`: when a day runs over time, every other optional exercise goes before it. And
an optional exercise gets another set only if the whole day still fits with every exercise at the top of its range
(`engine.room_for_set`); otherwise it moves to a harder version, if there is one, or stays. The key and required
exercises may still grow, so in short weeks they can fill the time and push the core exercise out: three days of 10 minutes, two days of
15 minutes or less, and two days of 20 minutes from Stage 3. Plans made before this rule keep their old behaviour until the member accepts a new stage or changes their settings.

There is no overhead press: overhead loading is left out on purpose.

**Weights** (`training/loads.py`). `Profile.strength_gear` lists dumbbell pairs, single dumbbells, kettlebells and a bench,
in kg or lb. Nothing is estimated from age, sex or body size. An unlisted weight is never prescribed.

1. *Baseline.* A weighted exercise starts without a weight. In the session the member picks a listed one that feels easy
   with 3+ reps to spare. There is no max test.
2. *Working weight.* After that session, one suggestion: keep that weight if it was comfortable, or the next lighter one if
   it was hard or under target. Never a heavier one.
3. *Progress.* Two comfortable sessions at the same sets, reps and weight → +2 reps, from 6 up to 12. At 12, the next listed weight,
   back at 6 reps. When there is none, or it is more than 50% and more than 2.5 kg (5 lb) heavier, a set is added instead.
4. *Reduce.* Two sessions under target → fewer reps, then fewer sets, then a lighter weight, then the version without weights.
5. *Pain.* Any pain or illness in the last 14 days holds every step up of the full-body exercises, on top of the plan pause.

During a workout the member can switch to a lighter listed weight, never above the planned one. Each set stores the weight
it was done with, and mixed or different weights are not evidence. Imports and rollbacks cannot raise a weight.

Turning the module off also marks missed full-body days as skipped, so none is offered late. A workout already started
can still be finished and recorded (unlike the server switch above, which closes its open sets). `planner.apply_settings` re-checks the module, the plan version and the listed
weights under the member's lock.

Changing focus keeps progress on shared exercises. Exercises that return within 28 days keep theirs too; later they start over.

**Design assumptions needing review:** the exercise selection and when each one joins, the 6–12 range with steps of 2, the 50% limit, and the
1.5 times workload.

## 13. Indoor and travel alternatives (#44)

For a day when the member can't train at their usual place. They pick **Indoor alternative** on a strength session that hasn't
started (Today, or a later day on Plan), choose *My indoor equipment* or *Bodyweight only*, and see the result before using it.
There is no weather data and nothing switches by itself. Code: `training/indoor.py`.

**Equipment.** `Profile.equipment` stays the list the plan is built from. `Profile.indoor_equipment` is separate and starts as not
set up. Saving it never changes the plan or its stage; only sessions already switched to indoor follow the new list. Weights and the
bench are listed once, for full-body training; one tick says whether they can be used indoors.

**What the session becomes**
1. Each exercise stays if it can be done there. Otherwise its first usable approved alternative takes over at the same sets and
   target. Otherwise it is left out and shown as **No equivalent**.
2. Nothing is added for what is left out. The session gets shorter, and the page says so. A shortened session stays at one set
   of each exercise.
3. When nothing in the session can be done there, the page offers to postpone or skip it.

Every exercise passes the same checks as any other session: stage, release switch, overhead restriction, unit and limits. The catalog
has **no alternative for pull-ups or scapular pulls**, and rows only swap between a low bar and rings, so bodyweight-only sessions
have no pulling. The page says that too. New alternatives are draft content too.

**One session only.** The session is changed in place and keeps its original prescription (`ScheduledSession.planned`), so the member
can go back until it starts. No plan version is created. If the plan is rebuilt later, that day stays switched, worked out again from
the new session. Postponing or shortening keeps the switch. Swaps during the workout, and swaps an AI drafts, use that session's equipment.

**Evidence**

| Counts | Doesn't count |
|---|---|
| history, sessions done, sets logged, time away | the 8 sessions a stage needs |
| pain, illness and next-day feedback | pulling exercises: comparable evidence, key lift, best sets |
| other exercises at exactly the plan's sets and target | exercises that replaced another one |

**Design assumption needing review:** pull-ups on an indoor bar not counting.

**Not included: filling the freed time** with exercises from the member's other strength days. Equal sets and time in one session
don't bound the load over several indoor days, or the recovery before the day the exercise was borrowed from. It needs its own rules
first.

## 14. Your year

Plan → **Your whole year** (`/app/plan/year/`) shows the stages and the next twelve months: main lift, what is new, when a
pull-up check makes sense, photo and measurement days, and the workouts of a week. Code: `training/year.py`. It is read-only: it
stores nothing and changes no plan. Everyone with a plan can open it.

**How.** The member's current plan is played forward with the rules above: `decide_item`, the stage exits and gates, and
`engine.build` for each new stage. It starts from the results already logged, so it moves with them on every visit.

**What it has to guess**
- *Pace.* Each step takes twice as many good sessions as the rules ask for (`PACE`), because some days are hard or missed.
- *Pull-up checks.* Twice the reps that are comfortable in a set, the reverse of the half-the-count starting rule.

Both are design assumptions, not predictions about a person. The page calls the dates estimates, says early, mid or late instead of a
day, and shows the weighted exercises as sets and a rep range, never a weight. A stage that is closed (equipment, safety answers, not
switched on) gets no date, and the page says why and links to the setting that holds it. Months never move anyone up: suggestions and approval are unchanged.

## 15. A member's own program (#66)

With `P12_OWN_PROGRAM` on, a member can load a program from a file. It runs through this engine with the file's numbers, rules and stages
in place of the ones above: [OWN-PROGRAM.md](OWN-PROGRAM.md). Plans without `meta.program` are not affected.
