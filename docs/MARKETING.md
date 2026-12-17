# Project12 — community launch and outreach
Research and working plan · 2026-12-16 (ET)

## Strategy

Project12 is a free, public-source, mobile-first training project built for a real journey: its founder, age 46, is rebuilding from zero pull-ups toward twelve. Short 10–20 minute sessions, adaptable scheduling, honest workout records and sustainable strength matter more than a before/after physique. Men 45+ are the initial audience; anyone can use it.

The story is stronger than “another AI fitness app.” Lead with the journey and practical problem. AI and Health Connect are optional enhancements, not the product's reason to exist. Treat the 10-pull-up six-month milestone and 12 by end of 2027 as a personal aspiration, not a guaranteed outcome. No medical/rehabilitation claims or invented results. Only say integrations are available after deployment and real checks. Confirm and publish a suitable software license before calling the repository open source or listing on open-source directories (README currently says license pending; no root LICENSE found). Core training is free; optional BYOK provider charges are separate. Donations/sponsorship must remain voluntary and transparent.

## Priority outreach shortlist

Rules checked using publicly accessible pages on the research date; verify them again before publishing. A good audience fit is not permission to advertise. Post as Bohdan, explicitly disclose that he built Project12, use one relevant post, respond to genuine discussion, and never disguise promotions, cross-post identical pitches or solicit unsolicited DMs.

