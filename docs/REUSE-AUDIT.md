# Reuse audit — Phase 1 (issue #2)

Done 2026-12-16 before and during the vertical slice, as `docs/REUSE.md` requires.
All sources are the owner's own repositories. No source repository was changed.
Nothing below copies client code, secrets, private data or production configuration;
where a repository is proprietary (HashCP) only the *pattern* was reused and the code
here is written fresh.

| # | Area | Source (repo @ commit, path) | Decision | What was taken / why |
|---|---|---|---|---|
| 1 | Env-driven settings; refuse to start without a secret outside debug | hashcp @9949c58, account service settings (`hashcp-sync`) | **Adapt (pattern)** | `config/settings.py`: every setting from `P12_*`; no secret → `ImproperlyConfigured`. Proprietary repo, so rewritten. |
| 2 | Health endpoint, log redaction of token URLs | hashcp @9949c58 | **Adapt (pattern)** | `core/views.health` returns only `{"ok": bool}`; `core/logfilters.RedactSecrets` strips verify/reset tokens. |
| 3 | Fixed-window rate limiting through the Django cache | hashcp @9949c58 | **Adapt (pattern)** | `core/ratelimit.py`, used on signup, login, reset, resend, donation. DB cache in production (no Redis). |
| 4 | Service layout: dedicated account, systemd unit, env file outside the docroot | hashcp @9949c58, `hashcp-sync.service` (docs) | **Adapt** | `deploy/project12.service`, private environment file. |
| 5 | Hardened loopback-only systemd unit | wp-bulk-replace @6070bd6, `tools/wpbr-crm/deploy/wpbr-crm.service` | **Adapt** | Same hardening set; dropped `IPAddressDeny` because Project12 must reach Resend and Stripe; `ProtectHome=read-only` for source access under the service account's home. |
| 6 | Transactional email through Resend over HTTPS with django-anymail | dogear @258c3c4, settings and mail-delivery experience | **Reuse (dependency + config)** | `django-anymail==14.0`, Resend backend when `P12_RESEND_API_KEY` is set, console otherwise. Separate API key for Project12. |
| 7 | Email verification / password reset flow | dogear @258c3c4, `accounts/adapters.py` (django-allauth) | **New (lighter)** | Dogear's flow depends on django-allauth; for one email/password login that is more dependency than needed. Project12 uses Django's built-in reset views plus a signed, time-limited verification token; reset answers the same whether or not the address exists. |
| 8 | Idempotent scheduled email (claim a delivery key before sending) | dogear @258c3c4, `notifications/models.py` (`dedupe_key` unique) | **Adapt** | `accounts.EmailDelivery` unique key; `send_reminders` claims before sending, 3 attempts, quiet hours. |
| 9 | Cron job locking | dogear @258c3c4, `scripts/run_scheduled.sh` | **Adapt (lean)** | One job, one small box: `flock -n` per job in `deploy/crontab.txt` instead of the full slot/alert wrapper. |
| 10 | Nightly encrypted PostgreSQL backup + restore drill | dogear @258c3c4, `scripts/backup_database.sh`, `scripts/restore_drill.sh` | **Adapt** | `deploy/backup.sh`, `deploy/restore_drill.sh`: pg_dump custom format, optional GPG + rclone, retention. Media archiving dropped (no uploads). |
| 11 | Env file read as data, never `source`d | dogear @258c3c4, `scripts/read_dotenv.py` | **Adapt** | `deploy/manage.sh` / `backup.sh` parse `P12_*=` lines in bash; no python-dotenv dependency. |
| 12 | "Buy me a coffee" donations: Stripe Checkout + signed webhook | fleetleaks @7c76ff9, `wordpress/mu-plugins/fleetleaks-donations.php` | **Adapt (port PHP → Django)** | `donations/`: same raw-HTTPS Checkout session (one-off or monthly), same `Stripe-Signature` HMAC scheme. **Changed:** unset webhook secret now refuses all events (original accepted), 5-minute timestamp tolerance added, A/B button variants and the supporter wall dropped (owner: "don't need supporter wall"). |
| 13 | Mobile-first UI, templates, CSS tokens, fonts, workout JS | project12 design (merged @6945c1b) | **Reuse** | Moved `design/templates` → `templates`, `design/static` → `static`; small fixes only (narrow-phone stepper, done-phase form action, offline-queue storage failure). |
| 14 | Training domain: planner, set logging, offline queue replay, import/export | — | **New** | No existing project has this domain. |
| 15 | Tests: pytest + pytest-django, behaviour-oriented | dogear @258c3c4 testing policy | **Reuse (policy)** | Tests cover isolation, idempotency, safety pauses, import rules, video review gate, reminders, webhook signature. |

