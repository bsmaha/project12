# Android release signing

Android release updates must be signed by the same signing key as the installed build. Keep your release keystore and password outside source control, shared build hosts, web servers, chat and logs. Maintain secure backups. Never replace or recreate an existing release key for an application you are updating.

## Build and sign your own distribution

- Install a Java JDK (17+) and Android SDK build-tools (including `apksigner`).
- Build the unsigned, non-debug release from the Android project with `gradle :app:assembleRelease`. Increase the versionCode for each release.
- For a new, independent distribution only, choose your own package/application identity and create your own permanent signing key, for example using the included `new-key.sh` with a private keystore path. The included script uses a password prompt. The Project12 hosted application's original signing key is not distributed.
- The checked-in `release-cert.sha256` identifies the official Project12 release certificate. It is public and contains no private key. If maintaining an independent distribution with a different signing key, set your own certificate pin in your own checkout, not in the official repository.
- Sign the unsigned APK using `sign.sh <unsigned-apk> <version> <keystore>`. Use the appropriate SDK's apksigner (the `APKSIGNER` environment variable can specify its path). Verify the APK's signature and fingerprint before publishing. The helper refuses already-signed APKs and refuses a certificate that does not match its pin.
- Publish the signed APK for your own installation using the [self-hosting guide](../../deploy/DEPLOY.md).

The official hosted service's release and signing operations are maintained privately. Earlier debug builds (0.1.0–0.2.1) use a different key, so uninstall them before installing a release build; pair again afterward. Later updates signed by the same key and with a higher versionCode install over the older version.
