"""Whose community a Space is, and so who comes in and who moderates. The app itself has one kind, "members". Another part of an installation can
register its own in its AppConfig.ready(); everything else in this app works for any kind.

Every page and every write asks again (services.enter), so somebody who loses access loses it with their next click."""
from django.conf import settings
from django.core.mail import mail_admins
from django.urls import reverse

CATEGORIES = [("announcements", "Announcements"), ("introductions", "Introductions"), ("training", "Training"), ("milestones", "Progress and milestones"),
              ("questions", "Questions"), ("feedback", "Ideas and feedback")]
ANNOUNCEMENTS = "announcements"  # only moderators write topics there, and nobody can hide them

_kinds = {}


def register(code, kind):
    _kinds[code] = kind


def of(space):
    return _kinds.get(space.kind) or Kind()


def all_kinds():
    return list(_kinds.values())


class Kind:
    """The answers when nobody gave any: closed. A kind overrides what it needs."""

    categories = CATEGORIES

    def title(self, space):
        return "Community"

    def may_enter(self, user, space):
        return False

    def moderates(self, user, space):
        return False

    def spaces(self, user):
        """The spaces to offer this person. `may_enter` still decides."""
        return []

    def reported(self, space):
        """The first open report of a space came in. Tell whoever moderates it, without what anybody wrote."""


EVERYONE = "everyone"  # its address


def everyone():
    from .models import Space
    return Space.objects.get_or_create(kind="members", ref="", defaults={"uid": EVERYONE})[0]


class Members(Kind):
    """The one community of everybody with an account here."""

    def may_enter(self, user, space):
        return bool(settings.P12_COMMUNITY and user.is_active and (user.email_verified_at or user.is_staff))

    def moderates(self, user, space):
        return self.may_enter(user, space) and user.has_perm("community.moderate")

    def spaces(self, user):
        return [everyone()] if settings.P12_COMMUNITY else []

    def reported(self, space):
        link = settings.PUBLIC_BASE_URL + reverse("community:reports", args=[space.uid])
        mail_admins("A post in the community was reported", f"Open the reports: {link}\n\nNo other email comes until these are closed.", fail_silently=True)
