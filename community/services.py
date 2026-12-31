"""Every read and write of the community goes through here (docs/COMMUNITY.md). `enter` answers whether this person may be in this space now, and
each write asks again on the locked member row, so a limit or a lost access can't be outrun by a form that was already open.

Lock order: Space, Member, Topic, Post."""
import datetime as dt
import logging
import re
import unicodedata
from dataclasses import dataclass
from functools import cached_property

from django.conf import settings as conf
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models import Count, Exists, F, Max, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from django.utils import timezone

from core.ratelimit import rate_limited
from training.models import Program
from training.program_file import bad_text
from training.shared import CONTACT

from . import kinds
from .models import Action, Block, Follow, Member, Notice, Post, Reaction, Received, ReplyAddress, Report, Restriction, Space, Topic

log = logging.getLogger("project12.community")
User = get_user_model()
GUIDELINES = "2026-12-30"  # a new version asks everybody to agree again
SHARING = "2026-12-31"  # what they said yes to with "My posts in emails" (_share.html). A new version asks again
TITLE_MAX, TEXT_MAX = 120, 5000
NEW_FOR = dt.timedelta(days=2)  # somebody this new can't post links
KEEP_REPORTS, KEEP_ACTIONS = dt.timedelta(days=90), dt.timedelta(days=365)  # closed reports; the log
KEEP_REMOVED, KEEP_LIMITS, KEEP_NOTICES = dt.timedelta(days=90), dt.timedelta(days=365), dt.timedelta(days=90)  # removed posts; limits that ended
ASK_MAX = 1000
KEEP_ADDRESSES = dt.timedelta(days=30)  # how long an email can be answered (by_mail.py)
OUTCOMES = ("removed topic", "removed reply", "restored topic", "restored reply", "pinned", "unpinned", "closed", "reopened")  # what anybody there can see
DECISIONS = ("removed", "limited", "warned", "renamed")
REMIND = dt.timedelta(days=7)  # while reports stay open
WARN = ("warn", "Only a warning")  # what a moderator can do to a member besides Restriction.KINDS
LENGTHS = {"1": "1 day", "7": "7 days", "30": "30 days", "": "Until I end it"}
LINK = re.compile(r"https?://|www\.|\b[\w-]+\.(?:com|net|org|io|app|dev|info|shop|store|co|biz|me|ly|ru|xyz|online|site)\b", re.I)
RESERVED = re.compile(r"project\s*-?_?12|p12|moderat|admin|support|\bstaff\b|official", re.I)
DELETED = "Deleted topic"


class NoEntry(Exception):
    """This person can't be here, or there is no such thing for them. A page answers 404."""


class NotJoined(Exception):
    """They may come in, but haven't agreed to the current guidelines."""


class ShutOut(Exception):
    def __init__(self, restriction):
        super().__init__("out")
        self.restriction = restriction


class Refused(Exception):
    """Nothing was saved. The message can be shown."""


class Limited(Refused):
    """They may only read for now. An email never says that (inbound.py)."""


@dataclass
class Here:
    """One person in one space, just now. `member` is None only for a moderator who hasn't joined: they can read and moderate, not write."""

    user: object
    space: Space
    member: Member | None
    moderator: bool
    limit: Restriction | None = None
    acting: bool = False  # in the middle of a moderator's decision: only what they may decide about counts

    @property
    def kind(self):
        return kinds.of(self.space)

    @property
    def above(self):
        return self.moderator and self.kind.above(self.user, self.space)

    @cached_property
    def case(self):
        return self.kind.case(self.user, self.space, self.acting) if self.moderator else None

    @cached_property
    def acts(self):
        return self.moderator and self.kind.acts(self.user, self.space)

    @property
    def names_reporters(self):
        return self.above or self.kind.names_reporters

    @property
    def announces(self):
        return self.member is not None and self.kind.announces(self.user, self.space)

    @property
    def joins(self):
        """Not a member yet, but could be. Somebody who only looks into a case can't."""
        return self.member is None and _joins(self.user, self.space)

    @property
    def writes(self):
        return self.member is not None and self.limit is None


def by_mail_on():
    """Whether replies can go out with their text and be answered by email."""
    return bool(conf.P12_REPLY_DOMAIN and conf.P12_REPLY_API_KEY and conf.P12_REPLY_WEBHOOK_SECRET)


def asks_to_share(member):
    """Whether to ask with their next post if others may get their posts by email. Once: "no" is an answer too."""
    return bool(member) and by_mail_on() and member.sharing not in (SHARING, "no")


def _mailable(member, answer=None):
    """Whether what they write now may go to others by email. `answer`: what they said with this very post, "yes" or "no". Without a yes it may not."""
    if answer in ("yes", "no") and asks_to_share(member):
        member.sharing, member.shared_at = SHARING if answer == "yes" else "no", timezone.now()
        Member.objects.filter(pk=member.pk).update(sharing=member.sharing, shared_at=member.shared_at)
    return by_mail_on() and member.sharing == SHARING


# ---- who is here ---------------------------------------------------------------------------------------------------------------

def limit_of(member):
    """The restriction in force, the strictest first."""
    now = timezone.now()
    rows = member.restrictions.filter(Q(until__isnull=True) | Q(until__gt=now), lifted_at__isnull=True)
    return min(rows, key=lambda r: r.kind != "out", default=None)


def _may(user, space):
    """(may be here at all, moderates)"""
    kind = kinds.of(space)
    moderator = kind.moderates(user, space)
    return moderator or (space.is_open and kind.may_enter(user, space)), moderator


def _joins(user, space):
    kind = kinds.of(space)
    return kind.may_enter(user, space) or kind.announces(user, space)


