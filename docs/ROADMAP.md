# Delivery roadmap
## Phase 1 — usable web MVP
Public home and mobile Today/Plan/Progress/Profile, exercise cards, timers, partial/missed states; Django accounts, profile/equipment, plan versioning, starter content, session logging, timers, rescheduling, history, export/import, email, admin, PWA and deployment. Ship vertical slice first: signup -> plan -> Today -> partial set -> finish -> history -> export. Then reminders, import, public guide and polish. 
Acceptance: two isolated accounts; verified/reset email; timezone-aware opt-in reminders without duplicates; one-tap complete and 5/6 partial; zero vs unlogged; skipped set; resume after reload; timed hold; substitution; missed day shifts with rest intact; pain pause; immutable history after plan revision; export/import preview and validation; responsive Samsung browser; backup/restore and security tests. Owner tests real daily workflow. No launch until reviewed starter exercises and safety copy, privacy notice and account deletion work.
## Complete deterministic training engine (core product)
[Issue #12](https://github.com/bsmaha/project12/issues/12): implement all five executable training stages, adaptive baseline/goal/equipment/time/frequency-aware personalization, criteria-based progression, regression and maintenance, coherent comparable performance evidence, safe rescheduling and versioned user-approved plan changes. Core works without AI or wearable data. Draft later-stage content is tested but must pass prescription/safety review before activation. Stage 1 beta remains independently usable. Prioritize complete engine over optional additional AI features.
## Public beta launch readiness
Public-page SEO, social sharing, optional consent-based GTM/GA4 (anonymous public marketing pages only), Search Console and contact/sponsorship inquiries. [Checklist #7](https://github.com/bsmaha/project12/issues/7). Keep all private account/workout/health pages free of analytics. Each installation configures its own live services.
## Phase 2
Android companion, Health Connect consent and sync, provenance-aware recovery views. Verify data compatibility across supported Health Connect sources. 
## Phase 3 — optional AI coaching (two independent connection paths)
Both paths share a bounded, consent-controlled coaching context and the existing deterministic plan proposal, preview and approval workflow. Regular training remains free and fully usable without AI.
- **3A: In-site AI Coach (BYOK)** — member-provided API key; start with OpenAI, reuse Mostrava's BYOK implementation first and HashCP second. Manual questions and weekly reviews based on goals, workout records and, with separate consent, source-aware sleep/resting-heart-rate summaries. [Implementation checklist #5](https://github.com/bsmaha/project12/issues/5).
- **3B: External AI via MCP / ChatGPT connector** — reuse Dogear Studio's authenticated, permission-scoped MCP/connector patterns; member authorizes their preferred compatible AI client to read bounded coaching context and submit draft adjustments. No BYOK needed for this route. [Implementation checklist #6](https://github.com/bsmaha/project12/issues/6).
- Both: optional opt-in, data minimization, revocable access, no automatic medical advice, no AI-driven load increases, no override of pain/illness pauses; user previews and approves validated future changes inside Project12. No automated training writes or public deployment until reviewed. Start with independent PRs after the web and Health Connect RC work; neither blocks Phase 1 launch or personal testing.
## Later
Richer training library, additional providers or supported MCP clients and recovery/workout correlation views based on personal testing; expand only as useful.
## Future commercial option — Project12 for Coaches (2026-12-28)

**Owner direction: record the idea only. Do not start implementation, open a development workstream, change pricing on the public site, or deploy anything without a later decision.** First finish the free custom-program import and community program library, use the product personally, and validate demand with independent fitness coaches.

### Business model

- Project12 Personal remains free, with optional personal fitness and wellness features.
- One paid offering: **Project12 for Coaches**. No Studio tier, multi-coach organization product, or complicated pricing matrix. Independent coaches each have their own subscription.
- Proposed initial price: **USD $29/month per coach, plus $1/month per active paying subscriber** if paid client access is enabled. Free clients incur no $1 fee; any capacity limits remain an open decision. No percentage commission on client revenue.
- Offer monthly and annual platform billing (one product, not different feature tiers). Proposed annual price: $290/year, equivalent to two months free versus $29/month; final annual amount to be validated. Subscriber fees remain billed monthly in either case.
- Founding-coach launch promotion: first 100 eligible coaches receive 50% off the platform subscription for their first 12 months, whether they select monthly or annual billing. Proposed application: $14.50/month for 12 months or $145 for the first year, then the regular price ($29/month or proposed $290/year). The $1 per active paying subscriber fee is not discounted (proposed clarification). Before launch, specify eligibility, one promotion per coach, cancellation/rejoining rules, how the 100 places are allocated reliably, and clear renewal-price disclosures. No promotion is active until the owner authorizes launch.
- Each coach sets their own customer prices and chooses whether to offer free or paid access. The coach connects their own Stripe account, receives customer payments directly, and manages their customer subscriptions, refunds and payment processing fees. Project12 separately invoices the coach for its platform fee and verified paying subscriber count.
- Example: 100 paying clients at $49/month generate $4,900 gross client revenue; Project12 bills $129/month ($29 + $100), leaving $4,771 before processing fees and other expenses. The platform bill stays $129 if the coach charges $99 instead. Illustrative only, not a forecast.

### Product concept

- Public "For Fitness Coaches" page with signup and a coach-specific branded workspace at an available subdomain (e.g. sarahfitness.project12.hashcp.com; final domain convention TBD).
- Each coach configures their branding and distributes their link to clients. Create, import, manage and assign specialized programs, including stages, progression rules, custom exercises and optional videos; use the same validated program format and calendar engine as the personal app.
- Client roster, program enrollment, progress dashboard, optional nutrition/wellness modules, and coach feedback. Clients keep control over their sensitive information and what they share.
- One shared application with isolated coach workspaces, not a separate installation or fork per coach. Keep personal/community programs private by default; publishing or sharing is an explicit action and doesn't expose member data.

### Before any build

- Validate willingness to pay and workflows with about five independent coaches; assess competitors and support/hosting costs. Revenue examples are hypotheses, not evidence of demand.
- Design strict tenant isolation, reserved/unique subdomains and safe routing, coach/client roles, scoped and revocable client consent, export/deletion and offboarding. Do not expose photos, screenings, wearable data, or other sensitive records to coaches or AI without appropriate separate authorization.
- Decide how to verify and reconcile active paying subscribers (unique customers, trials, cancellations, failed payments, refunds, billing-period counting and disconnected Stripe accounts), and prevent duplicate billing or cross-tenant leakage. Verify payment architecture and relevant obligations before implementation; do not collect card data ourselves.
- Define program safety and moderation, coach qualifications/claims, applicable privacy/payment terms, and cancellation/data portability. Keep existing plan-validation and safety constraints; paid access must not bypass them.
- Preserve the current free hosted app and license; any commercial offering is owner-operated or separately authorized under the license. No immediate engineering changes are requested by this document.

## License
Project12 original software is licensed under [PolyForm Noncommercial 1.0.0](../LICENSE). Source-available (not OSI-approved open source); the core hosted app is free to use. Commercial exploitation requires separate permission. Preserve third-party licenses and notices; complete the reuse/asset license provenance review before releasing the integrated branches. Public copy: “Free to use. Public source code. Your data is yours.”
## Open decisions
Exercise video URLs, compatibility testing and later-phase content review. Public repo must not contain personal health information. Keep scope lean; no social feed, payments, native UI duplication or AI API in MVP. No delivery date guarantee.
