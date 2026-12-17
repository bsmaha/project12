#!/usr/bin/env bash
# Publish an Android companion APK for the in-app download (health/downloads.py).
#   deploy/publish_companion.sh <apk> <version> <version_code>      e.g. ... ~/app.apk 0.2.0 2
# Copies the APK to $P12_DOWNLOADS_DIR (default project12-downloads beside the checkout, as the app expects) as
# project12-companion-<version>.apk, never overwriting a different file under that name, then points
# companion.json at it (atomic rename) and checks that Project12 offers it. Older versions stay as they were.
set -euo pipefail
apk="${1:?apk path}"; version="${2:?version, e.g. 0.2.0}"; code="${3:?version code, e.g. 2}"
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "version must look like 0.2.0" >&2; exit 2; }
[[ "$code" =~ ^[0-9]+$ ]] || { echo "version code must be a number" >&2; exit 2; }
[ -f "$apk" ] || { echo "no such file: $apk" >&2; exit 2; }
P12_HOME="${P12_HOME:-$(dirname "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)")}"
dir="${P12_DOWNLOADS_DIR:-$P12_HOME/project12-downloads}"
name="project12-companion-$version.apk"
install -d -m 755 "$dir"
if [ -e "$dir/$name" ]; then
  cmp -s "$apk" "$dir/$name" || { echo "refused: $dir/$name exists with different content (versions are immutable)" >&2; exit 1; }
else
  install -m 644 "$apk" "$dir/.$name.tmp" && mv "$dir/.$name.tmp" "$dir/$name"
fi
sha="$(sha256sum "$dir/$name" | cut -d' ' -f1)"; size="$(stat -c %s "$dir/$name")"
printf '{"version": "%s", "version_code": %s, "file": "%s", "size": %s, "sha256": "%s"}\n' \
  "$version" "$code" "$name" "$size" "$sha" > "$dir/.companion.json.tmp"
chmod 644 "$dir/.companion.json.tmp" && mv "$dir/.companion.json.tmp" "$dir/companion.json"
echo "published $name ($size bytes, sha256 $sha)"
"$(dirname "${BASH_SOURCE[0]}")/manage.sh" shell -c \
  "from health import downloads; r = downloads.current(); print('offered:', r and r['file']); raise SystemExit(0 if r and r['sha256'] == '$sha' else 1)"
