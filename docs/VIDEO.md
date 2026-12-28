# Exercise video management
MVP: Django Admin supports manually supplied YouTube IDs/URLs and optional YouTube Data API search (server-side key, quota-aware, cache metadata according to API terms). Search per exercise and equipment variant; queue 5–10 candidates, preview, approve, reject permanently by video ID for that exercise, rank approved backups, promote next approved available video. Never publish raw search results. Verify embeddability and availability periodically; if none approved show written instructions. Use official embed, no downloading third-party videos, privacy-conscious click-to-load. Store source, ID/URL, review state, reviewer/date, technique notes, language, rank and availability. Support owned/licensed MP4 as alternative provider. User can report unsuitable video; admin decides global replacement. AI video pilot: incline pushup, row, squat; consistent instructor, camera, equipment, controlled motion, no music; review anatomy and technique before publishing. Verify generation limits and usage rights; do not block MVP on AI.

## Who checks the videos (owner's decision, 2026-12-28)

The owner does not approve videos one by one. Claude picks the set in `training/exercise_videos.json` (`"publish": true`), and the owner shows the whole set with one command, `deploy/manage.sh publish_videos`.

- **Nobody has watched these videos and no professional has checked them.** In Admin their *Reviewed by* says "Claude (not watched by a person)" and *Reviewed at* is empty. Don't describe them as reviewed.
- The written steps stay available next to every video, and are the reference when the two differ.
- **Report video** and **Different video** are the safety net. An admin can reject a video at any time, and `publish_videos` never brings a rejected one back or changes one that an admin approved.
- Raw search results are still never shown: `search_videos` only adds candidates.
