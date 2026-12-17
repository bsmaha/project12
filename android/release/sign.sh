#!/usr/bin/env bash
# On your own computer: sign an UNSIGNED release build with the Project12 release key, check it, name it for publishing.
#   android/release/sign.sh <app-release-unsigned.apk> <version> [keystore]
# Needs apksigner (Android build-tools; on Debian/Ubuntu: apt install apksigner). It asks for the keystore password.
# Refuses an APK that is already signed (e.g. a debug build) and, once release-cert.sha256 exists, any other key.
set -euo pipefail
in="${1:?unsigned release apk}"; version="${2:?version, e.g. 0.2.2}"
ks="${3:-$HOME/project12-release/project12-release.jks}"
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "version must look like 0.2.2" >&2; exit 2; }
[ -f "$in" ] && [ -f "$ks" ] || { echo "need the unsigned apk and the keystore ($ks)" >&2; exit 2; }
apksigner="${APKSIGNER:-$(command -v apksigner || ls -d "${ANDROID_HOME:-$HOME/Android/Sdk}"/build-tools/*/apksigner 2>/dev/null | sort -V | tail -1)}"
[ -n "$apksigner" ] && [ -x "$apksigner" ] || { echo "apksigner not found (Android build-tools)" >&2; exit 2; }
if "$apksigner" verify "$in" >/dev/null 2>&1; then
  echo "refused: $in is already signed. Sign the app-release-unsigned.apk build, never a debug APK." >&2; exit 1
fi
out="$(cd "$(dirname "$in")" && pwd)/project12-companion-$version.apk"
[ -e "$out" ] && { echo "refused: $out exists; versions are never re-signed" >&2; exit 1; }
"$apksigner" sign --ks "$ks" --ks-key-alias project12 --out "$out" "$in"
"$apksigner" verify "$out"
cert="$("$apksigner" verify --print-certs "$out" | sed -n 's/^Signer #1 certificate SHA-256 digest: //p')"
pin="$(dirname "${BASH_SOURCE[0]}")/release-cert.sha256"
if [ -f "$pin" ]; then
  [ "$cert" = "$(tr -d ' \n' < "$pin")" ] || { rm -f "$out"; echo "refused: not signed with the pinned release key" >&2; exit 1; }
else
  echo "First release: pin this fingerprint in android/release/release-cert.sha256: $cert"
fi
echo "signed: $out"
echo "size $(stat -c %s "$out" 2>/dev/null || stat -f %z "$out") bytes, sha256 $(sha256sum "$out" 2>/dev/null | cut -d' ' -f1 || shasum -a 256 "$out" | cut -d' ' -f1)"
echo "certificate $cert"
