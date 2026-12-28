import uuid

from django.conf import settings
from django.db import models

from wellness.models import DayEntry

VIEWS = ["Front", "Side", "Back"]


class ProgressPhoto(models.Model):
    """One photo in a check-in. The check-in itself (day, name, note, status) is the shared DayEntry.

    The picture is only in the member's own Google Drive. This row says which file it is there; the server never has
    the picture."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    entry = models.ForeignKey(DayEntry, on_delete=models.CASCADE, related_name="photos")
    view = models.CharField(max_length=40)  # Front, Side, Back or the member's own name for it
    drive_id = models.CharField(max_length=128, unique=True)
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


class DriveConnection(models.Model):
    """The Google Drive a member's photos are in. It stays, without its tokens, after they disconnect or Google ends the
    access, so that connecting again finds the same photos (drive.py).

    One Google account belongs to one member here: Google gives access per account and app, so two members sharing one
    could open and delete each other's files, and ending the access of one would end the other's."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="photo_drive")
    key = models.UUIDField(default=uuid.uuid4)  # new each time access begins or ends; a slow call for an older one changes nothing
    account_id = models.CharField(max_length=64, unique=True)  # Google's own id for the Drive account
    address = models.CharField(max_length=254)  # shown to the member, so they know which account it is
    folder_id = models.CharField(max_length=128, blank=True)
    old_folders = models.JSONField(default=list, blank=True)  # replaced ones: the member can take them out of the trash again
    refresh_token = models.BinaryField(default=bytes)  # both encrypted (coach.vault); empty = not connected
    access_token = models.BinaryField(default=bytes)
    expires_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def connected(self):
        return bool(self.refresh_token)

    def __str__(self):
        return f"drive of user {self.user_id}"
