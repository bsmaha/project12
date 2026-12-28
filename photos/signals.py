"""Files go with their row, however the row goes: one photo, a check-in, Your data, or the whole account."""
from django.db import transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver

from . import storage
from .models import ProgressPhoto


@receiver(post_delete, sender=ProgressPhoto)
def remove_files(instance, **kwargs):
    pk = instance.pk  # the collector clears it on the instance once the delete is done
    transaction.on_commit(lambda: storage.remove(pk))
