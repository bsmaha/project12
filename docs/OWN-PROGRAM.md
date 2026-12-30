# Build your own program (#66)

A member answers a short questionnaire, copies a prompt into the AI they already use, and loads the one JSON file it writes. After a
preview of the whole program and their approval, it runs on the calendar like any other plan. Project12 calls no AI for this.
Server switch: `P12_OWN_PROGRAM` (off by default). Code: `training/program_file.py` (format, check, prompt), `training/programs.py`
(start, stages, leaving), `training/program_views.py` (pages under `/app/program/`).

## How it works

| Step | What happens | What is written |
|---|---|---|
| Questions | Goal, experience, any days, minutes, equipment and weights, optional age, sex and notes | A private draft |
| Prompt | Shown in full, copied by the member. It holds only those answers, the pull-ups they can do, "no hanging" if their safety answers say so, and the exercises they can use | Nothing |
| Load | One file or a pasted answer (text around the JSON is fine), up to 128 KB, with or without the questions | The checked draft, or nothing |
| Preview | Every stage, a typical week, the months ahead, notes, what changes in the settings | Nothing |
| Approve | A start date from today to four weeks ahead | Everything in one transaction. The preview stands for this draft, the current plan and the settings it was checked with; when one changed, nothing starts and the preview comes again. A second tap starts nothing twice |

## The file: `project12.program.v1`

`{format, name, summary, minutes, stages: [{name, purpose, weeks, workouts: [{day, title, exercises: [{id, sets, reps | seconds,
progress, up_to, rest_seconds}]}], move_on_when: {exercise, sets, reps | seconds}}]}`. The JSON Schema is at `/app/program/format/`.
One typical week per stage, 1 to 8 stages, 4 to 60 weeks together. No weights: the member
picks those in the workout. Unknown fields are refused. A new version of the format gets a new `format` value.

### Exercises the file brings itself

`exercises: [{id: "my-…", name, type, unit, each_side, equipment, other_equipment, weights, overhead, steps, stop_if, rest_seconds, video}]`,
up to 40, used in the workouts by their ID. Name, type, unit, equipment, `overhead` and 2 to 10 steps are required.

- They become private `Exercise` rows (`own-<program>-…`) in the same transaction as the start, and are deleted with the account.
  `Exercise.objects` leaves them out, so the library, plan imports, videos and Admin never show them. `Exercise.every` is for the code that
  looks up one member's plan (`planner.exercises_for`).
- `overhead` says whether the member hangs or works above the head. If the name or steps say so while the file says no, the app takes it as
  yes. A member whose safety answers rule it out can't load it, and later answers take it out of the plan.
- `equipment` codes and `weights` are checked. `other_equipment` is text, shown as a note: the app can't check it, and logs no weight for it.
- They have no approved alternatives, so without the equipment they are left out rather than replaced.
- `video` is optional. Only an https link to one YouTube video is kept, by its ID; any other link is left out with a note. The app doesn't
  fetch it when loading, shows it in the same click-to-load player, and says that nobody checked it. The weekly availability check of
  approved videos asks YouTube whether it still exists. The member can replace or remove it.
- Every page that shows one says that nobody reviewed it.

## Who decides what

The member decides how long, how often and how hard (Bohdan, 2026-12-29). The numbers of the Project12 plan are no limit here; the prompt
gives them as the usual ones.

**Stops a file**: it isn't readable or complete, has unknown fields, exercises or days, needs equipment or weights that aren't listed, goes
against the member's own safety answers, or has numbers the app can't run (over 10 sets, 99 reps, 600 seconds, 15 exercises or 4 hours a
workout, also with every exercise at its `up_to`), or text that can't be saved (control characters, half an emoji, marks that turn the reading
direction). These numbers are what the format can hold. Nobody reviewed them, and they don't mean that a dose is safe or right. Every problem is named with its stage, day and exercise, in one message to paste back to the AI.

**Only a note in the preview**: workouts longer than the chosen time (with a message to have them shortened), changed training days, a
program much shorter than a year, and for every stage (`program_file.stage_notes`):

