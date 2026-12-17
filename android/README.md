# Project12 Android companion

See `docs/HEALTH-CONNECT.md` for what it reads and writes, how duplicates and deletions are handled, the official requirements and the Samsung test checklist.

- `core/`: plain Kotlin, no Android SDK. Run its 17 tests with `gradle -p core test` (Gradle 8.14, JDK 17+).
- `app/`: the Android app (compileSdk 36, minSdk 28, AGP 8.9.1, Health Connect client 1.1.0, WorkManager 2.10.1). Open `android/` in Android Studio, or put `sdk.dir=…` in `local.properties` (git-ignored) and run `gradle :app:assembleDebug`. The output is `app/build/outputs/apk/debug/app-debug.apk`, which installs with `adb install`.

It is sideload-only for personal testing. It is not set up for the Play Store, which needs a release key and the Health apps declaration. Test builds are signed with one debug key so each installs over the last; the key is never committed.
