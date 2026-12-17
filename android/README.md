# Project12 Android companion

See `docs/HEALTH-CONNECT.md` for what it reads and writes, how duplicates and deletions are handled, the official requirements and the Samsung test checklist.

- `core/`: plain Kotlin, no Android SDK. Run its 17 tests with `gradle -p core test` (Gradle 8.14, JDK 17+).
- `app/`: the Android app (compileSdk 36, minSdk 28, AGP 8.9.1, Health Connect client 1.1.0, WorkManager 2.10.1). Open `android/` in Android Studio, or put `sdk.dir=…` in `local.properties` (git-ignored) and run `gradle :app:assembleDebug`. The output is `app/build/outputs/apk/debug/app-debug.apk`, which installs with `adb install`.

It is installed from the Project12 website, not the Play Store (which would also need the Health apps declaration). Official releases are signed with the maintainer's protected key. See `release/README.md` for general signing guidance. Earlier debug test builds must be uninstalled once before the first release build.
