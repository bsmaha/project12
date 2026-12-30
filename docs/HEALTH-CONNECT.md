# Android Health Connect companion

A small companion, not a fitness app. It does two things, each only if the member chooses it and allows it in Health Connect:

- **In:** copy chosen health data from Health Connect to the member's Project12 account, shown under *Profile → Health Connect* and *Progress → Recovery*.
- **Out:** add the member's own Project12 workouts to Health Connect, so Samsung Health and other apps they allow can see them.

The website works fully without it. Issue #20 turned the first version (#4, #19: sleep and resting heart rate, read only, manual sync) into this two-way companion.

## What is exchanged

| Category | Health Connect type and permission | Sent to Project12 | Notes |
|---|---|---|---|
| Sleep | `SleepSessionRecord`, `READ_SLEEP` | start, end, source | Counted on the wake-up date |
| Resting heart rate | `RestingHeartRateRecord`, `READ_RESTING_HEART_RATE` | time, bpm, source | |
| Heart rate variability | `HeartRateVariabilityRmssdRecord`, `READ_HEART_RATE_VARIABILITY` | time, RMSSD ms, source | RMSSD is the only HRV record Health Connect has, so methods are never mixed. Shown only if a tracker actually writes it. |
| Body weight | `WeightRecord`, `READ_WEIGHT` | time, kg, source | Shown in kg. No targets or calorie advice anywhere. |
| Daily steps | `StepsRecord`, `READ_STEPS` | daily total, apps aggregated | Health Connect's own `aggregateGroupByPeriod` per local day, which removes overlaps between apps. Never summed by Project12. |
| Daily heart rate | `HeartRateRecord`, `READ_HEART_RATE` | daily average, lowest, highest | Aggregate only, never raw beat-by-beat samples |
| Other workouts | `ExerciseSessionRecord`, `READ_EXERCISE` | type, start, end, source | No title, notes or route (no route permission is requested). Project12's own workouts are filtered out on the phone **and** refused by the server. |
| **Write:** Project12 workouts | `ExerciseSessionRecord`, `WRITE_EXERCISE` | — | Start, end, type (`CALISTHENICS` for strength days, `STRETCHING` for mobility days), title "Project12 · <session>". |
| Background sync | `READ_HEALTH_DATA_IN_BACKGROUND` | — | Only if the member turns background sync on |

- **Not requested:** history before the first grant (`READ_HEALTH_DATA_HISTORY`), medical records, routes, nutrition, hydration, blood pressure, SpO₂ or any other type.
- **Nutrition and hydration:** Health Connect has `NutritionRecord` (energy, macronutrients and ~30 nutrients per meal) and `HydrationRecord` (volume). They are deliberately not read. If a real use case appears, the light option is to show *daily totals already logged in another app* (through `aggregate`), not to build a food diary. That would be a new category with its own consent, off by default.
- **APK permissions:** the built APK also carries `INTERNET` and three install-time permissions that WorkManager adds for background sync: `WAKE_LOCK`, `ACCESS_NETWORK_STATE` and `RECEIVE_BOOT_COMPLETED`. None of these prompts the user. WorkManager's `FOREGROUND_SERVICE` is removed in the manifest because the app runs no foreground work.

## Choices: two switches per category
- **On the website:** *Profile → Health Connect → What to exchange* has three groups of checkboxes: copy each category, add Project12 workouts, and which categories an AI may see as daily summaries. The companion shows the same read and write checkboxes and saves them to the website. AI sharing can only be changed on the website.
- **On the phone:** Health Connect's own permission for each category. *Save choices and allow access* asks only for the permissions of the ticked categories.
- **Both must be on.**
  - Chosen but not allowed: that category is skipped, the others still sync, and the app says which ones are missing.
  - Allowed but not chosen: nothing is read, and the server would refuse it anyway.
  - No tracker data for a category: nothing is sent and the website shows "–", never zero.
- **Defaults:** sleep and resting heart rate start on, as before. Everything added in #20 starts off, including writing.
- **Turning a category off** stops new data. What was copied stays until the member deletes it.

## How writing works (no duplicates, no surprises)
- **What the website lists.** The website lists every Project12 workout that should be in Health Connect, over the last 400 days:
  - Completed or partial sessions where at least one set was actually done.
  - Start is when the session started. End is when the last set was logged. A session closed hours later, or a stop with nothing done, never stretches or invents a workout.
  - Planned and skipped sessions are never written.
  - No calories, heart rate, repetitions or segments are invented. Project12 logs only when each set *ended* (a start exists only for timed holds), so exercise segments would need made-up start times. Session-level records are written. Health Connect does accept `EXERCISE_SEGMENT_TYPE_PULL_UP` and `PLANK` inside a calisthenics session (checked against the client library), so segments can follow if Project12 starts recording set start times.
