# Android Health Connect companion: proof of concept

A small companion, not a fitness app. With the user's consent it reads **sleep sessions** and **resting heart rate** from Health Connect and copies them to the user's Project12 account. The user can see them under *Your data → Sleep and heart rate*. The website works fully without it.

## What it does and does not do
- **Read only.** Two permissions: `READ_SLEEP` and `READ_RESTING_HEART_RATE`. It never writes to Health Connect. It does not ask for background reads or for history older than 30 days.
- **Manual sync.** Nothing runs in the background. Each tap on *Sync now* reads from the last successful sync, minus a 2-day overlap, and never more than 30 days back. 30 days is also Health Connect's default history limit for a newly granted app. Permissions are checked before every read, because the user can revoke them at any time.
- **Pairing.** A one-time code from the website (see `docs/API.md`). The phone stores the device token in app-private preferences. `allowBackup` is false, and data-extraction rules exclude the preferences from backup and transfer. *PoC gap:* the token is not yet in the Android Keystore.
- **Source, date and deduplication.**
  - Each record keeps its Health Connect id, the package that wrote it (`dataOrigin`), its times with offsets, and Health Connect's `lastModifiedTime`.
  - The server deduplicates on (account, type, record id), and the phone also drops repeats before upload.
  - Sleep counts for the local date the user woke up.
  - When two apps report the same night (for example the tracker's own app and Samsung Health), the overview shows **one** source: the one with the most records of that kind. It never adds the two together, and it lists the other sources.
  - A day without data is shown blank, never as zero.
- **User control.**
  - On the phone: connect, allow, sync, and disconnect (the phone forgets its token and tells the website).
  - On the website: disconnect any phone, and delete all imported records. Deleting does not touch Health Connect on the phone.
  - Account deletion removes everything. The JSON export includes the records.
- **Never changes training.** No planner, adjustment or load code reads this data. `tests/test_health.py` checks that importing data leaves the plan untouched.

## Official requirements (developer.android.com, Health Connect guides, read 2026-12-17)
- **Devices:** Health Connect needs **Android 9 (API 28) or newer** with Google Play services; the SDK itself supports API 26 and up. The app uses `minSdk 28`. Health Connect is not usable in work profiles.
- **Built in vs Play Store:** from **Android 14** Health Connect is part of the system. On **Android 13 and lower** the Health Connect app has to be installed from Play. The app checks `HealthConnectClient.getSdkStatus` and declares a `<queries>` entry for `com.google.android.apps.healthdata`.
- **Build:** `androidx.health.connect:connect-client` 1.1.0 or newer needs **compileSdk 36** and **AGP 8.9.1+**.
- **Manifest:** the app declares the two read permissions, plus a privacy-rationale activity. The activity handles `androidx.health.ACTION_SHOW_PERMISSIONS_RATIONALE` (through Android 13), and an `activity-alias` with `VIEW_PERMISSION_USAGE` / `HEALTH_PERMISSIONS`, guarded by `START_VIEW_PERMISSION_USAGE` (Android 14 and later). The text it shows must match the privacy policy given in the Play Console.
- **Reading:** reads go through `readRecords` and follow every `pageToken`. On the last page `pageToken` can be `""` instead of null. Reads older than 30 days before the first grant need `READ_HEALTH_DATA_HISTORY`, which this app does not request.
- **Distribution:** publishing on Play needs the Health apps declaration in the Play Console, with the same data types. This PoC is for sideloaded personal testing only.

## Layout and tests
- `android/core`: platform-free Kotlin. It holds the payload format, the sync window, the API client (HTTPS only, except loopback in tests; it never follows redirects, so the token is never re-sent elsewhere) and the sync engine. Run `gradle -p android/core test`: 7 tests with an in-memory Health Connect and a fake server on loopback. They cover pairing, batching (1200 records → 500/500/200), deduplication, a failed batch that keeps the sync mark so a retry re-sends, a revoked token that is forgotten, disconnecting while offline, and refusing plain HTTP.
- `android/app`: the thin Android layer: one screen, the rationale activity, the Health Connect reader and the preferences store. It compiles (`gradle :app:assembleDebug`, Android SDK platform 36, build-tools 36.0.0). `lintDebug` reports 0 errors. The 4 warnings left are cosmetic: the default icon, KTX `edit`, and the Kotlin plugin note for AGP 9. On Android 12 and later, data-extraction rules keep the app's preferences, including the token, out of cloud backup and device transfer. It has not yet been run on a device.
- Server: `health/` (models, services, API, web pages) and `tests/test_health.py` (pairing, token scope, idempotent import, rejection, isolation, disconnect and delete, single-source nights, export and deletion, training unchanged).

## Waiting for Ben: physical Samsung test
Use synthetic or own data only, and keep no screenshots of real health data in the repo.
1. Build and install the debug APK on the Samsung phone (Android Studio → Run, or `gradle :app:installDebug`). Note the Android version and the One UI version.
2. Check that Health Connect is present: Settings → search "Health Connect". On Android 13 or lower, install it from Play.
3. Check that the tracker app (Helio/Zepp) writes **sleep** and **resting heart rate** into Health Connect: Health Connect → Data and access → Sleep / Vitals. **It is not yet confirmed which fields Helio/Zepp actually exposes.** Record what appears and which app is listed as the source.
4. On the website: Your data → Sleep and heart rate → Connect a phone. On the phone, enter the address and the code, then tap *Connect this phone*.
5. Tap *Allow access…*. Check that the privacy link on the Health Connect screen opens the rationale. Allow both permissions.
6. Tap *Sync now*. Compare the website's last 14 days with Health Connect: dates (wake-up date), durations, bpm, source.
7. Tap Sync again: it should say "0 new". Then revoke one permission in Health Connect and tap Sync: it should say "Allow access first", and nothing should be read.
8. Disconnect on the website, then tap Sync on the phone: it should report that it is not accepted and forget the token. Reconnect, then *Disconnect this phone*. Delete the imported data on the website.
9. Report the results. If Helio writes only through Samsung Health, note whether both sources appear, and which one the overview chose.
