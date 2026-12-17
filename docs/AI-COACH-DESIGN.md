# Optional AI coaching: design handoff (issues #5 and #6)

Design: Claudia D. For: Claudia C (integration). Canvas: "AI coaching (optional)" and "AI connections & privacy" sections of the Project12 design artifact.

This is a template and UX contract only. Nothing here calls a provider, stores a key or adds a model. The branch is stacked on `claude/health-connect-companion` (#4), because Recovery reuses its health data. It never blocks the web launch or #3/#4. Merge it after them, behind the feature flag (default off).

## Principles the templates assume

1. **AI is an extra, never a step.** When the view passes no AI context, Today, Plan, Progress and Profile are unchanged. The workout, hold, swap and recap screens never show AI. There are no banners and no "try the coach" prompts.
2. **AI only runs when the user taps** Review my week or Ask, or when a connected app calls a tool. Nothing runs on signup, reminders, workout completion or a schedule.
3. **Every plan change goes through one review page** (`coach/proposal.html`), whether it came from BYOK or MCP. It shows the rationale, before and after, the deterministic checks, the refused parts with Project12's reason, and Approve or Keep my plan. The model can only draft.
4. **Provider output is untrusted.** Views parse it into typed fields (lists of plain strings). Templates autoescape everything. Evidence rows and their links come from Project12 records, matched by id, never from model text. Model text is never rendered as HTML, links or numbers we didn't compute.
5. **The key is write-only.** No template receives the key. The only part shown is `key_hint` (the last 4 characters).
6. **No new colours.** Status always pairs a word with a colour. Charts are single-series blue, partial sessions are hatched, and missing values show "–" and never 0.

## Files

| Template | Purpose | Proposed URL name |
|---|---|---|
| `app/coach/_layout.html` | Shared layout for AI pages; loads `css/coach.css` and `js/coach.js` only here | – |
| `app/coach/home.html` | Coach: weekly review button, one question with example prompts, "what the coach will see", saved reviews | `coach:home` |
| `app/coach/answer.html` | One answer: evidence, went well, can't tell, suggestions, link to a validated proposal, data used, Save / Don't save | `coach:answer <pk>` |
| `app/coach/state.html` + `_state.html` | Every non-happy state (table below), as a page or inside home | `coach:answer <pk>` while pending or failed |
| `app/coach/_data_used.html`, `_retry.html` | Includes | – |
| `app/coach/proposal.html` | Review an AI-drafted change (BYOK or MCP) | `coach:proposal <pk>`, POST `coach:decide <pk>` |
| `app/settings/ai/home.html` | Profile → AI connections hub; Turn off all AI | `ai:home`, POST `ai:off` |
| `app/settings/ai/key.html` | OpenAI key: empty, rejected, testing, connected; optional daily limit set by the user | `ai:key`, POST `ai:key_test`, `ai:key_remove`, `ai:key_cancel`, `ai:key_limit` |
| `app/settings/ai/consent.html` | What AI can see: training, notes, health (separate switch) | `ai:consent` |
| `app/settings/ai/external.html` | ChatGPT / MCP apps: connected apps, drafts waiting, connector address, example prompts, Disconnect | `ai:external`, POST `ai:revoke <pk>` |
| `account/authorize.html` | OAuth (Authorization Code + PKCE) consent page for MCP clients | your OAuth view |
| `app/health/insights.html` | Recovery: sleep, resting HR and training on one 14-day axis, plus a table | `health:insights` |
| `includes/_ai_links.html` | Entry links; renders nothing without `links` | – |
| `static/project12/css/coach.css`, `js/coach.js` | Styles; prompt-fill and copy button (progressive enhancement only) | – |
| `design/ai_samples.py` | Synthetic contexts for every template and state, plus `recovery_charts()` geometry (no Django imports) | – |

Each template starts with a `{% comment %}` that lists its exact context. `design/ai_samples.contexts()` gives a working example of each one.

## Edits to existing templates (one line each, inert by default)

- `app/today.html`: `{% include "project12/includes/_ai_links.html" with links=ai_links compact=True %}` under "Can't train today". Pass `ai_links=[{"label": "Ask the coach about this week", "url": …}]` only when the coach is connected.
- `app/progress.html`: the same include, as rows, before `</main>`. Pass Recovery when a phone is connected and Coach when the coach is connected.
- `app/plan.html`: a "Suggested by AI" panel above the weeks, from `ai_proposals=[{pk, title, source_label}]` (open, validated proposals only). Rule-based suggestions stay in their own panel.
- **Profile (view only):** add a group to `settings_groups` between Reminders and Your data, titled "AI and health data (optional)", with two rows:
  - **AI connections:** value "Off", or e.g. "Coach on · 1 app connected", linking to `ai:home`.
  - **Sleep and heart rate:** value "No phone connected" or "1 phone", linking to `health:overview`.

  Show the group even when everything is off, so the feature can be found.

## Coach states → `state` key

| Situation | `state` | Extra context | Notes |
|---|---|---|---|
| Flag on, no key | `off` | – | Offers set-up or Not now |
| Key set, consent never given or scope changed | `consent` | – | Nothing sent |
| < 2 logged sessions in 14 days, weekly review only | `no_data` | `sessions_needed`, `sessions_logged` | Checked before any call. Questions are never blocked: a new member can ask before the first workout (home uses `review_ready=False`) |
| Request in flight | `loading` | `pending={pk, kind}` | Page refreshes every 3 s; Cancel → `coach:cancel` |
| 401 / invalid key | `key_rejected` | `nothing_sent` | "Nothing was sent" only when we know it (local check, consent refusal); otherwise the copy says OpenAI may have received the request |
| Provider 429 quota / billing | `provider_quota` | `daily_left`, `daily_max`, `retry_url` | |
| User's own optional daily limit reached | `daily_limit` | `daily_limit` | Links to the key page to change it |
| Provider 5xx / connection | `provider_down` | `retry_url` | |
| Deadline hit (30 s) | `timeout` | `retry_url` | Copy warns it may still be billed |
| User cancelled | `cancelled` | – | |
| Feature flag off for everyone / kill switch | `unavailable` | – | Key and settings kept |

Every state shows the line "Your training isn't affected…". Logging never waits on the provider.

## Global flag and entry points

- **Global flag off (kill switch or an environment without AI):** no coach or AI entry anywhere, including the Profile "AI connections" row. Recovery can still show when health is enabled. The owner plans AI and Recovery to be live at launch (16 Dec), so the flag is on in production.
- **Flag on, member's AI off:** only the quiet Profile row ("AI connections · Off"). No banners and no workout prompts.
- **Limited data:** answers to questions asked with fewer than 2 logged sessions carry `limited_data=True`, and the page says it is based on the plan and settings only, not an assessment.
- **Pending and unsaved answers are temporary.** Cancel, key removal, consent revocation, disconnect and account deletion make them unreachable.

## Proposal page contract

`proposal` = `{pk, title, source ("byok"|"mcp"), source_label, created_at, plan_version, current_version, affects_label, rationale, week_label, rows:[{label, days:[{dow, kind, changed, rest}]×7}], checks:[str], refused:[{what, why}], status}`.

- `status` takes the values `open | approved | rejected | stale`.
- `checks` and `refused[].why` are fixed copy from the validator, not model text. Only `rationale` is model text, and it is shown escaped.
- Approve posts `decision=approve`, with the proposal pk as the idempotency key. Recheck plan version and every rule in one transaction. If either fails, set `stale` and change nothing.
- Approvals from before a disconnect or account deletion must not apply (#5 F).
- MCP `draft_plan_adjustment` returns this page's absolute URL as its review link.

## Consent

`ai/consent.html` posts three booleans: `training` (needed for any AI), `notes` (default off) and `health` (default off; disabled until a phone is connected).

- Store the date, the choices and a notice version for each change.
- Show the page before the first request and again when scope or provider changes (`first_time=True` → the button reads "Agree and continue").
- MCP grants are capped by these switches: a client with `health.read` still gets nothing if `health` is off here. The authorize page shows `health.read` disabled when no phone is connected.

## Recovery

Recovery is available whenever a phone is connected, with or without AI. Sharing it with the coach or an external app is a separate consent.


`recovery_charts(start, sleep_hours, resting_hr, training)` in `design/ai_samples.py` returns `charts/days/xlabels`.

- Feed it one value per local date from the existing single-source-per-kind nights (`health.services`), with `None` for missing days.
- `training` per day is `None` (rest day), `"test"`, or `{"status": "logged"|"missed"|"skipped", "prescribed", "at_target", "short"}`.
- The training bar is the share of prescribed sets done at target, unit-free: each set is judged against its own target (reps or hold seconds), so reps and seconds are never added. Sets logged below target stack hatched above it; by construction the bar never exceeds 100%. Rest = no mark, missed/skipped = "×", logged with nothing done = "0".
- The sleep scale grows past 9 h when needed, so bars never overflow. The table uses the same numbers as the charts.
- There are three charts, each with its own scale; never combine them on a dual axis. The table is always in the page.
- Nothing claims cause and effect, and the planner never reads this data (that matches #4's test).

## Needs owner or implementation check before release

- Provider retention copy on the consent page: check it against current OpenAI API data docs, and pass the real `provider_privacy_url`.
- The ChatGPT steps say "custom connector" generically on purpose; confirm the plan and availability wording at build time (#6 says to document it, not promise it).

## Owner decisions (16 Dec)

- **No Project12 daily cap on BYOK.** It's the member's key and bill. The key page has an optional "Daily limit" (default none, editable, removable). It counts requests, not tokens or money. "Remaining" shows only when a limit is set. The member's own limit (`daily_limit` state) is kept distinct from the provider's quota (`provider_quota`). Keep server-side short-window rate, concurrency and payload limits against loops and abuse; they aren't shown as a quota. MCP rate limits are separate.
- **Connector address: Claudia C.** The domain is `project12.hashcp.com`. Claudia C picks the MCP path and passes `connector_url` from settings; the designs show `https://project12.hashcp.com/mcp`.
- **New members can ask questions before their first workout.** Only the weekly review waits for data.
- **Recovery works without AI.** It needs a connected phone, not a coach key; only its "Ask the coach to compare" row depends on the coach.
- **Claudia C integrates these templates rather than rebuilding them.** This PR stays separate until #4 is merged. No deployment.
- **Buy Me a Coffee: Claudia C.** It's already `P12_SUPPORT_URL` → `support_url` in the RC; the card stays hidden until it's set.
- Example prompts are copied verbatim from the issues.

## Checks run on this branch

- **Render check:** 37 template/state renders from `design/ai_samples.py` with no unrendered template tags. `today.html`, `progress.html` and `plan.html` still compile. `manage.py check` is clean.
- **Browser check:** screenshots at 390 px of every template and state, before and after fixes.
- No new Python app code, migrations, secrets or real data.