## Launch readiness (issue #7)

| # | Area | Source | Decision | What was taken / why |
|---|---|---|---|---|
| L1 | Rate limits on the contact form | `core/ratelimit.py` (HashCP pattern, row 3) | **Reuse** | 5/h per IP, 3/h per email. |
| L2 | Email delivery | Resend through django-anymail (row 6) | **Reuse** | Contact messages use the same backend; console backend until configured. |
| L3 | CSP with no inline script | `core/middleware.SecurityHeadersMiddleware` | **Extend** | Google origins added per response only when the consented tag loads; still no `unsafe-inline` for scripts. |
| L4 | Analytics behind first-party wrappers | Dogear rule "Sentry + PostHog behind first-party wrappers" | **Adapt (rule)** | One loader `static/project12/js/analytics.js`; page and event names decided here, not by the tag. |
| L5 | HTML transactional email layout | dogear @258c3c4, `templates/notifications/email/base.html`, `_button.html` | **Adapt (pattern)** | Table layout with inline styles, a hidden preheader, a bulletproof button and a plain-text part for every message. Project12 colours, logo and wording; no Dogear CMS copy region, wordmark or preferences footer. |

## AI Coach, BYOK (issue #5)

Audited 2026-12-17. Mostrava = `bsmaha/tutorial-studio` @ee7244e; HashCP @9949c58. No source repository was changed.

| # | Area | Source | Decision | What was taken / why |
|---|---|---|---|---|
| 16 | Provider key that never prints | tutorial-studio @ee7244e, `providers/ai/credentials.py` (`Secret`) | **Adapt** | `coach/vault.Secret`: `repr`/`str` are `Secret(****)`; the value is read only by `reveal()` at the request. |
| 17 | Key encrypted at rest, bound to its owner | tutorial-studio @ee7244e, `shared/vault.py` (AES-256-GCM with associated data) | **Adapt (simplified)** | `coach/vault.py`: AES-GCM, AAD `project12/coach-key/v1/user:<id>`, secret only in the env file (`P12_COACH_SECRET`). Mostrava's X25519 sealing exists because a separate runner decrypts; here the web process makes the call, so a key pair would separate nothing. |
| 18 | Stdlib JSON transport, injectable for tests | tutorial-studio @ee7244e, `providers/ai/transport.py` | **Adapt** | `coach/provider.Transport`: urllib only, no SDK dependency; tests swap in a fake, so no network in CI. |
| 19 | OpenAI-compatible request with json_schema structured output | tutorial-studio @ee7244e, `providers/ai/adapters/openai_compat.py`, `catalog.json` (`max_completion_tokens`) | **Adapt** | `coach/provider.body`: strict schema, `store: false`. Parameters checked against the official openai-python 3.72.0 package. |
| 20 | Provider failure classified by documented error code, message never shown | tutorial-studio @ee7244e, `providers/ai/errors.py`, `diagnostics.py` (`_CODE_CATEGORY`) | **Adapt (subset)** | `coach/provider.classify`: key / quota / busy / model / timeout / unreachable → plain-language messages. One attempt, no retries (a retry could bill the member twice). Mostrava's usage ledger and multi-provider routing dropped: the member pays their provider directly. |
| 21 | Rate limits on key save, key check and questions | hashcp @9949c58 pattern, already in `core/ratelimit.py` | **Reuse** | 10 key actions / 15 min; 6 questions / 10 min and 30 / day. |
| 22 | AI proposes, deterministic code applies; member approves | tutorial-studio CLAUDE.md rule; Project12's own `adjust.decide`, `planner.shorten/postpone` | **Reuse (rule + services)** | `coach/proposals.py` validates against the app's own services and applies only on the member's click; shared with the MCP route (#6). |


## AI apps over MCP (issue #6)

