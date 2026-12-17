#!/usr/bin/env bash
# ONE TIME, on your own computer (needs Java's keytool): create the permanent Project12 release key.
#   android/release/new-key.sh [keystore]        default ~/project12-release/project12-release.jks
# keytool asks for the password; it is never written to a file, an argument or a log. Back up the keystore AND its
# password (below): every future update of the app must be signed with this exact key, or phones refuse it.
set -euo pipefail
ks="${1:-$HOME/project12-release/project12-release.jks}"
if [ -e "$ks" ]; then
  echo "refused: $ks already exists. Never replace the release key; phones only accept updates signed with it." >&2
  exit 1
fi
command -v keytool >/dev/null || { echo "keytool not found: install a Java JDK (17 or newer) first" >&2; exit 2; }
install -d -m 700 "$(dirname "$ks")"
keytool -genkeypair -keystore "$ks" -storetype PKCS12 -alias project12 -keyalg RSA -keysize 4096 \
  -validity 10000 -dname "CN=Project12 Android companion"
chmod 600 "$ks"
echo
echo "Created $ks. Its certificate fingerprint (public; send it to be pinned in android/release/release-cert.sha256):"
keytool -list -v -keystore "$ks" -alias project12 | sed -n 's/^[[:space:]]*SHA256: //p'
echo
echo "Back it up now, in two places that aren't this computer (e.g. your password manager as an attachment, and an"
echo "encrypted USB stick), with the password stored separately. Never put it in git, a chat or the web server."