def closed_to(user, space):
    """What to tell somebody who joined this space and can't come in now (Kind.closed), or None. Nobody else learns that it exists."""
    if _may(user, space)[0] or not Member.objects.filter(space=space, user=user, left_at__isnull=True).exists():
        return None
    return kinds.of(space).closed(user, space)


def under_age(user):
    """They told the app so themselves, in the questions for a program of their own. Nothing else is read or kept from there."""
    ages = Program.objects.filter(user=user).exclude(answers__age=None).exclude(answers__age="").order_by("-pk").values_list("answers__age", flat=True)
    return ages.first() == "Under 18"


def _current(space):
    """The space as it is in this transaction, held until its end: closing it waits for this write, or this write finds it closed."""
    space = Space.objects.select_for_update(no_key=True).filter(pk=space.pk).first()
    if space is None:
        raise NoEntry
    return space


def enter(user, space, lock=False):
    if lock:
        space = _current(space)
    ok, moderator = _may(user, space)
    if not ok:
        raise NoEntry
    rows = Member.objects.select_for_update(of=("self",)) if lock else Member.objects
    member = rows.filter(space=space, user=user).first()
    limit = limit_of(member) if member and not moderator else None
    if limit and limit.kind == "out":
        raise ShutOut(limit)
    if member and under_age(user):
        raise NoEntry
    if member and (member.left_at or member.guidelines != GUIDELINES):
        member = None
    if member is None and not moderator:
        raise NotJoined
    return Here(user, space, member, moderator, limit)


def _writer(user, space):
    """Inside a transaction, before any write by a member."""
    here = enter(user, space, lock=True)
    if here.member is None:
        raise NotJoined
    if here.limit:
        raise Limited("You can read the community, but not write in it for now.")
    return here


def _moderator(user, space):
    """Inside a transaction, before anything a moderator does. Somebody who may only look can't."""
    here = enter(user, space, lock=True)
    if not here.acts:
        raise NoEntry
    here.acting = True
    return here


def spaces(user, request):
    """What to offer this person at this address: the ones they can open now."""
    return [s for k in kinds.all_kinds() for s in k.spaces(user) if kinds.is_here(request, s) and _may(user, s)[0]]


def _name(here_or_none, user, space, value):
    name = " ".join(unicodedata.normalize("NFKC", value or "").split())
    if not 2 <= len(name) <= 40:
        raise Refused("Choose a name with 2 to 40 characters.")
    if not all(unicodedata.category(c)[0] in "LMN" or c in " .'-_" for c in name) or CONTACT.search(name) or LINK.search(name):
        raise Refused("Use letters, numbers and spaces in your name, and no address or link.")
    if RESERVED.search(name) and not _may(user, space)[1]:
        raise Refused("That name could look like the Project12 team. Choose another one.")
    if not _may(user, space)[1] and name.casefold() in {" ".join(n.split()).casefold() for n in kinds.of(space).taken_names(space)}:
        raise Refused("That name could look like somebody who runs this community. Choose another one.")
    if Member.objects.filter(space=space, name__iexact=name).exclude(user=user).exists():
        raise Refused("Somebody here already uses that name. Choose another one.")
    return name


def _look(value):
    return value if value in dict(Member.LOOKS) else "blue"


@transaction.atomic
def join(user, space, name, look="blue", adult=False, agreed=False):
    space = _current(space)
    if not _may(user, space)[0] or not _joins(user, space):
        raise NoEntry
    member = Member.objects.select_for_update().filter(space=space, user=user).first()
    limit = limit_of(member) if member else None
    if limit and limit.kind == "out" and not _may(user, space)[1]:
        raise ShutOut(limit)
    if not (adult and agreed):
        raise Refused("To join, confirm that you are 18 or older and agree to the guidelines.")
    if under_age(user):
        raise Refused("The community is only for people who are 18 or older.")
    fields = {"adult_at": timezone.now(), "name": _name(member, user, space, name), "look": _look(look), "guidelines": GUIDELINES}
    try:
        with transaction.atomic():
            if member is None:
                return Member.objects.create(space=space, user=user, **fields)
            if member.left_at:
                fields.update(left_at=None, joined_at=timezone.now())
            Member.objects.filter(pk=member.pk).update(**fields)
    except IntegrityError as e:  # the same name, or a second tap, in the same moment
        done = Member.objects.filter(space=space, user=user, left_at__isnull=True, guidelines=GUIDELINES).first()
        if done:
            return done
        raise Refused("Somebody here already uses that name. Choose another one.") from e
    member.refresh_from_db()
    return member


@transaction.atomic
def settings(user, space, name, look, emails=False, news=False, texts=False, share=None):
    """`share`: whether others may get what they write from now on by email; None leaves it. Turning it off also stops what is waiting. Name, colour and emails. `texts`: the emails about replies have what was written and can be answered, nothing without `emails`. Somebody who can't write now can still stop the emails, but keeps their name."""
    here = enter(user, space, lock=True)
    if here.member is None:
        raise NotJoined
    fields = {"look": _look(look), "emails": bool(emails), "news": bool(news), "texts": bool(emails and texts)}
    had = here.member.emails and here.member.texts
    if emails and not here.member.emails or news and not here.member.news or fields["texts"] and not had:
        fields["emailed_at"] = timezone.now()  # count from now on
    if share and here.member.sharing != SHARING:
        fields |= {"sharing": SHARING, "shared_at": timezone.now()}
    elif share is False and here.member.sharing == SHARING:  # somebody who wasn't asked yet still will be
        fields |= {"sharing": "no", "shared_at": timezone.now()}
    if name != here.member.name:
        if here.limit:
            raise Refused("You can't change your name for now.")
        fields["name"] = _name(here.member, user, space, name)
    try:
        with transaction.atomic():
            Member.objects.filter(pk=here.member.pk).update(**fields)
    except IntegrityError as e:
        raise Refused("Somebody here already uses that name. Choose another one.") from e
    if fields.get("sharing") == "no":
        here.member.posts.filter(mailable=True).update(mailable=False)  # for good
    if not (had and fields["texts"]):
        here.member.reply_addresses.all().delete()  # what was sent before can't be answered any more, also not once it's on again


