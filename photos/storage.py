"""Private files in P12_PHOTOS_DIR: outside the checkout and the web root, readable by the service account only.

Nothing here is ever given a URL. The only way out is photos.views, which checks the owner first."""
import logging
import os
from pathlib import Path

from django.conf import settings

log = logging.getLogger("project12.photos")
KINDS = ("full", "thumb")


def path(pk, kind="full"):
    if kind not in KINDS:
        raise ValueError(kind)
    return Path(settings.P12_PHOTOS_DIR) / f"{pk}-{kind}.jpg"


def save(pk, files):
    """Write {kind: bytes}. Leaves nothing behind when any of it fails."""
    try:
        Path(settings.P12_PHOTOS_DIR).mkdir(mode=0o700, parents=True, exist_ok=True)
        for kind, data in files.items():
            fd = os.open(path(pk, kind), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(data)
    except OSError:
        remove(pk)
        raise


def remove(pk):
    for kind in KINDS:
        try:
            path(pk, kind).unlink(missing_ok=True)
        except OSError:
            log.exception("could not remove %s file of photo %s; run sweep_photos", kind, pk)
