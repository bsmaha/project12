"""Terms of Use acceptance (issue #15). Bump VERSION when the terms change materially: every member is then asked
to accept the new version before their next use of the app. Wording lives in templates/project12/public/terms.html.

A part about something that can be switched off is in the text only while it's on. It has a version of its own, so switching it on asks everybody
once, changing it asks again, and switching it off and on asks nobody who accepted it before."""
from dataclasses import dataclass
from typing import Callable

from django.utils import timezone

VERSION = "2026-12-17"

_parts = {}


@dataclass
class Part:
    code: str  # also its anchor on the page
    version: str  # code and version together have at most 19 characters
    name: str  # "They have a part about …"
    template: str
    is_on: Callable[[], bool]


def add_part(part):
    """From an AppConfig.ready()."""
    _parts[part.code] = part


def parts():
    return [p for p in _parts.values() if p.is_on()]


def versions():
    """Everything that has to be accepted now. Each is a row of its own."""
    return [VERSION, *(f"{p.code}-{p.version}" for p in parts())]


def accepted(user):
    from .models import TermsAcceptance
    needed = versions()
    return TermsAcceptance.objects.filter(user=user, version__in=needed).count() == len(needed)


def record(user):
    from .models import TermsAcceptance
    now = timezone.now()
    for version in versions():
        TermsAcceptance.objects.get_or_create(user=user, version=version, defaults={"accepted_at": now})
