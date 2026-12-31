from django.conf import settings
from django.db.models.signals import post_save, pre_delete
from django.dispatch import receiver


@receiver(pre_delete, sender=settings.AUTH_USER_MODEL)
def forget(sender, instance, **kwargs):
    """Whichever way an account is deleted, what the person wrote goes first."""
    from . import services
    services.forget(instance)


@receiver(post_save, sender=settings.AUTH_USER_MODEL)
def new_address(sender, instance, created=False, raw=False, update_fields=None, **kwargs):
    """Another email address, or confirmed anew: emails that went to the old one can't be answered any more, also not when it's changed back."""
    if raw or created or update_fields and not {"email", "email_verified_at", "is_active"} & set(update_fields):
        return  # every sign-in writes the time
    from . import by_mail
    from .models import ReplyAddress
    ReplyAddress.objects.filter(member__user=instance).exclude(account_hash=by_mail.account(instance)).delete()
