# AI Coach (optional, bring your own key) — issue #5

Project12 works fully without AI. The AI Coach is an opt-in extra. It is separate from the web release and off unless the
server sets `P12_COACH_ENABLED=1`. With the flag off there is no coach or AI entry anywhere, and every coach and AI URL
returns 404. The same coaching context and proposal rules serve the external MCP route (#6).

The screens are Claudia D's design from PR #9 (`docs/AI-COACH-DESIGN.md`), integrated as delivered. The views fill each
template's documented context.

## Where it appears

- **Profile → "AI and health data (optional)".** The "AI connections" row shows only when the flag is on. The "Health Connect" row always shows.
- **Today:** one quiet link to the coach, only when the coach is set up.
- **Progress:** a Recovery row when a phone is connected, and a Coach row when the coach is set up.
- **Plan:** a "Suggested by AI" panel with open proposals.
- **Never on** the workout, hold, swap or recap screens. There are no banners or prompts.

## What the member does

1. **AI connections → Set up with your key** (`ai:key`). Paste an OpenAI key. Project12 runs one tiny test call with no
   training data. A rejected key is not stored. An accepted key is stored encrypted, and only its last four characters
   are ever shown.
2. **Choose what may be shared** (`ai:consent`):
   - training summary (required);
   - session notes (optional);
   - sleep and resting heart rate (optional, and only once a phone is connected);
   - each optional feature that is on, with its own switches ([below](#optional-features-27)).

   Every change is stored as a `ConsentRecord` with its time, the choices, the notice version and the provider. A new
   notice version (`coach.hooks.NOTICE_VERSION`) asks again. Narrowing the choices makes unsaved answers unreachable.
3. **Coach home** (`coach:home`) shows "What the coach will see", built from the same summary that is sent.
   - **Weekly review** needs 2 logged sessions in 14 days (partial ones count), and is checked before any call.
   - **Questions** (up to 500 characters) are always allowed. With little data the answer carries `limited_data`, and the
     page says it isn't an assessment.
4. **Answer** (`coach:answer`) shows typed fields only: title, evidence, what went well, what it can't tell, and
   suggestions.
   - Evidence links only to the member's own sessions, matched by id.
   - The safety note is Project12's fixed copy, not model text.
   - Unsaved answers last 2 hours, then 404. **Save** keeps one; it then appears under Saved reviews and in the export.
5. **Suggested change** (`coach:proposal`) shows Now and After for the week, Project12's checks, and the parts it left
   out. Approve or Keep my plan (`coach:decide`). Nothing changes until Approve.

**Optional daily limit.** It is set on the key page, default none, and counts requests made that local day. It is the
member's own cap (`daily_limit` state), distinct from the provider's quota (`provider_quota`). Project12 itself sets no
daily cap.

**Turn off all AI** (`ai:off`) removes the key and consent, deletes unsaved answers and closes open proposals. Saved
reviews stay until deleted, one by one or with the account. **Remove key** removes the key and unsaved answers, and
closes the coach's open proposals.

## Rules the code enforces (not the prompt)

- **AI proposes; code applies.** `coach/proposals.py` accepts only these operations:
  - `shorten` (`planner.shorten`);
  - `postpone` (`planner.postpone`, which keeps rest days);
  - `swap` to an approved alternative that the member's equipment and gentle-start setting allow;
  - `recovery` (`planner.recover`): the plan's own mobility day instead of a strength session;
  - `accept_suggestion`, for an open suggestion that makes the plan easier (`adjust.ai_may_accept`).

  No operation can raise sets, reps or seconds, resume a paused plan, or touch a started, past or closed session, or
  another member's session. An invalid draft from the model is never linked.
- **A pause stops training, not planning.** All of these work while the plan is paused. Approving one never resumes it: that
  is only the member's own button on Today, and `workouts._check_trainable` refuses every start and set until then. The
  context says both (`training_allowed`, `planning_allowed`).
- **Apply re-checks everything** under the member's profile lock, then applies all of it or none of it. A proposal that
  no longer fits is marked stale, and that is committed. A second click changes nothing.
- **An optional feature has its own two operations**, described below. They never touch the workout plan.
- **Indoor alternatives are marked.** Each session says where it was done (`place`), and the rules say an indoor or
  bodyweight session is never evidence of pull-up ability. An AI can't switch a session, and doesn't see the indoor list.
- **Notes are data.** The context says so, and the validator does not depend on the model obeying it.

## Optional features (#27)

Code: `wellness/ai.py`, used by the coach and by connected apps. Each switch is off until the member turns it on, and is
only shown while its feature is on.

| Switch | AI can read or do |
|---|---|
| `nutrition:read` | Meals of the last and next 14 days, recipes, foods to avoid and liked foods. No nutrition figures |
| `nutrition:draft` | Suggest meals to add on the next 14 days |
| `supplements:read` | What the member tracks, with their amounts, instructions and times, and how many were taken in 14 days |
| `supplements:draft` | Suggest other times of the day for something already tracked, as many as before |
| `measurements:read` | The last 5 values of each body measurement, up to a year back |
| `screenings:read` | The last 3 values of each screening result |
| `photos:read` | Look at progress photos, one at a time. Connected apps only |
| `meal_photos:read` | Look at photos of meals, one at a time, with what was recorded for the meal, figures included. Connected apps only |
| `meal_photos:draft` | Suggest what was eaten at a meal with a photo. Connected apps only |
| `alcohol:read` | Each of the last 28 days as recorded, alcohol-free or not recorded, and the drinks: type, amount, strength, times and estimates |
| `alcohol_notes:read` | Names, notes (240 characters) and context of those drinks. Does nothing without `alcohol:read` |

- **Alcohol** has no draft. AI is told to describe without judging, to suggest no limit, target or way to cut down, and to send
  signs of withdrawal to medical help. No other summary mentions these records.
- **Never shared:** notes on meals, supplements, measurements and photos. Progress and meal photos only go to connected
  apps, never to the coach: [MCP.md](MCP.md#progress-photos).
- **A draft needs its read switch too.** Without it the draft switch does nothing.
- **What a draft can't do is refused in code** (`ai.check`), whatever the AI writes: a food on the member's avoid list,
  calorie numbers, fasting or skipped meals, a supplement presented as a meal, a new product, an amount, or how often
  something is taken. The word checks catch the common forms only. The member's approval is what protects them.
- **Approval** works as for the plan: `coach:proposal` shows Now and After, and Approve checks everything again under the
  same locks. If anything it was based on changed, the draft is marked out of date and nothing is written. A draft holds
  a workout change or changes to one feature, never both.
- **Ending it:** turning a switch off, turning the feature off, turning off all AI or disconnecting the app closes open drafts
  at once. Turning the feature off also clears its switches, so turning it on again shares nothing. Deleting a feature's data
  deletes its drafts.
- **Taking something back during a request.** The summary is made while the switches are locked, checked once more just before it
  is sent, and compared again before the answer or draft is kept. If anything was taken back meanwhile, even if it was turned
  on again, the answer is thrown away. That covers these switches, notes, Health Connect kinds, the key, all AI, and deleting a
  feature's data. What was already sent can't be recalled.
- **A supplement's directions.** A draft of new times ends when anything about the product, its amount, schedule, directions or
  notes changes. Times that go against directions the app recognises ("with breakfast", "with food", "before bed") are
  refused, and so is any move when the directions have other words about timing ("empty stomach", "in the morning", "2 hours
  after"). It knows common English words only, so the page shows the directions beside the new times and says to check them.
- **The notice version** (`NOTICE_VERSION`, now 5) goes up when a kind of sharing is added. Members who agreed to an older one are
  asked again before anything is sent, also to an app that is already connected. Version 2 added these switches, 3 progress photos
  and 4 meal photos. Version 5 only added the two alcohol switches, so an agreement to version 4 stays valid for what it named
  (`VALID_VERSIONS`). It can't cover alcohol: a switch counts only when the page that was agreed to had it (`Scope.since`).

## Provider call

- The call runs inside the request: one attempt, a 30-second deadline, no retries, so a retry never bills twice. The
  design's `loading` and `cancelled`-while-pending states are not reached without a background worker. Cancel on an
  answer simply discards it. **Try again** is a deliberate new request.
- Protection against loops and double submits (not a quota, and not shown as one):
  - one request at a time per member (`cache.add` lock);
  - 6 requests per 10 minutes;
  - 10 key actions per 15 minutes.
- The request goes to `https://api.openai.com/v1/chat/completions` with:
  - `response_format: json_schema` (strict);
  - `max_completion_tokens: 1500`;
  - `store: false`.

  The default model is `gpt-5.4-mini` (`P12_COACH_MODEL`).
- **How failures map to states:**
  - invalid key → `key_rejected`;
  - no credit → `provider_quota`;
  - deadline → `timeout`;
  - anything else (rate-limited, 5xx, unreadable output, refusal) → `provider_down`.

  The provider's message is never shown, logged or stored. Failed requests are kept only as a state, for Try again.

## Server setup (when the owner enables it)

```
P12_COACH_ENABLED=1
P12_COACH_SECRET=<32 random bytes, base64>   # e.g. python -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())"
```

The secret lives only in the env file. If it is lost, every saved key becomes unreadable, and members add their key
again. The server must be able to reach `api.openai.com`.

## Before release (from the design handoff)

- **Confirm OpenAI's data-controls URL.** It is `PROVIDER_PRIVACY_URL` in `coach/views.py` and is currently
  unverified, together with the retention copy on the consent page.
- **The ChatGPT connector (#6) isn't built.** `ai:external` returns 404 and the hub hides "How to connect" until
  `P12_MCP_ENABLED` is set.

## Verified / not verified

- Verified offline with a fake transport:
  - `tests/test_coach.py`;
  - `tests/test_health.py::test_recovery_*`;
  - `tests/e2e/test_coach_browser.py`: real Chromium, Profile → AI connections → key → consent → example prompt → answer
    → proposal → approve.
- **Not verified:** a live OpenAI call. No real key is used in development, and this sandbox cannot reach
  `api.openai.com`. The first live check is the owner saving their own key after deployment.