- sets or reps above what the Project12 plan itself uses for the exercise;
- more than 20 sets a week of one type of movement;
- workouts on days in a row, with the exercises they repeat, or no rest day at all;
- an exercise, or the week, that starts with at least half more than the stage before reached;
- strict pull-ups above what was logged, or above what the stages before reach.

The notes of a stage come back in the question to open it, worked out again with what the member has logged by then. The thresholds only
decide when something is pointed out. No professional set them.

## Running it: the same engine

A stage is an ordinary plan version. Calendar, workouts, timers, logging, suggestions and pain pauses are the existing ones.
`meta.program` marks it (`{id, stage, of, name, stage_name, starts}`); `meta.stage` stays the engine's own number.

- Progress: `hold`, `add_reps`, `add_time`, `add_weight` (the next weight the member listed), `add_sets` (up to two more, while the time
  allows). Each step needs comfortable workouts and the member's yes. The same exercise can follow another rule on another day.
- No step makes a workout longer than 4 hours. A weight belongs to one day: a first weight or a step up on Monday leaves Wednesday as it is,
  and only workouts with that day's numbers and weight count for it.
- Next stage: 75 % of the stage's planned workouts done in full, `move_on_when` comfortable twice in a row, no pain in 14 days, and the
  member's yes. Both workouts are from the last four weeks. A hard, unfinished, painful or under-target one starts the row again, at any
  numbers, and so does going back below the mark. A step up that goes well keeps it: more reps, or a heavier weight after the mark was
  reached. A lighter weekday that was never at the mark is left out. The next stage is built with today's settings and open stages first:
  what changes is in the question, and it stays closed when a workout or its own `move_on_when` can't be done. The weeks in the file only make the estimated dates. After the last stage it goes on until the member loads something new.
- Changed equipment, weights or safety answers rebuild the stage with its progress. Approved alternatives take over, or the exercise is left out.
- Before the start date the days belong to the old plan. A paused plan stays paused: a program can be approved meanwhile, and training it waits until the member resumes.
- Leaving goes back to the Project12 plan with the days and length from before. Logged workouts never change.
- Switch turned off: nobody can make or load one, and a started program goes on. Its owner can still download or leave it.

## Private, and honest about review

A program, its answers and its file are visible to its owner only, are in their export and go with their account. The app says on the
preview and in the plan that nobody reviewed the program. Plan imports and rollbacks can't touch an own program.

## Shared programs (#68)

With `P12_SHARED_PROGRAMS=1` (needs `P12_OWN_PROGRAM=1`) a member can make the program they follow public. It is private until they do.
They see exactly what becomes public, choose a name to show and a description, and confirm. It is on `/program/` right away: nobody approves
it first (Bohdan, 2026-12-29). A listing is a copy of the program file and nothing else: no account, answers, workouts or notes. Email
addresses, links and phone numbers in its text are refused. The AI that wrote a program knew the member's answers and may have
repeated them in its text. The prompt forbids it, the page says so, and it points out words such as an age, an injury or the account's name. Sharing it again replaces the copy; taking it down or deleting the account
removes it at once. Copies others already started or downloaded are their own and never change.

Anyone can read a shared program and download its JSON. "Use this program" puts a copy in the member's own draft, checked with their own
equipment and safety answers, and goes to the normal preview. The original Project12 program comes first on the page. It has no JSON,
because it is worked out for each member by the engine. The pages say that nobody reviewed the shared ones, and search engines are told not to list
their pages. The cards on `/program/` are left out of search snippets, but that page itself can be found.

To hide one, on the server:

```
deploy/manage.sh shared_programs            # the list, with ids
deploy/manage.sh shared_programs hide 3     # not public any more, also when its owner shares it again
deploy/manage.sh shared_programs show 3
```

## Which AIs were tested

Tried by hand on 2026-12-29 with one prompt (three days, 15 minutes): **Gemini** and **Grok**. Both files loaded unchanged; Grok's had
workouts over the chosen time, which gives notes. ChatGPT, Claude and others are not tested, so the app doesn't promise that they work.

Those files used library exercises only. No AI was tried with exercises of its own yet.

Tests: `tests/test_own_exercises.py`, `tests/test_own_program.py` (format, notes, atomic start, a year of workouts through every stage, privacy, switch) and
`tests/e2e/test_own_program_browser.py` (phone, small phone, desktop).
