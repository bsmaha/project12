# Integration candidate and release checklist

The integration candidate (PR #14, reviewed pin `54e0717`) was merged into the RC branch and then `main` via PR #3 (`9b8fc61`). Nothing has been deployed; hosted CI remains intentionally skipped. The owner approved all five stages for the closed personal beta.

## What it contains

| PR / issue | Branch | What |
|---|---|---|
| #3 (#2) | `claude/ecstatic-keller-r3rb3t` | Phase 1 release candidate: accounts, plan, workouts, offline queue, API, deploy kit, license |
| #4 | `claude/health-connect-companion` | Health Connect companion (Android) and sleep/RHR import |
| #8 (#5) | `claude/ai-coach-byok` | AI Coach, bring your own key, proposals reviewed by the member |
| #9 | `design/ai-coaching` | Claudia D's AI Coach screens and handoff |
| #10 (#7) | `claude/launch-readiness` | Consented analytics, SEO, contact form |
| #11 | `design/home-features` | Home and feature pages, footer tagline |
| #13 (#12) | `claude/training-engine` | Deterministic five-stage engine, stage checks, settings preview |
| #6 | `claude/mcp-connector` | AI apps over MCP (ChatGPT), drafts only |

How the pieces fit:
- The coach (#5) and the connector (#6) both read `coach.context.build`, which now includes the engine's stage
  decision.
- Both draft through `coach.proposals` and share one rule, `training.adjust.ai_may_accept`: AI may only propose
  accepting suggestions that ease the plan. It never proposes progressions or stage moves.

## Switches: launch-only by default

Every optional capability is off unless set on the server, so the candidate deploys as the plain training app.

| Setting | Default | Turns on | Ready? |
|---|---|---|---|
| `P12_ACTIVE_STAGES` | app fallback `1`; private-beta deployment example `1,2,3,4,5` | members moving past stage 1 if their eligibility and progression checks pass | Owner approved all five for the closed beta; stages 2–5 remain draft awaiting qualified review before public launch. |
| `P12_COACH_ENABLED` | off | AI Coach and the AI section (also the kill switch for MCP) | Code complete, mocked tests only; no live provider call yet |
| `P12_MCP_ENABLED` | off | ChatGPT / MCP connector | Code complete, local tests only; needs HTTPS deploy for a client test |
| `P12_GTM_ID` / `P12_GA4_ID` | empty | consented analytics on public pages | Owner supplies the ID at launch |
| `P12_CONTACT_TO` | empty | contact form | Owner's address, server only |
| `P12_STRIPE_*` | empty | donations | Off until separately validated |
| `P12_SIGNUP_OPEN` | `0` | public sign-up | Owner's call at public launch |

Health Connect sync works only from the companion app with a per-device token the member creates, so nothing is
exposed until a member pairs a phone.

## Migrations

All migrations are additive: new tables and new nullable or defaulted columns. They apply in one `migrate` and roll
back by restoring the pre-update backup (`deploy/rollback.sh`).

| App | Migrations | What |
|---|---|---|
| accounts | 0002_engine_inputs | baseline/known flags, equipment and overhead fields (defaults) |
| training | 0002–0005 | client receipts, adjustment decisions, video reports, engine inputs (stage, set outcomes) |
| health | 0001 | device tokens, sleep and heart-rate summaries |
| coach | 0001 | settings, encrypted keys, proposals, call log |
| connector | 0001 | MCP call log |
| oauth2_provider | 0001–0022 (DOT 3.4.2's own) | OAuth applications, grants, tokens (django-oauth-toolkit 3.4.2) |
| donations | unchanged | — |

`deploy/rehearse.sh <base> <candidate>` checks the whole path on a scratch database, using a copy of the release
being replaced:
- install the base and seed an account;
- update to the candidate;
- confirm that account still plans and gets suggestions;
- roll back;
- confirm the schema is the base's again.

## Local evidence

- The SHA, the tests and the rehearsal result are recorded in the integration PR description.
- Hosted CI has not been run for this candidate, by instruction.

## Owner actions, in order

1. **Review and merge:** completed via PR #14 and #3.
2. **Hosted CI:** deliberately skipped by owner instruction.
3. **Deploy approval** for project12.hashcp.com (personal testing). Then follow `deploy/DEPLOY.md`: the first install
   runs steps 0–8, later releases use *Updating*. Server-only values to set there: the secret key, DB password,
   Resend key, `P12_CONTACT_TO`, and `P12_COACH_SECRET` if AI is turned on.
4. **Your own test account:** `deploy/manage.sh create_owner`, then onboard on your phone.
5. **Optional, after the deploy works:**
   - turn on `P12_COACH_ENABLED=1` and test the coach with your own key;
   - then `P12_MCP_ENABLED=1` and connect ChatGPT per `docs/MCP.md` (client registration is one server command;
     ChatGPT availability depends on your plan);
   - pair the Android companion (`docs/HEALTH-CONNECT.md`).
6. **Content you own:**
   - pick exercise demo videos from `training/exercise_videos.json` → `needs_candidates` (YouTube was not reachable
     from the build environment, so none were invented);
   - arrange qualified review of stages 2–5 before opening the full program to the public; private testing of all five is approved;
   - confirm the reuse rights noted in `docs/REUSE-AUDIT.md` → *Pre-release license audit*.
7. **Public launch (later):** `docs/LAUNCH.md` checklist: analytics ID, sign-up, launch copy.

## Not done, by instruction

No deployment, no hosted CI, no live AI, payment or analytics calls. The closed-beta configuration now enables all five stages; activation on the server happens at deployment.
