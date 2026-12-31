"""New replies with what was written, for members who asked for that, in an email they can answer (docs/COMMUNITY.md, "Answering by email"). One email
for each topic. What comes back is in inbound.py."""
import datetime as dt
import hashlib
import secrets
from functools import partial

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from accounts.models import EmailDelivery

from . import kinds, services
from .models import Member, Notice, ReplyAddress, Topic

EACH_A_DAY = 5  # to one member
MOST, LONGEST = 5, 1500  # replies in one email, and characters of each
KIND = "community_text"
MARK = "Write your answer above this line"
# Asks other mail programs not to answer by themselves
QUIET = {"Auto-Submitted": "auto-generated", "X-Auto-Response-Suppress": "All"}


is_on = services.by_mail_on


def waiting(member):
    """New replies that no email has told of."""
    return services.unseen(member).filter(kind="reply", mailed_at__isnull=True, created_at__gt=member.emailed_at or member.joined_at)


def room(member):
    """How many more of these may go to this member now."""
    today = EmailDelivery.objects.filter(kind=KIND, sent_at__gt=timezone.now() - dt.timedelta(days=1))
    return max(0, min(EACH_A_DAY - today.filter(user=member.user).count(), settings.P12_REPLY_EMAILS_A_DAY - today.count()))


def hashed(value):
    return hashlib.sha256(value.encode()).hexdigest()


def account(user):
    """The account's address as it is confirmed now. Another address, or the same one confirmed again, gives another value."""
    return hashed(f"{user.pk}|{user.email.strip().lower()}|{user.email_verified_at.isoformat()}") if user.is_active and user.email_verified_at else ""


def ready(member):
    """What of `waiting` may go out with its text: only what its author wrote after they agreed to that. The rest is only ever counted."""
    return waiting(member).filter(post__mailable=True)


def hold(member_pk):
    """Inside a transaction: this member as they are now, held until its end, or None when they don't have this any more. Turning it off, losing access
    or changing the address waits for us, or we find it done. Lock order: Space, Member, User."""
    found = Member.objects.select_related("space", "user").filter(pk=member_pk).first()
    if found is None or not is_on():
        return None
    try:
        services.enter(found.user, found.space, lock=True)
    except (services.NoEntry, services.NotJoined, services.ShutOut):
        return None
    m = Member.objects.select_related("space").get(pk=member_pk)
    user = type(found.user).objects.select_for_update(no_key=True, of=("self",)).select_related("profile").filter(pk=m.user_id).first()
    if user is None or not account(user) or account(user) != account(found.user) or not (m.emails and m.texts):
        return None
    m.user = user
    return m


@transaction.atomic
def _allow(member_pk, topic_pk):
    """Right before an email goes out, with everything asked again: what it may say, and the address to answer to. None: nothing may."""
    m = hold(member_pk)
    topic = m and Topic.objects.select_for_update().filter(pk=topic_pk, space=m.space, removed_at__isnull=True).first()  # deleting, removing and changing a post waits
    if not topic:
        return None
    new = list(ready(m).filter(post__topic=topic).order_by("created_at", "pk"))
    if not new:
        return None
    key, (kind, space) = secrets.token_hex(20), (kinds.of(m.space), m.space)  # lower case letters and digits, because mail programs may change the case
    row = ReplyAddress.objects.create(member=m, topic=topic, key_hash=hashed(key), account_hash=account(m.user))
    first = topic.posts.filter(first=True).first()
    replies = [{"name": n.post.author.name or "Former member" if n.post.author else "Former member", "text": n.post.text[:LONGEST], "cut": len(n.post.text) > LONGEST} for n in new[:MOST]]
    return m.user, row, [n.pk for n in new], {
        "reply_to": [f"reply-{key}@{settings.P12_REPLY_DOMAIN}"], "headers": QUIET, "replies": replies, "more": len(new) - len(replies), "mark": MARK,
        "topic": topic.title if first and (first.mailable or first.author_id == m.pk) else "",  # a title is its author's words too
        "until": m.user.profile.local_now() + services.KEEP_ADDRESSES, "link": kind.address(space, "topic", m.user, topic.uid), "settings_link": kind.address(space, "settings", m.user)}


def send(member, claim, deliver):
    """The topic that waited longest. The next one comes with the next reminders, 15 minutes later. Nothing of what it says is kept for a later try: each
    try asks everything again."""
    rows = list(ready(member).order_by("created_at", "pk").values_list("post__topic", "pk"))
    if not rows:
        return 0
    topic = rows[0][0]
    d = claim(member.user, KIND, f"community-text:{member.pk}:{max(pk for t, pk in rows if t == topic)}")
    allowed = _allow(member.pk, topic) if d else None
    if allowed is None:
        return 0
    d.user, row, told, facts = allowed
    if not deliver(d, "community_texts", "New replies in the community", own=partial(kinds.of(member.space).letter, space=member.space, what="texts"), **facts):
        row.delete()
        return 0
    Notice.objects.filter(pk__in=told).update(mailed_at=timezone.now())
    return 1


def found(key):
    """The address row of this key, if there is one. Whether it still counts is asked by `answered`, right before posting."""
    return ReplyAddress.objects.filter(key_hash=hashed(key), created_at__gt=timezone.now() - services.KEEP_ADDRESSES).first()


def answered(row):
    """Inside a transaction, right before an answer is posted: (member, topic) as they are now, held until its end, or None. The address must be there
    still, not too old, and made for the account's address as it's confirmed now."""
    m = hold(row.member_id)
    now = m and ReplyAddress.objects.select_for_update(of=("self",)).select_related("topic").filter(
        pk=row.pk, member=m, account_hash=account(m.user), created_at__gt=timezone.now() - services.KEEP_ADDRESSES).first()
    return (m, now.topic) if now else None
