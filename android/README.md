# Project12 Android companion (proof of concept)

See `docs/HEALTH-CONNECT.md` for scope, the official requirements and the Samsung test checklist.

- `core/`: plain Kotlin, no Android SDK. Run its tests with `gradle -p core test` (Gradle 8.14, JDK 17+).
- `app/`: the Android app (compileSdk 36, minSdk 28, AGP 8.9.1, Health Connect client 1.1.0). Open `android/` in Android Studio, or run `gradle :app:assembleDebug` with the Android SDK installed. The library versions follow the official guide's minimums; bump them to the current releases when building.

It is sideload-only for personal testing. It is not set up for the Play Store, which needs the Health apps declaration.