# ---- leaving -------------------------------------------------------------------------------------------------------------------

def _erase(member, removed_only=False):
    """Everything this member wrote, or only what a moderator removed. A topic that others replied in keeps their replies, without its title and text."""
    rows = Post.objects.filter(author=member)
    if removed_only:
        rows = rows.filter(removed_at__isnull=False)
    for post in rows.filter(first=True).select_related("topic"):
        _erase_topic(post)
    replies = rows.filter(first=False)
    places = list(replies.values_list("topic", flat=True).distinct())
    replies.delete()
    _sweep(places)
    Report.objects.filter(reporter=member).update(detail="")


def _sweep(topic_ids):
    """A topic without its text was only there for the replies. Without any it goes too."""
    Topic.objects.filter(pk__in=topic_ids, title=DELETED).filter(Exists(Post.objects.filter(topic=OuterRef("pk"), first=True, author__isnull=True, text=""))).exclude(
        Exists(Post.objects.filter(topic=OuterRef("pk"), first=False))).delete()


def _erase_topic(post):
    topic = Topic.objects.select_for_update().get(pk=post.topic_id)
    if topic.posts.filter(first=False).exclude(Q(author=post.author_id) | Q(author__isnull=True)).exists():
        Topic.objects.filter(pk=topic.pk).update(title=DELETED, locked=True, pinned=False)
        Post.objects.filter(pk=post.pk).update(text="", author=None)
        Reaction.objects.filter(post=post).delete()
    else:
        topic.delete()


@transaction.atomic
def leave(user, space, keep=False):
    """Always possible, also for somebody who can't come in any more or left before. Their posts go, unless they choose to `keep` them there as
    "Former member": those stay theirs to export and delete. A row without a name stays only for them, or while a limit is in force or a report is
    open, so leaving and joining again doesn't undo either."""
    member = Member.objects.select_for_update().filter(space=space, user=user).first()
    if member is None:
        return
    _erase(member, removed_only=keep and member.left_at is None)
    if limit_of(member) or member.posts.exists() or member.reported.filter(closed_at__isnull=True).exists():
        for rows in (member.follows, member.notices, member.blocks, member.reply_addresses, Reaction.objects.filter(member=member)):
            rows.all().delete()
        member.posts.filter(mailable=True).update(mailable=False)
        Member.objects.filter(pk=member.pk).update(name="", emails=False, news=False, sharing="", shared_at=None, left_at=timezone.now())
    else:
        member.delete()


@transaction.atomic
def forget(user):
    """The account is being deleted: nothing stays, also no report about them."""
    for member in Member.objects.select_for_update().filter(user=user).order_by("pk"):
        _erase(member)
        member.delete()


def memberships(user):
    """Where they are now, and where they left posts behind."""
    return Member.objects.filter(Q(left_at__isnull=True) | Exists(Post.objects.filter(author=OuterRef("pk"))), user=user).select_related("space").order_by("pk")


def export_rows(user):
    """What the member wrote and chose, for their export. Never what anybody else wrote."""
    return [{"community": kinds.of(m.space).title(m.space), "name_shown": m.name, "joined_at": m.joined_at.isoformat(), "said_18_or_older_at": m.adult_at and m.adult_at.isoformat(), "guidelines": m.guidelines, "emails": m.emails, "emails_with_text": m.emails and m.texts, "my_posts_in_emails": m.sharing, "my_posts_in_emails_chosen_at": m.shared_at and m.shared_at.isoformat(), "announcement_emails": m.news,
             "left_at": m.left_at and m.left_at.isoformat(),
             "posts": [{"topic": p.topic.title if p.first else None, "text": p.text, "reply": not p.first, "at": p.created_at.isoformat(),
                        "removed": bool(p.removed_at or p.topic.removed_at)} for p in m.posts.select_related("topic").order_by("created_at", "pk")]}
            for m in memberships(user)]


# ---- reading -------------------------------------------------------------------------------------------------------------------

def _hidden(here):
    return Block.objects.filter(member=here.member).values("other")  # none for a moderator without a member row


def _posts_of_topic(here):
    """The posts of a topic in an outer query, without the people this member hides."""
    return Post.objects.filter(topic=OuterRef("pk")).exclude(author__in=_hidden(here))


def topics(here, category="", q=""):
    first, answers = _posts_of_topic(here).filter(first=True), _posts_of_topic(here).filter(first=False, removed_at__isnull=True)
    rows = Topic.objects.filter(Exists(first), space=here.space, removed_at__isnull=True).annotate(
        replies=Coalesce(Subquery(answers.order_by().values("topic").annotate(n=Count("pk")).values("n")), 0),
        by=Subquery(first.values("author__name")))
    if here.case:
        rows = rows.filter(pk__in=here.case[0])
    if category:
        rows = rows.filter(category=category)
    if q:
        rows = rows.filter(Q(title__icontains=q) | Exists(_posts_of_topic(here).filter(removed_at__isnull=True, text__icontains=q)))
    return rows


def topic(here, uid):
    """One topic this person may see. A removed one is there only for a moderator."""
    rows = Topic.objects.filter(Exists(_posts_of_topic(here).filter(first=True)), space=here.space, uid=uid)
    if not here.moderator:
        rows = rows.filter(removed_at__isnull=True)
    if here.case:
        rows = rows.filter(pk__in=here.case[0])
    found = rows.first()
    if found is None:
        raise NoEntry
    return found


def posts(here, t):
    """The topic's text and its replies. What a moderator removed stays in its place without the text."""
    return t.posts.select_related("author").exclude(author__in=_hidden(here))