- **Ids.** Each workout has a random `client_record_id` (`p12w-…`). It is stored on the server, stable for that workout and different for every account. Each workout also has a `version` that rises on any change, including a deletion.
- **What the phone writes.** It upserts with `Metadata.activelyRecorded(device, clientRecordId, version)`. Health Connect updates the existing record for the same `clientRecordId` and keeps the higher version, so a retry or a second sync never creates a duplicate.
  - The phone remembers, **per account** (an opaque account id from pairing), the version it wrote. It writes only newer versions.
  - Two accounts on one shared phone never touch each other's records.
  - A failed write is not remembered, so the next sync retries it. The read half of that sync still counts.
- **Deleted on the phone.** A workout the member deletes in Samsung Health or Health Connect is **not re-created**, because its version hasn't changed. It comes back only if the workout is edited in Project12 afterwards, which is a new version.
- **Changed or deleted in Project12.** For example the session is re-titled, or it no longer qualifies. That gives a new version: the record is updated, or deleted by `clientRecordId`. Only records this app wrote can match.
- **Removing them.** *Remove Project12 workouts from Health Connect* deletes the **current account's** Project12 workouts and forgets that account's written versions:
  - It deletes by `clientRecordId` only: the ids this phone wrote for the account plus every id the website ever issued to it (`ids` in the outbox, sent even when writing is off), so a reinstall loses nothing.
  - Workouts written for another account the phone was paired to before have other ids and are left alone, and it never deletes by time range, so other apps' workouts are never touched.
- **Copies by other apps.** If another app (for example Samsung Health) saves its own copy of a workout Project12 wrote, that copy is not counted again as an "other workout": it overlaps a Project12 session that was written.
  - It also turns writing off on the website.
- **Disconnecting or deleting the account** cuts the server off at once: the token stops working. It cannot reach records already in Health Connect, because those live on the phone. They stay until the member removes them in the app or in Health Connect. Uninstalling may or may not remove them, depending on the Health Connect version. The privacy notice and the in-app rationale say this.
- **Never read back.** Records written by this package are excluded when reading other workouts. They are also refused by the server.
- **How they appear in Samsung Health** depends on Samsung Health's own Health Connect permissions and how it imports exercise. Check this on the device; it is not promised.

## When it syncs
- **Sync now:** as before.
- **When the app opens:** on by default. This is not background access.
- **In the background:** off by default. When turned on, it runs a WorkManager job every 6 hours with network. Reading in the background needs Health Connect's background-read feature and permission. Where either is missing, the background job only writes workouts and reading waits for the next time the app is opened.
- **Every sync:**
  - Permissions are checked first.
  - Each category is read one at a time, from its own position minus a 2-day overlap, never more than 30 days back. A category's position moves only when it was read and every record of it was accepted. So a category turned on or allowed later gets its full 30 days, and a category whose read failed, or with a rejected record, is read again next time, while the others still sync.
  - Pairing, choices, syncs (on screen and in the background), removal and disconnect run one at a time.
- **Pairing:** the website address, the token and the account are saved together, and only after pairing succeeds. A failed attempt with another address leaves the phone connected to its current website, so a token is only ever sent to the website that issued it. Positions and written versions are kept per website and account.
- **Removing workouts offline:** writing stops on the phone before anything is deleted, and stays stopped until the website confirms it is off (told at the next sync), or until the member turns it on again in the app.
  - Steps and heart rate are re-aggregated for whole local days, so a day's total is replaced, not added to.
  - The last result is shown in the app.
- **Not yet handled:** deletion of *read* records in Health Connect (`getChanges`). A record deleted on the phone after it was copied stays on the website until the member deletes the copied data.

## Where it shows
- **Profile → Health Connect:**
  - choices, phones, a 14-day table (sleep, resting HR, and a line per day with HRV, steps, weight, heart rate and other workouts);
  - delete copied data.
- **Progress → Recovery:**
  - charts on one 14-day axis: sleep, resting heart rate, and HRV, weight and steps (each shown only when there is data), then training;
  - the table adds the day's other data.
  - Shown side by side only, with no correlation claims.
- **Sources:** sleep, resting heart rate, HRV and weight each come from one source per window: the app with the most records, never added together. Other workouts recorded by two apps (overlapping by more than half) count once, also when the copies start either side of midnight.
- **AI** (BYOK coach and the MCP `get_recovery_summary`):
  - daily summaries of only the categories ticked for AI, and only while the coach's own Health Connect sharing is on;
  - units are given, with no record ids or raw readings;
  - the note says recovery data never justifies harder training and is not a basis for weight or diet advice.
- **The training engine** reads none of this. `tests/test_health_two_way.py::test_health_data_never_changes_training` checks it.

