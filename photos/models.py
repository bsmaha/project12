import uuid

from django.conf import settings
from django.db import models

from wellness.models import DayEntry

VIEWS = ["Front", "Side", "Back"]


class ProgressPhoto(models.Model):
    """One photo in a check-in. The check-in itself (day, name, note, status) is the shared DayEntry.

    The row holds no file name or path: storage.py derives both files from the random id, which is also the only
    identifier in a URL. The upload itself is never kept, only the re-encoded copy (images.py)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    entry = models.ForeignKey(DayEntry, on_delete=models.CASCADE, related_name="photos")
    view = models.CharField(max_length=40)  # Front, Side, Back or the member's own name for it
    width = models.PositiveSmallIntegerField()
    height = models.PositiveSmallIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["entry", "view"], name="one_photo_per_view")]

    def __str__(self):
        return f"photo {self.pk}"


class PhotoSchedule(models.Model):
    """A repeating photo check-in. No row = none. Its days become ordinary planned entries (services.top_up)."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="photo_schedule")
    weeks = models.PositiveSmallIntegerField()
    start = models.DateField()
    through = models.DateField(null=True, blank=True)  # planned up to here; a planned day the member deletes stays deleted