def post(here, uid):
    found = Post.objects.filter(topic__space=here.space, uid=uid).select_related("topic", "author").first()
    if found is None or (found.removed_at and not here.moderator):
        raise NoEntry
    topic(here, found.topic.uid)
    if here.member and found.author_id and Block.objects.filter(member=here.member, other=found.author_id).exists():
        raise NoEntry
    return found


def notices(member):
    """Only about what they can open now: nothing in a topic of somebody they hide, no reply by them, and none that was removed since."""
    hidden = Block.objects.filter(member=member).values("other")
    gone = Q(post__removed_at__isnull=False) | Q(post__topic__removed_at__isnull=False) | Q(post__author__in=hidden)
    unseen_topic = Q(post__topic__in=Post.objects.filter(first=True, author__in=hidden).values("topic"))
    return Notice.objects.filter(member=member).exclude(Q(kind="reply") & gone).exclude(Q(kind__in=("reply", "restored")) & unseen_topic).select_related("post__topic", "post__author")


def unseen(member):
    return notices(member).filter(seen_at__isnull=True)


def news(member):
    """Announcements by others that came since the last email."""
    return Topic.objects.filter(space=member.space, category=kinds.ANNOUNCEMENTS, mail=True, removed_at__isnull=True, created_at__gt=member.emailed_at or member.joined_at).exclude(
        Exists(Post.objects.filter(topic=OuterRef("pk"), first=True).filter(Q(author=member) | Q(author__isnull=True))))


def want_news(space):
    """(how many members asked for emails about announcements, how many there are). Only the numbers: nobody runs a list of who."""
    rows = [m for m in Member.objects.filter(space=space, left_at__isnull=True).select_related("user", "space") if not kinds.of(space).moderates(m.user, space)]
    return sum(m.news for m in rows), len(rows)


def my_reports(member):
    """What became of what they reported, while the reports are kept. Never why, or who decided."""
    rows = Report.objects.filter(reporter=member).order_by("-created_at", "-pk")[:20]
    for r in rows:
        r.status = "Waiting for a moderator" if r.closed_at is None else "Removed" if r.outcome == "removed" else "Looked at. It stays"
    return rows


def see(member, **which):
    Notice.objects.filter(member=member, seen_at__isnull=True, **which).update(seen_at=timezone.now())


def _inside(member, space):
    kind = kinds.of(space)  # who moderates is asked last: it takes longer, and nearly nobody does
    if not (space.is_open and kind.may_enter(member.user, space) or kind.moderates(member.user, space)):
        return False
    return not (member.shut_out if hasattr(member, "shut_out") else (limit := limit_of(member)) and limit.kind == "out")


def silence(members, keep=False):
    """They can't come in any more. What was new until now never counts as new again, and emails stay off until they ask for them again. `keep`: it's
    the space that closed and not their access that ended, so what they chose about emails stays."""
    now = timezone.now()
    Notice.objects.filter(member__in=members, kind="reply", seen_at__isnull=True).update(seen_at=now)
    ReplyAddress.objects.filter(member__in=members).delete()  # an email from before can't be answered any more, also not once they are back
    Member.objects.filter(pk__in=[m.pk for m in members]).update(emailed_at=now, **({} if keep else {"emails": False, "news": False}))


def silence_away(members):
    """The same for those of a queryset who can't come in just now. A kind whose members can be out and in again within minutes calls this too,
    before and after the change."""
    waiting = Exists(Notice.objects.filter(member=OuterRef("pk"), kind="reply", seen_at__isnull=True))
    limits = Restriction.objects.filter(Q(until__isnull=True) | Q(until__gt=timezone.now()), member=OuterRef("pk"), kind="out", lifted_at__isnull=True)
    rows = members.filter(Q(emails=True) | Q(news=True) | waiting, left_at__isnull=True).select_related("user", "space").annotate(shut_out=Exists(limits))
    away = [m for m in rows if not _inside(m, m.space)]
    closed = [m for m in away if not m.shut_out and _only_closed(m)]
    for some, keep in ((closed, True), ([m for m in away if m not in closed], False)):
        if some:
            silence(some, keep)


def _only_closed(member):
    """Whether they are away only because the space is closed to everybody."""
    kind, space = kinds.of(member.space), member.space
    return not kind.works(space) or not space.is_open and kind.may_enter(member.user, space)


def link(request):
    """The way in from Today and Profile: {label, unseen, joined}, or None when there is nothing to open."""
    if not (found := spaces(request.user, request)):
        return None
    mine = Member.objects.filter(user=request.user, space__in=found, left_at__isnull=True)
    rows = {kinds.of(s).row for s in found}
    return {"label": rows.pop() if len(rows) == 1 else "Communities", "joined": bool(mine), "unseen": sum(unseen(m).count() for m in mine)}


# ---- writing -------------------------------------------------------------------------------------------------------------------

def _text(here, value, most, what):
    value = (value or "").replace("\r\n", "\n").strip()
    if not value:
        raise Refused(f"Write {what} first.")
    if len(value) > most:
        raise Refused(f"That's too long. {what[0].upper() + what[1:]} can have up to {most} characters.")
    if bad_text(value):
        raise Refused("Some characters in that can't be saved. Type it again as plain text.")
    if here.user.email.lower() in value.lower():
        raise Refused("Your email address is in it. Take it out, because everybody here could read it.")
    if not here.moderator and timezone.now() - here.member.joined_at < NEW_FOR and LINK.search(value):
        raise Refused("You can post links two days after you joined. Take the link out for now.")
    return value


def _not_too_often(member, what, limit, window):
    if rate_limited(f"community-{what}", member.pk, limit, window):
        raise Refused("That's a lot in a short time. Wait a while and try again.")


def _follow(topic_, member):
    Follow.objects.get_or_create(topic=topic_, member=member)


