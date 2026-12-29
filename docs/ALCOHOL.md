# Alcohol journal
Optional feature [#79](https://github.com/bsmaha/project12/issues/79), design [#78](https://github.com/bsmaha/project12/issues/78). Code: `alcohol/`, on the shared [optional features](WELLNESS.md).

Off for everyone until they turn it on, and not offered at all until the server has `P12_ALCOHOL=1`. It is released with its own update: until then the switch stays off in production. A tracking tool only: no limits, targets, scores, streaks or advice, and it never calls an amount safe.

## What is stored
A local day is one of three things:

| State | Stored | Meaning |
|---|---|---|
| `recorded` | one or more `Episode` | Each with its own type, time and amount. Two drinks at 17:00 and 22:00 are two episodes |
| `alcohol_free` | `AlcoholFreeDay` | The member said so. For today it means so far |
| `not_recorded` | nothing | Unknown. Never read as zero, also after the last episode of a day is deleted |

- Only the type, the day and the start time are needed. Amount, strength, finish, name, notes and context may be left out, and are then unknown. Nothing is guessed.
- **The day** is the local day an episode started, also when it ended after midnight, so nothing is counted twice. The next day can still be alcohol-free. Moments are stored in UTC with the timezone they were entered in, so moving later moves no day.
- Nothing can be planned, so none of it is a `DayEntry` and the calendar rows of other features don't change.
- `Favorite` fills in the form. It never records anything.
- `Preferences` holds the unit a new form starts with. Pages: `alcohol/views.py` under `/app/alcohol/`, reached from Today, Plan and Profile. Today shows only the way there, never what is recorded.
- At most 24 episodes a day and 30 favorites. These are technical limits.

## Rules the services keep (`alcohol/services.py`)
- Every write starts with `require_on`, whose lock puts one member's writes in a row. That is what keeps a day from being both alcohol-free and recorded.
- **Nothing is replaced without a yes.** An episode on an alcohol-free day needs `replace_free`. Marking a recorded day alcohol-free needs `seen`, the `mark` of exactly the episodes the page showed. A missing, old or different one is refused.
- **Old forms are refused.** Changing or deleting an episode needs its `revision`, without a default. A form sent twice (`form_key`) saves once. Sent again with other values it is refused, so nothing typed disappears unnoticed.
- Clock changes: a skipped time is refused. A repeated one is its first pass, unless only the second is after the start.

## What the pages say
- **Who sees it.** The journal is private unless the member shares it. The pages read who it is shared with from the current choices (`views._privacy`), and never promise it in fixed words.
- **"Recorded drinks"** is the number of episodes, so that it isn't mistaken for the estimate in US standard drinks.

## Estimates (`alcohol/estimates.py`)
- Pure alcohol in grams: millilitres × ABV × 0.789 g/ml, the density of ethanol. One US fl oz is 29.5735 ml.
- A US standard drink is 14 g of pure alcohol ([NIAAA](https://www.niaaa.nih.gov/alcohols-effects-health/what-standard-drink)). Other countries use other sizes, so it is always named in full.
- Energy: what the member typed for the whole drink, or else the alcohol alone at 7 kcal per gram ([Regulation (EU) No 1169/2011, Annex XIV](https://www.legislation.gov.uk/eur/2011/1169/annex/XIV)). The two are kept apart, because the second leaves out sugar and mixers.
- Decimals are added up first and rounded last. A total says how many episodes it leaves out, is called incomplete beside the number, and is empty rather than 0 when nothing in it is known.
- `summary` gives totals per day, week (from Monday) or month, for all types or one. Today isn't over: it counts once it has a drink, and is otherwise given apart.

## Nutrition
Energy is only shown while nutrition is on. A drink can be linked to an eaten meal of that day or the day before or after, when its energy is already in there. It then isn't counted again, for as long as that meal stays recorded as eaten. The link is on the drink. Nothing is ever written to a meal, and nutrition's own pages, export and AI summary don't mention drinks.

## Reminder
Off by default, in Reminders. It adds one to the count in the shared daily email while the day has nothing recorded. The email never says what it is about.

## AI
Two switches under What AI can see and two permissions for a connected app, all off by default: `alcohol:read`, and `alcohol_notes:read`, which needs the first. What each one covers is in [AI-COACH.md](AI-COACH.md#optional-features-27). AI can only read. Energy and linked meals are in neither.

## The member's own data
Export (part `alcohol`, unticked, never part of `wellness` or another part) and deletion under Your data also work while the feature or the server switch is off. `counted_in_meal` says that a drink was linked; the meal itself isn't named. Deleting the account deletes everything. Import: [DATA-EXCHANGE.md](DATA-EXCHANGE.md#optional-features-27).

## Not built yet
The comparison with sleep, recovery and workouts. It needs enough days on both sides to say anything, and is left for later.