Audited 2026-12-17. Dogear = `bsmaha/dogear` (owner's project; local checkout, read only). No source repository was changed.

| # | Area | Source | Decision | What was taken / why |
|---|---|---|---|---|
| M1 | OAuth 2.1 server | django-oauth-toolkit 3.4.2 (BSD-2-Clause; pulls oauthlib BSD-3-Clause, jwcrypto LGPL-3.0-or-later used unmodified as an installed library) as configured in Dogear `config/settings/studio.py` | **Reuse (dependency + settings)** | Same PKCE/rotation/RFC 9700 settings; Project12 scopes. No Dogear scopes. |
| M2 | Audience binding and allowlisted registration | Dogear `studio/ai/oauth.py` (`StudioValidator`, `AllowlistedDCRPermission`, `flagged`) | **Adapt** | `connector/oauth.py`. Dropped Studio permission, MFA, audit and Studio templates; added verified/onboarded checks and per-scope opt-in on consent. |
| M3 | Stateless MCP transport | Dogear `studio/ai/mcp.py` | **Adapt** | `connector/mcp.py`: same version and header rules and error shapes; Project12 tool descriptions and bounds text; 64 KB cap. No approval-confirmation flow (drafts only). |
| M4 | Client registration command | Dogear `studio/management/commands/mcp_client.py` | **Adapt** | Same behaviour, Project12 wording. |
| M5 | Test helpers | Dogear `studio/tests/test_mcp.py` (PKCE, consent, redeem, rpc) | **Adapt** | `tests/test_mcp.py`; Project12 tests only. |
| — | Studio tools, staff permissions, AIApproval workflow, feature-flag/config services | Dogear | **Not reused** | Dogear-specific; Project12 has its own proposal flow (#5). |

## Not reused, and why

- **Dogear nginx config** (`deploy/nginx`): The chosen hosting approach uses an existing Apache reverse proxy; no second web server is required.
- **Dogear Wagtail/CMS, PostHog, Sentry wrappers**: not needed for personal testing.
- **HashCP licensing/sync code**: unrelated domain and proprietary.
- **Aaron Field Pricing, Hangry**: not accessible in this session; not audited.
- **4DM, emotional_biochemistry**: creative/research repositories with no shared infrastructure.

## Pre-release license audit (integration candidate, 2026-12-17)

Checked against installed package metadata and files in the tree, not from memory. Project12's own code is PolyForm Noncommercial 1.0.0 (`LICENSE`, with the Required Notice). Nothing below is relicensed by it; each component keeps its own terms.

**Runtime Python** (`requirements.txt` and transitive, versions as pinned):
- Django 5.2.20, asgiref, sqlparse, idna, pycparser, oauthlib 4.0.1, django-anymail 14.0: BSD-3-Clause.
- django-oauth-toolkit 3.4.2: BSD-2-Clause.
- whitenoise, gunicorn, urllib3, charset-normalizer: MIT. cffi: MIT-0.
- Pillow 13.0.0: MIT-CMU (tests only: draws the made-up progress photos, #31).
- requests, tzdata: Apache-2.0. cryptography, packaging: Apache-2.0 OR BSD. typing_extensions: PSF-2.0.
- certifi: MPL-2.0. Used unmodified; its CA file is not changed.
- psycopg 3.2.13 and jwcrypto 1.6.4: LGPL-3.0-only and LGPL-3.0-or-later. Used as unmodified, separately installed libraries from PyPI, imported at runtime and never vendored or changed. That leaves Project12's own license unaffected; whoever redistributes a bundle must keep the libraries replaceable and ship their notices. The `psycopg[binary]` wheel bundles libpq (PostgreSQL License) and OpenSSL (Apache-2.0); their notices travel inside the wheel.

**Development only** (not deployed): pytest (MIT), pytest-django (BSD), ruff (MIT), playwright (Apache-2.0).

**Android companion:** AndroidX activity, lifecycle and Health Connect client, plus Kotlin stdlib and test: Apache-2.0. `org.json` (tests only): Public Domain.

**Fonts:** Atkinson Hyperlegible Next and Mono (SIL OFL 1.1). Licence texts ship next to the files (`static/project12/fonts/OFL-*.txt`); the fonts are not renamed or sold separately.

**Code patterns from the owner's projects:** Mostrava (`bsmaha/tutorial-studio`), Dogear and FleetLeaks. The owner's own work, adapted per the rows above; no client code, credentials or private data. **Third-party media:** the exercise video list links to YouTube only; nothing is embedded until a member presses play, and no video is copied or hosted.

**Open items, owner decision:**
- (1) Confirm the owner holds the rights to the reused Mostrava, Dogear and FleetLeaks patterns for relicensing under PolyForm NC. They are the owner's repositories, but confirm none contains client-owned code.
- (2) No NOTICE file is required by the Apache-2.0 components used unmodified as dependencies; add one only if any is vendored later.