@transaction.atomic
def start(user, space, category, title, text, form_key, mail=True, share=None):
    """An announcement goes to the top until somebody unpins it. `mail`: it counts in the email of those who asked for that."""
    here = _writer(user, space)
    if done := Post.objects.filter(author=here.member, form_key=form_key).select_related("topic").first():
        return done
    if category not in dict(here.kind.categories) or (category == kinds.ANNOUNCEMENTS and not here.announces):
        raise Refused("Choose where this belongs.")
    title = " ".join(_text(here, title, TITLE_MAX, "a title").split())
    text = _text(here, text, TEXT_MAX, "your message")
    _not_too_often(here.member, "topic", 5, 24 * 3600)
    t = Topic.objects.create(space=space, category=category, title=title, pinned=category == kinds.ANNOUNCEMENTS, mail=bool(mail))
    p = Post.objects.create(topic=t, author=here.member, first=True, text=text, form_key=form_key, mailable=_mailable(here.member, share))
    _follow(t, here.member)
    return p


@transaction.atomic
def reply(user, space, topic_uid, text, form_key, by_mail=False, share=None):
    here = _writer(user, space)
    if done := Post.objects.filter(author=here.member, form_key=form_key).select_related("topic").first():
        return done
    t = Topic.objects.select_for_update().get(pk=topic(here, topic_uid).pk)
    if t.removed_at or (t.locked and not here.moderator):
        raise Refused("This topic is closed to new replies.")
    text = _text(here, text, TEXT_MAX, "your reply")
    _not_too_often(here.member, "reply", 20, 3600)
    p = Post.objects.create(topic=t, author=here.member, text=text, form_key=form_key, by_mail=by_mail, mailable=_mailable(here.member, share))
    Topic.objects.filter(pk=t.pk).update(last_at=p.created_at)
    _follow(t, here.member)
    readers = Member.objects.select_related("user").filter(follows__topic=t, follows__on=True, left_at__isnull=True).exclude(pk=here.member.pk).exclude(
        Exists(Block.objects.filter(member=OuterRef("pk"), other=here.member)))
    Notice.objects.bulk_create([Notice(member=m, kind="reply", post=p, created_at=p.created_at) for m in readers if _inside(m, space)], ignore_conflicts=True)
    return p


def mark_of(p):
    return p.edited_at.isoformat() if p.edited_at else "new"


def _own(here, uid):
    p = post(here, uid)
    if here.member is None or p.author_id != here.member.pk:
        raise NoEntry
    Topic.objects.select_for_update().get(pk=p.topic_id)
    return Post.objects.select_for_update(of=("self",)).select_related("topic").get(pk=p.pk)


@transaction.atomic
def edit(user, space, uid, seen, text, title=None):
    """`seen`: what the page was made from (mark_of). Something older doesn't overwrite what another page saved since."""
    here = _writer(user, space)
    p = _own(here, uid)
    if p.removed_at:
        raise NoEntry
    if seen != mark_of(p):
        raise Refused("This post was changed on another page since you opened this one, so nothing was saved. Copy your text and open the post again.")
    if p.topic.locked and not here.moderator:
        raise Refused("This topic is closed, so its posts can't be changed. You can still delete yours.")
    text = _text(here, text, TEXT_MAX, "your message")
    title = " ".join(_text(here, title, TITLE_MAX, "a title").split()) if p.first else p.topic.title
    if (text, title) == (p.text, p.topic.title):
        return p
    Post.objects.filter(pk=p.pk).update(text=text, edited_at=timezone.now(), mailable=p.mailable and _mailable(here.member))
    if p.first:
        Topic.objects.filter(pk=p.topic_id).update(title=title)
    return p


@transaction.atomic
def delete(user, space, uid):
    """The author's own. Also possible while they can't write, and in a closed topic."""
    here = enter(user, space, lock=True)
    p = _own(here, uid)
    if p.first:
        _erase_topic(p)
    else:
        p.delete()
        _sweep([p.topic_id])
    return Topic.objects.filter(pk=p.topic_id).first()


@transaction.atomic
def react(user, space, uid, kind):
    """On, or off again."""
    here = _writer(user, space)
    p = post(here, uid)
    if kind not in {k for k, *_ in Reaction.KINDS} or p.author_id is None or p.author_id == here.member.pk or p.removed_at:
        raise Refused("You can't react to this post.")
    _not_too_often(here.member, "reaction", 200, 3600)
    if not Reaction.objects.filter(post=p, member=here.member, kind=kind).delete()[0]:
        Reaction.objects.create(post=p, member=here.member, kind=kind)
    return p


@transaction.atomic
def follow(user, space, topic_uid, on):
    here = enter(user, space, lock=True)
    if here.member is None:
        raise NotJoined
    Follow.objects.update_or_create(topic=topic(here, topic_uid), member=here.member, defaults={"on": bool(on)})


@transaction.atomic
def hide(user, space, uid):
    """Never see this post's author again. Nobody is told."""
    here = enter(user, space, lock=True)
    p = post(here, uid)
    if here.member is None or p.author is None or p.author_id == here.member.pk:
        raise NoEntry
    if kinds.of(space).moderates(p.author.user, space):
        raise Refused("Posts by a moderator can't be hidden.")
    Block.objects.get_or_create(member=here.member, other=p.author)
    return p.author


@transaction.atomic
def unhide(user, space, uid):
    here = enter(user, space, lock=True)
    if here.member is None or not Block.objects.filter(member=here.member, other__uid=uid).delete()[0]:
        raise NoEntry


