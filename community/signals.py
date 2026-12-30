from django.conf import settings
from django.db.models.signals import pre_delete
from django.dispatch import receiver


@receiver(pre_delete, sender=settings.AUTH_USER_MODEL)
def forget(sender, instance, **kwargs):
    """Whichever way an account is deleted, what the person wrote goes first."""
    from . import services
    services.forget(instance)
