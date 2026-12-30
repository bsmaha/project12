"""Terms of Use acceptance (issue #15). Bump VERSION when the terms change materially: every member is then asked
to accept the new version before their next use of the app. Wording lives in templates/project12/public/terms.html.

The part about a community is only in the text, and only asks for a new yes, while a community is open here (Kind.terms_version). Versions are
dates, so a later one also has everything the earlier ones say, and somebody who accepted it isn't asked again when a community closes."""
from django.utils import timezone

VERSION = "2026-12-17"


def current():
    from community import kinds
    return max(VERSION, *(k.terms_version for k in kinds.open_kinds()), "")


def accepted(user):
    from .models import TermsAcceptance
    return TermsAcceptance.objects.filter(user=user, version__gte=current()).exists()


def record(user):
    from .models import TermsAcceptance
    TermsAcceptance.objects.get_or_create(user=user, version=current(), defaults={"accepted_at": timezone.now()})