@transaction.atomic
def report(user, space, uid, reason, detail="", above=False):
    """Also for somebody who can only read. The report keeps the text as it is now. `above`: past whoever runs the space (Kind.above_name)."""
    here = enter(user, space, lock=True)
    if here.member is None:
        raise NotJoined
    p = post(here, uid)
    if p.author is None or p.author_id == here.member.pk or p.removed_at:
        raise NoEntry
    if reason not in dict(Report.REASONS):
        raise Refused("Choose what is wrong with it.")
    detail = (detail or "").strip()[:400]
    if bad_text(detail):
        raise Refused("Some characters in that can't be saved. Type it again as plain text.")
    if Report.objects.filter(post=p, reporter=here.member, closed_at__isnull=True).exists():
        return
    _not_too_often(here.member, "report", 20, 3600)
    upward = here.kind.moderates(p.author.user, space) or bool(above and here.kind.above_name(space))
    Report.objects.create(space=space, post=p, author=p.author, reporter=here.member, reason=reason, detail=detail, upward=upward,
                          text=(p.topic.title + "\n\n" if p.first else "") + p.text)
    transaction.on_commit(lambda: alert(space, upward), robust=True)


@transaction.atomic
def alert(space, upward, now=None):
    """The email about open reports: with the first one, and every week while any stays open. Only a sent one counts, so `tidy` tries again after a
    failure, every 15 minutes."""
    now = now or timezone.now()
    space = Space.objects.get(pk=space.pk)
    rows = Report.objects.filter(space=space, upward=upward, closed_at__isnull=True)
    first = rows.first()
    if first is None or not Report.objects.select_for_update(skip_locked=True, of=("self",)).filter(pk=first.pk, closed_at__isnull=True).exists():
        return  # nothing is open, or somebody else is at it
    last = rows.aggregate(at=Max("alerted_at"))["at"]
    if last and now - last < REMIND:
        return
    try:
        with transaction.atomic():
            sent = kinds.of(space).reported(space, upward, bool(last))
    except Exception:
        log.exception("the email about reports in %s couldn't be sent", space.uid)
        return
    if sent:
        rows.update(alerted_at=now)
    else:
        log.error("nobody could be told about reports in %s", space.uid)


# ---- moderating ----------------------------------------------------------------------------------------------------------------

def _log(here, action, topic_=None, member=None, detail="", above=False):
    """`above`: about something whoever runs the space isn't told of. Everything that somebody above them does is marked too (log_of)."""
    Action.objects.create(space=here.space, by=here.user, action=action, topic=topic_, member=member, detail=detail[:300], above=above or here.above)


def _overruled(here):
    return Refused(f"{here.kind.above_name(here.space) or 'Somebody above you'} decided this, so you can't change it.")


def _tell(here, member, kind, post_=None, text=""):
    if member is not None and member.left_at is None:
        Notice.objects.create(member=member, kind=kind, post=post_, text=text, above=here.above)


def _reason(value):
    value = " ".join((value or "").split())
    if not 1 <= len(value) <= 300 or bad_text(value):
        raise Refused("Write the reason, up to 300 characters. The member reads it.")
    return value


def _moderated(user, space, uid):
    here = _moderator(user, space)
    p = Post.objects.filter(topic__space=space, uid=uid).first()
    if p is None or here.case and p.topic_id not in here.case[0]:
        raise NoEntry
    t = Topic.objects.select_for_update().get(pk=p.topic_id)
    return here, Post.objects.select_for_update(of=("self",)).select_related("author").get(pk=p.pk), t


@transaction.atomic
def remove(user, space, uid, reason):
    """A reply, or a whole topic when it's the topic's text. Its author is told why, and it can be put back."""
    here, p, t = _moderated(user, space, uid)
    reason = _reason(reason)
    now = timezone.now()
    _reports(here).filter(post=p).update(closed_at=now, outcome="removed")  # never those they may not see
    if p.removed_at:
        if here.above:
            Post.objects.filter(pk=p.pk).update(removed_above=True)
        return t
    Post.objects.filter(pk=p.pk).update(removed_at=now, removed_above=here.above)
    if p.first:
        Topic.objects.filter(pk=t.pk).update(removed_at=now)
    _tell(here, p.author, "removed", p, reason)
    _log(here, "removed topic" if p.first else "removed reply", t, p.author, reason)
    return t


@transaction.atomic
def restore(user, space, uid):
    here, p, t = _moderated(user, space, uid)
    if p.author and p.author.user_id == user.pk:
        raise Refused("Another moderator has to put your own post back.")
    if p.removed_above and not here.above:
        raise _overruled(here)
    if p.removed_at:
        Post.objects.filter(pk=p.pk).update(removed_at=None, removed_above=False)
        if p.first:
            Topic.objects.filter(pk=t.pk).update(removed_at=None)
        _tell(here, p.author, "restored", p)
        _log(here, "restored topic" if p.first else "restored reply", t, p.author)
    return t


@transaction.atomic
def mark(user, space, topic_uid, what, on):
    """Pin or close a topic, or undo that."""
    here = _moderator(user, space)
    t = Topic.objects.select_for_update().filter(space=space, uid=topic_uid).first()
    if t is None or here.case and t.pk not in here.case[0] or what not in ("pinned", "locked"):
        raise NoEntry
    if getattr(t, what) != on:
        Topic.objects.filter(pk=t.pk).update(**{what: on})
        _log(here, {"pinned": ("unpinned", "pinned"), "locked": ("reopened", "closed")}[what][on], t)


def told(here, rows):
    """Their notices, for the page. Whoever runs the space reads what those above decided about them, and not why: it could give away a report or who
    sent it. They can ask. An answer is written to them."""
    rows = list(rows)
    if here.moderator and not here.above:
        for n in rows:
            if n.above and n.kind != "answer":
                n.text = ""
    return rows


def _reports(here):
    """The open ones this moderator may see: never those about themselves, and those that went past whoever runs the space only from above."""
    rows = Report.objects.filter(space=here.space, closed_at__isnull=True).exclude(author__user=here.user)
    if here.case:
        rows = rows.filter(pk__in=here.case[1])
    return rows if here.above else rows.filter(upward=False)


