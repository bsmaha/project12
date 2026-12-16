# Exercise video search and selection

This implements the search step in [VIDEO.md](VIDEO.md). Every result still needs review in Django Admin before it is shown. The current picks are in `design/data/exercise_videos.json`.

## 1. Build queries (3 per exercise and equipment variant)

Build the queries from catalog fields. Never use free text from the user.

| # | Pattern | Example |
|---|---|---|
| Q1 | `{name} {variant} proper form tutorial` | `incline push up on a bar proper form tutorial` |
| Q2 | `{name} beginner {audience}`, where audience is `over 50` for strength moves and `physical therapist demonstration` for shoulder or core moves | `band external rotation physical therapist demonstration` |
| Q3 | `{synonym} {variant} how to`, using catalog synonyms | `inverted row` / `australian pull up` |

## 2. Search (YouTube Data API `search.list`, server-side key)

`type=video`, `videoEmbeddable=true`, `safeSearch=strict`, `relevanceLanguage=en`, `videoDuration=short` or `medium`, `maxResults=10`. Deduplicate the IDs across Q1–Q3. Every candidate already rejected for that exercise is skipped permanently.

## 3. Hard filters (`videos.list`: `contentDetails`, `status`, `snippet`)

Drop a candidate if any of these is true:
- It cannot be embedded, or `status.privacyStatus` is not `public`.
- It is shorter than 20 seconds or longer than 8 minutes.
- It is a Short, a vertical video under 60 seconds.
- Its title or description contains `challenge`, `routine`, `follow along`, `workout`, `reps a day`, `kipping`, `muscle up` or `jumping`.
- The movement or variant doesn't match, for example a machine-assisted pull-up when the catalog asks for a foot-supported one.

## 4. Score (0–100) and queue the top 5–10

| Points | Signal |
|---|---|
| 30 | Movement and variant match in the title (exact equipment wins: "on a bar") |
| 20 | Credible instructor: PT, DPT, physio, CSCS or coach in the channel, title or description |
| 15 | Beginner, 50+ or "safe" framing |
| 10 | Has a captions track (`contentDetails.caption == true`) |
| 10 | Length between 45 seconds and 4 minutes |
| 10 | Teaches cues: "form", "steps", "mistakes", "how to" |
| 5 | Plain demonstration: no montage, no music-only, no sales pitch |

When the useful part starts later, the reviewer sets `start_seconds` (the embed uses `start=`). The reviewer then approves rank 1 and a backup. If no video is approved, the app shows the written instructions.

## 5. "Different video" (user-facing)

- The player shows the approved queue for the exercise and its equipment variant, in rank order. One tap on **Different video** loads the next video and starts it playing. Past the last video, it wraps back to the first.
- Each tap POSTs to `videos:skip` with the skipped and chosen IDs:
  - The chosen video becomes this user's default for that exercise.
  - Skip counts are shown to admins, and a video skipped often is a candidate for demotion.
- The queue holds approved videos only. To make it deeper, approve more of the queued candidates. Unreviewed search results are never shown.

## 6. Recheck availability

Run a weekly job that checks oEmbed (`https://www.youtube.com/oembed?url=…`) on approved videos. A 401 or 404 marks a video unavailable and promotes the next approved backup.

## First run (2026-12-16)

- Steps 1, 3 and 4 were applied by hand: candidates came from web search, and embeddability was checked through oEmbed. One candidate, a forearm plank tutorial, returned 404 and was dropped.
- The Data API wasn't used, so duration and captions are still unconfirmed for these picks.
- Picks were judged from titles, channels and descriptions. Each queue has 1–3 videos. They are not the result of a full viewing.
