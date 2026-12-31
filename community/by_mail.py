"""New replies with what was written, for members who asked for that, in an email they can answer (docs/COMMUNITY.md, "Answering by email"). One email
for each topic. What comes back is in inbound.py."""
import datetime as dt
import hashlib
import secrets
from functools import partial

from django.conf import settings
from django.utils import timezone

from accounts.models import EmailDelivery

from . import kinds, services
from .models import Member, Notice, ReplyAddress

EACH_A_DAY = 5  # to one member
MOST, LONGEST = 5, 1500  # replies in one email, and characters of each
KIND = "community_text"
MARK = "Write your answer above this line"
# Asks other mail programs not to answer by themselves
QUIET = {"Auto-Submitted": "auto-generated", "X-Auto-Response-Suppress": "All"}


def is_on():
    return bool(settings.P12_REPLY_DOMAIN and settings.P12_REPLY_API_KEY and settings.P12_REPLY_WEBHOOK_SECRET)


def waiting(member):
    """New replies that no email has told of."""
    return services.unseen(member).filter(kind="reply", mailed_at__isnull=True, created_at__gt=member.emailed_at or member.joined_at)


def room(member):
    """How many more of these may go to this member now."""
    today = EmailDelivery.objects.filter(kind=KIND, sent_at__gt=timezone.now() - dt.timedelta(days=1))
    return max(0, min(EACH_A_DAY - today.filter(user=member.user).count(), settings.P12_REPLY_EMAILS_A_DAY - today.count()))


def hashed(value):
    return hashlib.sha256(value.encode()).hexdigest()


def address(member, topic):
    """A new address for one email. Lower case letters and digits, because mail programs may change the case."""
    key = secrets.token_hex(20)
    return ReplyAddress.objects.create(member=member, topic=topic, key_hash=hashed(key)), f"reply-{key}@{settings.P12_REPLY_DOMAIN}"


def send(member, claim, deliver):
    """The topic that waited longest. The next one comes with the next reminders, 15 minutes later."""
    rows = waiting(member).order_by("created_at", "pk")
    first = rows.first()
    if first is None:
        return 0
    topic = first.post.topic
    new = list(rows.filter(post__topic=topic))
    d = claim(member.user, KIND, f"community-text:{member.pk}:{new[-1].pk}")
    if not d:
        return 0
    space = member.space
    kind = kinds.of(space)
    row, reply_to = address(member, topic)
    replies = [{"name": n.post.author.name or "Former member" if n.post.author else "Former member", "text": n.post.text[:LONGEST], "cut": len(n.post.text) > LONGEST} for n in new[:MOST]]
    if not deliver(d, "community_texts", "New replies in the community", own=partial(kind.letter, space=space, what="texts"), reply_to=[reply_to], headers=QUIET, topic=topic.title,
                   replies=replies, more=len(new) - len(replies), mark=MARK, until=member.user.profile.local_now() + services.KEEP_ADDRESSES, link=kind.address(space, "topic", member.user, topic.uid),
                   settings_link=kind.address(space, "settings", member.user)):
        row.delete()
        return 0
    Notice.objects.filter(pk__in=[n.pk for n in new]).update(mailed_at=timezone.now())
    return 1


def valid(key):
    """The address row of this key, if it can still be answered."""
    row = ReplyAddress.objects.filter(key_hash=hashed(key), created_at__gt=timezone.now() - services.KEEP_ADDRESSES).select_related("member__user__profile", "member__space", "topic").first()
    return row if row and still(row) else None


def still(row):
    """Asked again when the answer is posted."""
    return ReplyAddress.objects.filter(pk=row.pk).exists() and Member.objects.filter(pk=row.member_id, emails=True, texts=True, left_at__isnull=True).exists()