def reported_posts(here):
    return _reports(here).order_by().values("post").distinct().count()


def open_reports(here):
    """[{key, post, author, text, reports, seen}], one for each post. A post that is gone since still has the text that was reported."""
    out = {}
    for r in _reports(here).select_related("post__topic", "author", "reporter"):
        x = out.setdefault(r.post_id or f"r{r.pk}", {"post": r.post, "author": r.author, "text": r.text, "reports": [],
                                                     "changed": bool(r.post and r.post.edited_at and r.post.edited_at > r.created_at)})
        x["reports"].append(r)
    return list(out.values())


@transaction.atomic
def dismiss(user, space, pks):
    """Close exactly these reports without doing anything to the post."""
    here = _moderator(user, space)
    rows = _reports(here).filter(pk__in=pks).select_for_update(of=("self",))
    for r in {(r.post_id, r.upward): r for r in rows.select_related("post__topic", "author")}.values():
        _log(here, "dismissed report", r.post.topic if r.post else None, r.author, above=r.upward)
    rows.update(closed_at=timezone.now(), outcome="dismissed")


@transaction.atomic
def pass_up(user, space, pks):
    """Whoever runs the space hands exactly these reports to those above them (Kind.above_name). From then on they see no more of them."""
    here = _moderator(user, space)
    if here.above or not here.kind.above_name(space):
        raise NoEntry
    rows = _reports(here).filter(pk__in=pks).select_for_update(of=("self",))
    for r in {r.post_id: r for r in rows.select_related("post__topic", "author")}.values():
        _log(here, "passed on report", r.post.topic if r.post else None, r.author)
    if rows.update(upward=True, alerted_at=None):
        transaction.on_commit(lambda: alert(space, True), robust=True)


def times_reported(here, m):
    """None on somebody's own page: nobody learns that they were reported. Who looks into a case sees the number in that case only."""
    if m.user_id == here.user.pk:
        return None
    rows = m.reported.filter(pk__in=here.case[1]) if here.case else m.reported
    return (rows if here.above else rows.filter(upward=False)).values("post").distinct().count()


def limits_of(here, m):
    """(the one in force, the latest ones). A limit belongs to no report, so somebody with a case can't be shown whether it's about that. They only
    find out that one is in force and until when, because they can end or replace it: never why, by whom, or that there were others. Whoever runs the
    space finds out the same about one from above while it's in force, and that it's from above. Afterwards there is no trace of it."""
    now = limit_of(m)
    if here.case is None and here.above:
        return now, list(m.restrictions.all()[:20])
    if here.case is None:
        if now and now.above:
            now.reason = ""
        return now, list(m.restrictions.filter(above=False)[:20])
    if now:
        now.reason = ""
    return now, []


def log_of(here):
    """What moderators did, without reports about the one who reads it. Whoever runs the space reads of those above only what came of it (OUTCOMES,
    Kind.outcomes): never why, about whom, or anything about a limit, a warning or a name. Who did it is asked too, not only the mark on the line: a
    line without its mark, or by an account that is gone, counts as from above."""
    rows = Action.objects.filter(space=here.space).exclude(action__in=("dismissed report", "passed on report"), member__user=here.user)
    if here.case:
        rows = rows.filter(topic__in=here.case[0])
    others = [] if here.above else [None, *(u.pk for u in User.objects.filter(pk__in=rows.order_by().values("by")) if here.kind.above(u, here.space))]
    if not here.above:
        rows = rows.exclude(Q(Q(above=True) | Q(by=None) | Q(by__in=others[1:])) & ~Q(action__in=(*OUTCOMES, *here.kind.outcomes)))
    rows = list(rows.select_related("by", "topic", "member")[:30])
    for a in rows:
        a.who = here.kind.moderator_name(a.by, here.space) if a.by else ""
        if not here.above and (a.above or a.by_id in others):
            a.who, a.detail, a.member = here.kind.above_name(here.space), "", None
    return rows


def removed_topics(here):
    rows = Topic.objects.filter(space=here.space, removed_at__isnull=False).order_by("-removed_at")
    return (rows.filter(pk__in=here.case[0]) if here.case else rows)[:20]


def member_of(here, uid):
    m = Member.objects.filter(space=here.space, uid=uid).select_related("user").first()
    if m is None or here.case and not (m.posts.filter(topic__in=here.case[0]).exists() or m.reported.filter(pk__in=here.case[1]).exists()):
        raise NoEntry
    return m


def posts_by(here, m):
    rows = m.posts.select_related("topic").order_by("-created_at")
    return (rows.filter(topic__in=here.case[0]) if here.case else rows)[:20]


def _limited(here, member_uid):
    """The member, locked. A moderator decides nothing about another moderator or themselves."""
    m = Member.objects.select_for_update(of=("self",)).get(pk=member_of(here, member_uid).pk)
    if here.kind.moderates(m.user, here.space):
        raise Refused("That's a moderator.")
    if (limit := limit_of(m)) and limit.above and not here.above:
        raise _overruled(here)
    return m


@transaction.atomic
def restrict(user, space, member_uid, kind, days, reason):
    """Replaces a limit that is in force. A warning only tells the member and leaves everything as it is."""
    here = _moderator(user, space)
    m = _limited(here, member_uid)
    if kind == WARN[0]:
        reason = _reason(reason)
        _tell(here, m, "warned", text=reason)
        _log(here, "warned member", None, m, reason)
        return
    if kind not in dict(Restriction.KINDS) or days not in LENGTHS:
        raise Refused("Choose what to limit and for how long.")
    reason, now = _reason(reason), timezone.now()
    m.restrictions.filter(lifted_at__isnull=True).update(lifted_at=now)
    Restriction.objects.create(member=m, kind=kind, reason=reason, above=here.above, starts_at=now, until=now + dt.timedelta(days=int(days)) if days else None)
    if kind == "out":
        silence([m])
    _tell(here, m, "limited", text=reason)
    _log(here, "limited member", None, m, f"{dict(Restriction.KINDS)[kind]}, {LENGTHS[days].lower()}: {reason}")