| Channel | Why / timing | Permission and angle |
| --- | --- | --- |
| [r/SideProject](https://www.reddit.com/r/SideProject/) | **First external launch**: maker-friendly; examples of free fitness apps appear here. Technical feedback and initial beta users rather than guaranteed target customers. | Share the live usable web app with a screenshot, founder story, and invitation for feedback; check current sub rules/flair. Reference: [example fitness project discussion](https://www.reddit.com/r/SideProject/comments/1sqygtu/i_built_a_free_fitness_app_while_working_full_time/). |
| Personal Facebook, and Facebook groups [Calisthenics and Body Weight Training](https://www.facebook.com/groups/777012759566028/) and [Calisthenics](https://www.facebook.com/groups/245617983359914/) | **Actual users**, not just developers. Founder photos and progress are a natural format. Also search for local/general groups for men 40+, home workouts and beginner fitness. | Group listings found via [Hive Index](https://thehiveindex.com/topics/calisthenics/platform/facebook/); private posting rules not verified. Ask admins for permission before a Project12 link; otherwise participate normally, without promoting. |
| [r/fitness40plus](https://www.reddit.com/r/fitness40plus/) | Extremely relevant audience; **community listening, not a launch channel**. | [Moderator policy](https://www.reddit.com/r/fitness40plus/comments/1txzq0o/no_spam_selfpromotion_or_client_solicitation_and/) explicitly forbids marketing and app promotion, including disguised posts. Do not market Project12 or contact members there. Participate as a fellow trainee without product promotion, following rules. |
| [r/bodyweightfitness](https://www.reddit.com/r/bodyweightfitness/) | Very relevant, but **permission-first, low priority for launch**. | [Rules](https://www.reddit.com/r/bodyweightfitness/wiki/rules/) conditionally allow totally free apps, prohibit AI-generated posts/routines and monetization, and require genuine sustained community participation. Because Project12 has optional AI requiring provider charges and may accept donations, do not assume eligibility. Ask moderators openly about the entire product before any promotional post; if not approved, no link. Do not post an injury question, AI-generated post, survey or premature progress claim. Their main progress posts require at least three months of actual progress. |
| [r/opensource](https://www.reddit.com/r/opensource/) | After a real license, usable install documentation, and clean public repo; useful for feedback/contributors. | Prefer the [weekly project showcase](https://www.reddit.com/r/opensource/comments/1xu9dar/adjustment_new_project_showcase_recurring_thread/); follow current thread rules. Describe architecture, contribution needs and source. Not a primary fitness audience. |
| [Hacker News — Show HN](https://news.ycombinator.com/showhn.html) | Strong technical story: a developer rebuilt his own training workflow; Django, mobile/offline logging, safe AI approvals. | Wait until people can actually try it (public exercise/plan demo or non-sensitive sample session ideally without signup). HN disallows landing-page-only launches and vote solicitation; founder should be available to discuss. A personal build story is more compelling than a feature dump. |
| [Product Hunt](https://www.producthunt.com/) | Launch later, once screenshots, stable signup/demo, user testing and founder availability are ready; developer audience and discovery. | Free products can launch subject to [guidelines](https://help.producthunt.com/en/articles/17734306-1-how-product-hunt-works); invite authentic feedback, not votes or mass messages ([promotion guidance](https://help.producthunt.com/en/articles/17734384-5-how-to-promote-your-launch-and-what-to-avoid)). One polished launch, not repetitive feature launches. |
| [r/droidappshowcase](https://www.reddit.com/r/droidappshowcase/) | Android/Health Connect audience after the companion is usable and has installation instructions; share what it reads and how users control data. | [r/androidapps moderators](https://www.reddit.com/r/androidapps/comments/1tphf6p/randroidapps_mod_update_quality_over_quantity/) redirected app self-promotion to this sister community; don't post it in r/androidapps. Use appropriate flair and check showcase rules. APK compilation alone is not enough. |
| [r/amazfit](https://www.reddit.com/r/amazfit/), other wearable communities | Later after actual Helio/Zepp/Samsung Health Connect verification, and when a practical syncing guide exists. | Rules were not accessible during research; no promotion without moderator approval. Contribute accurate interoperability findings, don't claim brand affiliation or universal wearable support. |
| YouTube Shorts, Instagram, Facebook, LinkedIn (existing audiences) | **Best ongoing organic story**: a real short training diary and lessons, progress checkpoints, backyard setup, and app improvements. A low-effort 15–45 second real clip or photo can be repurposed. | Avoid exaggerated transformations, AI-generated movement demonstrations presented as real, health advice, and claims of achieved reps before they happen. Share public app link sparingly; use captions and accessibility. |

Additional candidate after a real license: [GitHub Topics](https://github.com/topics) (calisthenics, workout-tracker, django, health-connect), clean README screenshot/run instructions, contribution guidance and release notes. Consider relevant Indie Hackers/community Slack/Discord showcase channels when already active there and explicit permission is confirmed; rules unavailable during this research. No paid ads initially.

## Practical launch sequence

- [ ] Before announcement: website live after owner approval, mobile signup/email, workout/partial/resume, privacy/export/delete, videos and safety copy reviewed; public pages accurate, contact working, SEO and consented analytics configured (issue #7). Hide unavailable features; mark early beta. Provide a public preview with synthetic screens; never display members' data.
- [ ] First wave: personal LinkedIn/Facebook and a tailored r/SideProject post once site is usable and founder can respond. A well-disclosed beta invitation is enough; no spam blitz. If not live, announce that it is being built, not that it is ready.
- [ ] Trip: do not schedule a high-engagement Product Hunt/HN launch while founder is unavailable. Prepare launch materials and get group permissions; let people try beta if released safely. Founder intends to begin workouts Monday Dec 28 after returning, if ready.
- [ ] Weeks 1–4: one personal progress update per week on own channels, with real observations and improvements; avoid posting repeated promotions in other communities. Publish useful, non-medical guide to the backyard station and short-session routine with equipment alternatives and honest timing. Invite technical feedback.
- [ ] After first real Android/wearable test: publish device-specific troubleshooting/setup guide (only tested combinations); post appropriately in Android showcase communities.
- [ ] January/after useful personal data: choose one launch day for Show HN or Product Hunt, when founder can answer. Only highlight working AI features and never suggest a ChatGPT subscription includes API usage.
- [ ] At real milestones: update the public story voluntarily, with only data founder chooses to make public. A three-month reflection is a good opportunity to share authentic progress in communities that accept it, subject to rules.

## Sample announcements (inspiration, not mass-copy templates)

**Maker community**

> I'm 46. Years ago I reached 10 pull-ups. Today I'm back at zero. I was planning to start exercising again and, being a software developer, somehow ended up building a fitness platform instead. :)
>
> Project12 is my attempt to keep myself accountable: 10–20 minute calisthenics sessions, a plan that fits real life, honest tracking when I don't complete a set, and a longer-term goal of 12 pull-ups. I built it for myself and made the core app free for anyone who wants to use it.
>
> It's early beta and I'd appreciate honest feedback on the experience. [Live website, once verified.]

**Moderator permission message (only when appropriate)**

> Hi — I built a free calisthenics tracking website for my own return to exercise at 46. I want to respect your community rules. Would a disclosed, one-time project introduction with a link be acceptable here? The core training program is free; optional AI uses the member's own provider account and the site may accept voluntary donations. If this isn't appropriate, no problem; I won't post a promotion.

**Show HN title candidate**: Show HN: I built a free calisthenics tracker to go from zero to 12 pull-ups at 46

## Sponsorship and partnerships (later, when there is a credible story)

- Start with equipment brands (pull-up bars, rings, resistance bands), wearable manufacturers, bodyweight fitness educators and healthy-aging communities. Example: approach the maker of the wearable actually used during training after demonstrating real compatibility. No affiliation assumed.
- Ask for a small equipment/testing collaboration, honest product feedback or a sponsorship that supports the free project. Use the public contact form's partnership topic (issue #7); no paid/gated training feature, no unsolicited bulk outreach or private data sales.
- A one-page public media kit later: founder story, verified features/screens, aggregate public reach and voluntary personal progress (no individual health data), audience and partnership principles. Disclose sponsored/affiliate content clearly, maintain independence; do not guarantee endorsements, user volume or health outcomes.
- Prioritize a few relevant, individually researched contacts after real usage over mass pitches.

## Minimal measurement

- Use public consented GA4/GTM for anonymous campaign source and landing-page/CTA counts (issue #7). Example UTM: `?utm_source=reddit&utm_medium=community&utm_campaign=beta_launch`, no user identifiers or device/health info. No tags in login, workout, account, contact-form inputs or private app content. Do not link private training completion to marketing identities.
- Record date, channel, URL, permission/rule check, post link, public response counts, anonymous consented public traffic, feedback themes, and next actions in a lightweight table. Optional aggregate account totals only from first-party admin if appropriate; not third-party tracking.
- Goal for first month: useful feedback and consistency, not a vanity number. A small number of real users and fixes is more valuable than a burst of signups. No made-up analytics/market size/traffic predictions.
- No publishing, outreach, posting or signup to external services is authorized by this research document. Owner decides timing and final copy.
