import re
import time
import uuid
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from photos import storage
from photos.models import ProgressPhoto

NAME = re.compile(r"([0-9a-f-]{36})-(?:full|thumb)\.jpg")


class Command(BaseCommand):
    help = ("List photo files that no longer belong to a photo, for example after a crash or a database restore. "
            "They are unreachable in the app. --delete removes them. Also counts photos whose files are missing.")

    def add_arguments(self, parser):
        parser.add_argument("--delete", action="store_true")

    def handle(self, *args, delete=False, **opts):
        files = [(m[1], f) for f in Path(settings.P12_PHOTOS_DIR).glob("*.jpg") if (m := NAME.fullmatch(f.name))
                 and f.stat().st_mtime < time.time() - 3600]  # an upload in progress has files before its row
        kept = set(map(str, ProgressPhoto.objects.filter(pk__in={uuid.UUID(pk) for pk, _ in files}).values_list("pk", flat=True)))
        orphans = [f for pk, f in files if pk not in kept]
        if delete:
            for f in orphans:
                f.unlink(missing_ok=True)
        missing = sum(not all(storage.path(pk, k).exists() for k in storage.KINDS)
                      for pk in ProgressPhoto.objects.values_list("pk", flat=True))
        self.stdout.write(f"{len(orphans)} orphaned files {'deleted' if delete else 'found'}")
        self.stdout.write(f"{missing} photos without their files")