@transaction.atomic
def lift(user, space, member_uid):
    here = _moderator(user, space)
    m = _limited(here, member_uid)
    if limit_of(m):
        m.restrictions.filter(lifted_at__isnull=True).update(lifted_at=timezone.now())
        _tell(here, m, "lifted")
        _log(here, "ended limit", None, m)


@transaction.atomic
def reset_name(user, space, member_uid):
    """For a name that breaks the guidelines. The member can choose another."""
    here = _moderator(user, space)
    m = _limited(here, member_uid)
    if m.left_at is None:
        Member.objects.filter(pk=m.pk).update(name=f"Member {m.uid[:6]}")
        _tell(here, m, "renamed")
        _log(here, "reset name", None, m)


# ---- asking those above --------------------------------------------------------------------------------------------------------

@transaction.atomic
def ask(user, space, text, about=None):
    """Ask those above whoever runs the space (Kind.above_name) to look at a decision, a post or a limit. Works for everybody who joined it, also when they
    can't come in any more, and for whoever runs it. Whoever runs it isn't told, and it leaves no line in the log."""
    kind = kinds.of(space)
    member, notice = asks(user, space), None
    if about:
        notice = decided(member, about)
    text = (text or "").strip()
    if not text or len(text) > ASK_MAX or bad_text(text):
        raise Refused(f"Write what happened as plain text, up to {ASK_MAX} characters.")
    if rate_limited("community-ask", user.pk, 5, 24 * 3600):
        raise Refused("That's a lot in one day. Try again tomorrow.")
    if not kind.asked(space, member, notice, text):
        raise Refused("That couldn't be sent just now. Try again in a while.")


def asks(user, space):
    """Their member row, or None for whoever runs it. NoEntry for everybody else, and where nobody stands above."""
    kind = kinds.of(space)
    if not kind.above_name(space):
        raise NoEntry
    member = Member.objects.filter(space=space, user=user, left_at__isnull=True).first()
    runs = kind.moderates(user, space) and not kind.above(user, space)
    if not runs and member is None:
        raise NoEntry
    return None if runs else member


def decided(member, pk):
    """The notice of a decision about them, by its number."""
    found = Notice.objects.filter(pk=pk, member=member, kind__in=DECISIONS).select_related("post__topic").first() if member else None
    if found is None:
        raise NoEntry
    return found


@transaction.atomic
def answer(space, member_uid, text):
    """What those above say to a member who asked."""
    m = Member.objects.filter(space=space, uid=member_uid, left_at__isnull=True).first()
    if m is None:
        raise NoEntry
    Notice.objects.create(member=m, kind="answer", text=_reason(text), above=True)


def answers(user, space):
    """For somebody who can't open the page with their notices."""
    return Notice.objects.filter(member__space=space, member__user=user, member__left_at__isnull=True, kind="answer")[:3]


# ---- now and then --------------------------------------------------------------------------------------------------------------

def tidy(now=None):
    """What is kept only for a while (docs/COMMUNITY.md has the whole list), and emails about reports that are due. What an open report is about stays
    until it's closed."""
    now = now or timezone.now()
    for space, upward in Report.objects.filter(closed_at__isnull=True).order_by().values_list("space", "upward").distinct():
        alert(Space(pk=space), upward, now)
    reported = Post.objects.filter(reports__closed_at__isnull=True, reports__isnull=False)
    old = Topic.objects.filter(removed_at__lt=now - KEEP_REMOVED).exclude(pk__in=reported.values("topic"))
    for pk in old.values_list("pk", flat=True):
        with transaction.atomic():
            for t in old.select_for_update().filter(pk=pk):  # not if it was put back meanwhile
                t.delete()
    replies = Post.objects.filter(first=False, removed_at__lt=now - KEEP_REMOVED).exclude(pk__in=reported.values("pk"))
    for pk in replies.order_by().values_list("topic", flat=True).distinct():
        with transaction.atomic():
            Topic.objects.select_for_update().filter(pk=pk).first()
            replies.filter(topic=pk).delete()
            _sweep([pk])
    Restriction.objects.filter(Q(lifted_at__lt=now - KEEP_LIMITS) | Q(until__lt=now - KEEP_LIMITS)).delete()
    Notice.objects.filter(created_at__lt=now - KEEP_NOTICES).delete()
    ReplyAddress.objects.filter(Q(created_at__lt=now - KEEP_ADDRESSES) | Q(member__emails=False) | Q(member__texts=False)).delete()
    Received.objects.filter(at__lt=now - 2 * KEEP_ADDRESSES).delete()
    Report.objects.filter(closed_at__lt=now - KEEP_REPORTS).delete()
    Action.objects.filter(at__lt=now - KEEP_ACTIONS).delete()
    slot = int(now.timestamp()) // 900 % 96  # of the day's quarter hours
    for space in Space.objects.filter(members__left_at__isnull=True).distinct():
        rows, kind = Member.objects.filter(space=space), kinds.of(space)
        if kind.watched and space.is_open and kind.works(space):  # each of them once a day
            rows = rows.annotate(slot=F("pk") % 96).filter(slot=slot)
        silence_away(rows)
    for m in Member.objects.filter(left_at__isnull=False):
        with transaction.atomic():
            m = Member.objects.select_for_update().filter(pk=m.pk, left_at__isnull=False).first()
            if m and not limit_of(m) and not m.posts.exists() and not m.reported.filter(closed_at__isnull=True).exists():
                m.delete()
    for kind in kinds.all_kinds():
        kind.tidy(now)