## Official requirements (developer.android.com Health Connect guides; types and permissions checked against `connect-client` 1.1.0 itself)
- **Devices:** Health Connect needs **Android 9 (API 28) or newer** with Google Play services; the app uses `minSdk 28`. Health Connect is built in from **Android 14**; on 13 and lower it is installed from Play. The app checks `getSdkStatus` and declares a `<queries>` entry for `com.google.android.apps.healthdata`.
- **Build:** `connect-client` 1.1.0+ needs **compileSdk 36** and **AGP 8.9.1+**.
- **Manifest:** it declares each permission above, plus the privacy-rationale activity (`ACTION_SHOW_PERMISSIONS_RATIONALE` through Android 13, and the `VIEW_PERMISSION_USAGE` alias from Android 14). The rationale text must match the Play Console privacy policy.
- **Reading:** `readRecords` follows every `pageToken` (it can be `""` on the last page). Aggregates use `aggregateGroupByPeriod` with `Period.ofDays(1)` over local times.
- **Writing:** `insertRecords` with `clientRecordId` and `clientRecordVersion` upserts. `deleteRecords(type, recordIds, clientRecordIds)` deletes only this app's records. `ExerciseSessionRecord` rejects segments incompatible with its type, which was checked for calisthenics and strength training.
- **Distribution:** Play needs the Health apps declaration listing these types. This build is a **debug sideload for personal testing, not a Play release**.

## Layout and tests
- **`android/core`:** platform-free Kotlin. It holds the payload, the API client (HTTPS only except loopback; it never follows redirects) and the two-way sync engine. Run `gradle -p android/core test`. **17 tests**, with a fake server and an in-memory Health Connect that applies Health Connect's keep-the-higher-version rule. They cover:
  - pairing and batching, a failed batch that keeps the sync mark, revoked tokens and offline disconnect;
  - units of the new types;
  - only categories that are both chosen and allowed being read, with the rest reported;
  - written once per version, with deletions following;
  - a record deleted on the phone not being re-created until it changes;
  - a failed write being retried while the read half still counts;
  - nothing written without the choice or the permission;
  - two accounts on one phone;
  - an older pairing learning its account;
  - removal clearing only own records and turning writing off.
- **`android/app`:** the Health Connect reader and writer, the screen, the rationale and the background worker. Built with `gradle :app:assembleDebug`. `lintDebug` reports 0 errors; the warnings left are style (KTX `edit`, `commit` kept on purpose for written versions, the backup attribute for API 28–30, and a newer WorkManager).
- **Server:** `health/` and `tests/test_health.py` (12 tests) plus `tests/test_health_two_way.py` (11 tests). They cover:
  - categories that start off and follow the choice; a device that can't change AI sharing; unknown kinds refused;
  - units kept and daily totals updated in place; invalid values refused;
  - own workouts refused and duplicates shown once;
  - AI seeing only chosen summaries; export with unit and detail;
  - writing only real sessions with real times and no notes;
  - stable ids and rising versions, including deletion;
  - a stop with nothing done not being a workout;
  - per-account ids;
  - training unchanged.

## Physical Samsung test (owner)
Use your own data; keep no screenshots of health data in the repo. Nothing here has been run on a phone yet.
1. **Install** the release APK. It is signed with the Project12 release key, so uninstall the debug test build (0.1.0–0.2.1) first and connect again with a new code (`android/release/README.md`). Note the Android, One UI and Health Connect versions.
2. **Sources:** in Health Connect → Data and access, note which apps write sleep, resting HR, HRV, weight, steps, heart rate and exercise. Note in particular whether Helio/Zepp writes directly or only through Samsung Health. **Which fields Helio/Zepp exposes is not confirmed until this step.**
3. **Choices:** on the website, *Profile → Health Connect → What to exchange*, tick everything you want, including *My Project12 workouts*, and Save. In the app, check that the same boxes are ticked. Tap *Save choices and allow access* and allow only some of them.
4. **Sync now.** The app should name the categories still not allowed. On the website, compare the 14-day table and *Recovery* charts with Health Connect: dates, units (kg, ms, bpm, steps), sources, and "–" (not 0) where there's nothing.
5. **Duplicates:** if both Zepp and Samsung Health report the same night, run or step count, the website must show it once. Check one day's step total against Samsung Health.
6. **Workouts out:** do or log a short Project12 workout, then Sync.
   - Health Connect → Data and access → Exercise should show "Project12 · …" with the real start and end.
   - Check whether and how Samsung Health shows it.
   - Sync again: there should be no second copy.
   - Rename or change that workout on the website if possible and Sync: the same record should be updated.
7. **Delete on the phone:** delete that workout in Health Connect, then Sync. It must not come back.
8. **Revoke** one read permission in Health Connect and Sync. That category is skipped and the others still sync. Revoke the write permission: the app asks for it, and nothing is written.
9. **Background:** turn on *In the background*. Allow background access if offered, or note that it isn't offered on this phone. Leave it for 6+ hours and check *Last sync*.
10. **Remove:** tap *Remove Project12 workouts from Health Connect*.
    - Only Project12's workouts go; Samsung/Zepp workouts stay.
    - "My Project12 workouts" is now unticked on the website.
11. **Disconnect** on the website, then Sync on the phone: the phone should say it is no longer accepted. Delete the copied data on the website. Report the results, including anything confusing on the screen.
