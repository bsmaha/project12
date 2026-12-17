"""The Android companion download (issue #19): one current release, described by a small JSON file next to the APK
in a folder outside the code checkout (settings.P12_DOWNLOADS_DIR, by default ../project12-downloads beside it).

    project12-downloads/companion.json   {"version": "0.2.0", "version_code": 2, "file": "project12-companion-0.2.0.apk",
                                          "size": 14345095, "sha256": "..."}
    project12-downloads/project12-companion-0.2.0.apk

Only a file named like project12-companion-<version>.apk directly in that folder is ever served, and only if its size
matches the release file. Anything missing or inconsistent means "not available", never a broken download.
Versioned files are never overwritten; a new release is a new file plus an updated companion.json
(deploy/publish_companion.sh)."""
import json
import re
from pathlib import Path

from django.conf import settings

RELEASE_FILE = "companion.json"
APK_NAME = re.compile(r"^project12-companion-(\d+\.\d+\.\d+)\.apk$")
APK_MIME = "application/vnd.android.package-archive"


def current():
    """The release to offer, or None: {"version", "version_code", "file", "size", "sha256", "path"}."""
    folder = Path(settings.P12_DOWNLOADS_DIR)
    try:
        meta = json.loads((folder / RELEASE_FILE).read_text())
        name = meta["file"]
        m = APK_NAME.match(name)
        if not m or m.group(1) != meta["version"]:
            return None
        path = folder / name
        if path.is_symlink() or not path.is_file() or path.stat().st_size != int(meta["size"]):
            return None
        sha = str(meta["sha256"]).lower()
        if not re.fullmatch(r"[0-9a-f]{64}", sha):
            return None
        return {"version": meta["version"], "version_code": int(meta["version_code"]), "file": name,
                "size": int(meta["size"]), "sha256": sha, "path": path}
    except (OSError, ValueError, KeyError, TypeError):
        return None
