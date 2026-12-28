"""The photo folder goes with the connection, however it is deleted: under Your data, or with the whole account."""
from django.db import transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver

from . import drive
from .models import DriveConnection


@receiver(post_delete, sender=DriveConnection)
def leave_drive(instance, **kwargs):
    transaction.on_commit(lambda: drive.leave(instance), robust=True)
