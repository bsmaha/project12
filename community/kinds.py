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
_places = []


def only_where(rule):
    """The app can be served at more than one address, each with some of the communities only. `rule(request, space)` says whether this space
    belongs to the address that was asked. All rules must agree."""
    _places.append(rule)


def is_here(request, space):
    return all(rule(request, space) for rule in _places)


def register(code, kind):
    _kinds[code] = kind


def of(space):
    return _kinds.get(space.kind) or Kind()


def all_kinds():
    return list(_kinds.values())


def any_on():
    return any(k.is_on() for k in all_kinds())


class Kind:
    """The answers when nobody gave any: closed. A kind overrides what it needs."""

    categories = CATEGORIES

    def is_on(self):
        """Whether this installation has its switch on. With any of them on, the Terms of Use have the part about a community (community/apps.py)."""
        return False

    def title(self, space):
        return "Community"

    # Whether the kind itself sees at once when somebody's access changes (services.silence_away). Then the reminders ask each member only once a day,
    # to be safe, while the space is open. An email is only sent after asking again in any case.
    watched = False

    # What its pages say. A kind whose spaces somebody runs names them; the words here are those of the members' community.
    advice = "Posts are from members, not professional advice."
    row = "Community"  # the way in from Today and Profile
    limit_words = {}  # {what a moderator can do to a member: (label, note, what a member with that limit is)} instead of the usual labels
    names_reporters = True  # whether whoever runs the space sees who sent a report

    def heading(self, space):
        """(a line above it, the heading) of its first page."""
        return "", self.title(space)

    def short(self, space):
        """The way back to its first page."""
        return self.title(space)

    def runner(self, space):
        """Who runs it, by name. Empty: its moderators are only called that."""
        return ""

    def reads(self, space):
        """Who can read what is written there, in a sentence or two."""
        return ""

    def points(self, space):
        """What to know before joining, as a list."""
        return []

    def stays(self, space):
        return "Your training and everything else in Project12 stay as they are."

    def strip(self, user, space):
        """(template, what it needs) of a strip at the top of every page, for somebody who sees it in a special way, or None."""
        return None

    def works(self, space):
        """Whether anybody but a moderator could come in at all."""
        return True

    def may_enter(self, user, space):
        return False

    def moderates(self, user, space):
        return False

    def spaces(self, user):
        """The spaces to offer this person. `may_enter` still decides."""
        return []

    def note(self, space):
        """What somebody should know before they join this one, in a sentence or two."""
        return ""

    def run_by(self, space):
        """Who looks after it, as a sentence for the guidelines."""
        return ""

    def rules(self, space):
        """(whose, text) of rules that whoever runs the space added, in plain text. They come after the app's own and never replace them."""
        return "", ""

    def closed(self, user, space):
        """(heading, [paragraphs]) for somebody who joined this one and can't open it now. None: a 404, as for everybody else."""
        return None

    def badge(self, member, space):
        """A word beside the name of somebody with a role there."""
        return ""

    def announces(self, user, space):
        """Who writes announcements: whoever runs the space, and not somebody who only looks into a case there."""
        return self.moderates(user, space)

    def case(self, user, space, acting=False):
        """None: a moderator there sees all of it. Otherwise (topic row numbers, report row numbers), and nothing else opens for them. `acting`: the
        same for what they may decide about, which can be less."""
        return None

    def acts(self, user, space):
        """For somebody who moderates there: whether they may also decide something now, or only look. Asked again with every decision."""
        return True

    def above(self, user, space):
        """For somebody who moderates there: whether they stand above whoever runs it. The others don't see reports that went past them, and
        can't undo what somebody above them decided."""
        return True

    def above_name(self, space):
        """Who stands above whoever runs it, for a member who wants to report to them directly. Empty when it's the same people."""
        return ""

    outcomes = ()  # lines in the log by those above, besides services.OUTCOMES, that whoever runs it may find there. Without why, and about whom

    def moderator_name(self, user, space):
        """How the other moderators read in the log who did something."""
        return user.display_name

    def taken_names(self, space):
        """Names that would look like somebody with a role there."""
        return []

    def reported(self, space, upward, again):
        """Reports are open. Tell whoever moderates the space, without what anybody wrote, and answer whether that worked: if not, it's tried again.
        `upward`: they are about somebody who moderates there, so tell whoever stands above them. `again`: they have been open for a week or longer."""
        return False

    def asked(self, space, member, about, text):
        """Somebody asks those above whoever runs it (above_name) to look at something: a member, or whoever runs it (`member` is None then). `about`:
        the notice of the decision, or None. Answer whether it reached them."""
        return False

    def address(self, space, page, user=None, *args):
        """A link for an email to `user`, or to whoever moderates. `args`: what the page's address has after the space."""
        return settings.PUBLIC_BASE_URL + reverse(f"community:{page}", args=[space.uid, *args])

    def email(self, user, space, **facts):
        """Send the email about new replies in a look of its own and answer True. False: the usual one is right."""
        return False

    def letter(self, user, space, what, **facts):
        """The same for the emails of by_mail.py: `what` is "texts" (new replies in one topic) or "refused" (an answer that wasn't posted)."""
        return False

    def tidy(self, now):
        """Called with the reminders."""


EVERYONE = "everyone"  # its address


def everyone():
    from .models import Space
    return Space.objects.get_or_create(kind="members", ref="", defaults={"uid": EVERYONE})[0]


class Members(Kind):
    """The one community of everybody with an account here."""

    def is_on(self):
        return bool(settings.P12_COMMUNITY)

    def may_enter(self, user, space):
        return bool(settings.P12_COMMUNITY and user.is_active and (user.email_verified_at or user.is_staff))

    def run_by(self, space):
        return "Project12's team moderates it."

    def moderates(self, user, space):
        return self.may_enter(user, space) and user.has_perm("community.moderate")

    def spaces(self, user):
        return [everyone()] if settings.P12_COMMUNITY else []

    def reported(self, space, upward, again):
        if not settings.ADMINS:
            return False
        subject = "Reports in the community are still open" if again else "A post in the community was reported"
        mail_admins(subject, f"Open the reports: {self.address(space, 'reports')}\n\nWhile any stays open, a reminder comes once a week.")
        return True
