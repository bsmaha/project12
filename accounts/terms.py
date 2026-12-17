"""Terms of Use acceptance (issue #15). Bump VERSION when the terms change materially: every member is then asked
to accept the new version before their next use of the app. Wording lives in templates/project12/public/terms.html."""
from django.utils import timezone

VERSION = "2026-12-17"


def accepted(user):
    from .models import TermsAcceptance
    return TermsAcceptance.objects.filter(user=user, version=VERSION).exists()


def record(user):
    from .models import TermsAcceptance
    TermsAcceptance.objects.get_or_create(user=user, version=VERSION, defaults={"accepted_at": timezone.now()})
