# Release signing (owner side)

Member builds are signed with one permanent Project12 release key. Only the owner holds it, outside this repository,
the build machine and the web server. Phones accept an update only if it is signed with the same key as the
installed app, so the key and its password must never be lost or replaced.

**Needs:** a Java JDK (17+) for `keytool`, and Android build-tools for `apksigner`
(on Debian/Ubuntu: `apt install apksigner`; elsewhere: Android command-line tools, then `sdkmanager "build-tools;36.0.0"`).

## Once: create the key

```bash
android/release/new-key.sh
```

It asks for a password and creates `~/project12-release/project12-release.jks` (mode 600). It prints the
certificate fingerprint. Back up the keystore and the password separately, in two places that aren't the computer.
Send only the fingerprint (it is public) so it can be pinned in `android/release/release-cert.sha256`; from then on,
`sign.sh` refuses any other key.

## Each release

1. Build the unsigned release (done on the build machine): `gradle :app:assembleRelease` gives
   `app/build/outputs/apk/release/app-release-unsigned.apk`. Each release has a higher `versionCode` in
   `app/build.gradle.kts`.
2. Sign and check it on your computer:
   ```bash
   android/release/sign.sh app-release-unsigned.apk 0.2.2
   ```
   This writes `project12-companion-0.2.2.apk` and prints its size, SHA-256 and certificate. It refuses an
   already-signed (debug) APK.
3. Publish it on the server with `deploy/publish_companion.sh` (see `deploy/DEPLOY.md`, *Android companion download*).

## Moving from the debug test builds (once)

Debug builds (0.1.0–0.2.1) were signed with a development key, so Android won't update them to a release build.
Uninstall the old app first. This forgets the pairing on the phone, but data already in Project12 and workouts
already in Health Connect stay. Install the release APK, then connect again with a new code from
*Your data → Health Connect*, and allow access again. Later release updates install over each other and stay
connected.
