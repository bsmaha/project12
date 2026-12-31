"""The community (#87, docs/COMMUNITY.md). A Space is one community with its own members, names, posts and moderators. Nothing in one can
be reached from another. Nothing here reads or holds workouts, health, meals, photos or any other private entry."""
import secrets
import string
import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils import timezone


def make_uid():
    """What addresses in the app show. Row numbers would tell how many there are."""
    return "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(12))  # never a leading "-", which a command would read as an option


class Space(models.Model):
    """`kind` says whose rules decide who comes in and who moderates (kinds.py). `ref` is what it belongs to, for kinds with more than one."""

    uid = models.SlugField(max_length=16, unique=True, default=make_uid)
    kind = models.CharField(max_length=20)
    ref = models.CharField(max_length=40, blank=True)
    is_open = models.BooleanField(default=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["kind", "ref"], name="community_one_space_each")]
        permissions = [("moderate", "Can moderate the members' community")]

    def __str__(self):
        return f"{self.kind} {self.ref}".strip()


class Member(models.Model):
    """One person in one space, by the name they chose there. It exists only after they said yes to the guidelines and their age."""

    LOOKS = [("blue", "Blue"), ("green", "Green"), ("brown", "Brown"), ("red", "Red"), ("ink", "Black")]
    space = models.ForeignKey(Space, on_delete=models.CASCADE, related_name="members")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="community_members")
    uid = models.SlugField(max_length=16, unique=True, default=make_uid)
    name = models.CharField(max_length=40, blank=True)  # empty after leaving, when the row is kept for posts they left there, a restriction or an open report
    look = models.CharField(max_length=8, choices=LOOKS, default="blue")
    emails = models.BooleanField(default=False)
    texts = models.BooleanField(default=False)  # emails about replies have what was written and can be answered (by_mail.py). Counts only while `emails` is on
    news = models.BooleanField(default=False)  # emails about announcements
    emailed_at = models.DateTimeField(null=True, blank=True)  # what is older was counted in an email, or came before they asked for them
    guidelines = models.CharField(max_length=20)  # the version they agreed to
    sharing = models.CharField(max_length=20, blank=True)  # may others get their posts by email: the version of the question they said yes to, "no", or "" (not asked)
    shared_at = models.DateTimeField(null=True, blank=True)  # when they answered
    adult_at = models.DateTimeField(null=True, blank=True)  # when they said that they are 18 or older, together with that version
    joined_at = models.DateTimeField(default=timezone.now)
    left_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["space", "user"], name="community_one_member_each"),
            models.UniqueConstraint("space", Lower("name"), condition=~Q(name=""), name="community_one_of_each_name")]


class Topic(models.Model):
    """The title and the state of a discussion. Its text is its first Post."""

    space = models.ForeignKey(Space, on_delete=models.CASCADE, related_name="topics")
    uid = models.SlugField(max_length=16, unique=True, default=make_uid)
    category = models.CharField(max_length=20)
    title = models.CharField(max_length=120)
    pinned = models.BooleanField(default=False)
    mail = models.BooleanField(default=True)  # an announcement: also counts in the email of those who asked for that
    locked = models.BooleanField(default=False)
    removed_at = models.DateTimeField(null=True, blank=True)  # by a moderator, together with everything in it
    created_at = models.DateTimeField(default=timezone.now)
    last_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-pinned", "-last_at", "-pk"]
        indexes = [models.Index(fields=["space", "-pinned", "-last_at"], name="community_topic_order")]


class Post(models.Model):
    """What somebody wrote: the text of a topic (`first`) or a reply. Replies are one level deep."""

    topic = models.ForeignKey(Topic, on_delete=models.CASCADE, related_name="posts")
    author = models.ForeignKey(Member, null=True, on_delete=models.SET_NULL, related_name="posts")  # none once its author deleted it or left
    uid = models.SlugField(max_length=16, unique=True, default=make_uid)
    form_key = models.UUIDField(default=uuid.uuid4)  # one per form, so a second tap adds nothing
    first = models.BooleanField(default=False)
    text = models.TextField(blank=True)
    by_mail = models.BooleanField(default=False)  # it came by email (inbound.py). Only its author sees that
    mailable = models.BooleanField(default=False)  # when it was written, its author had agreed that others may get it by email. Later it can only be taken back
    created_at = models.DateTimeField(default=timezone.now)
    edited_at = models.DateTimeField(null=True, blank=True)
    removed_at = models.DateTimeField(null=True, blank=True)  # by a moderator
    removed_above = models.BooleanField(default=False)  # by one who stands above whoever runs the space (Kind.above)

    class Meta:
        ordering = ["-first", "created_at", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["topic"], condition=Q(first=True), name="community_one_first_post"),
            models.UniqueConstraint(fields=["author", "form_key"], name="community_post_sent_once")]


class Reaction(models.Model):
    KINDS = [("helpful", "Helpful"), ("done", "Well done"), ("same", "Same here")]
    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name="reactions")
    member = models.ForeignKey(Member, on_delete=models.CASCADE, related_name="+")
    kind = models.CharField(max_length=8)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["post", "member", "kind"], name="community_reaction_once")]


class Follow(models.Model):
    """New replies in this topic make a notice. Writing in a topic starts it, and the member can stop it."""

    topic = models.ForeignKey(Topic, on_delete=models.CASCADE, related_name="follows")
    member = models.ForeignKey(Member, on_delete=models.CASCADE, related_name="follows")
    on = models.BooleanField(default=True)  # a stopped one is kept, so that writing again doesn't start it

    class Meta:
        constraints = [models.UniqueConstraint(fields=["topic", "member"], name="community_follow_once")]


class Notice(models.Model):
    """Something for one member to see in the app. An email says how many there are, or what the replies say to whoever asked for that."""

    KINDS = [("reply", "Reply"), ("removed", "Removed"), ("restored", "Restored"), ("limited", "Limited"), ("lifted", "Limit ended"), ("warned", "Warning"), ("renamed", "Name reset"),
             ("answer", "Answer")]
    member = models.ForeignKey(Member, on_delete=models.CASCADE, related_name="notices")
    kind = models.CharField(max_length=8, choices=KINDS)
    post = models.ForeignKey(Post, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    text = models.CharField(max_length=300, blank=True)  # a moderator's reason
    above = models.BooleanField(default=False)  # decided by one who stands above whoever runs the space (Kind.above)
    created_at = models.DateTimeField(default=timezone.now)
    seen_at = models.DateTimeField(null=True, blank=True)
    mailed_at = models.DateTimeField(null=True, blank=True)  # its text went out in an email

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [models.UniqueConstraint(fields=["member", "post"], condition=Q(kind="reply"), name="community_reply_notice_once")]


class Block(models.Model):
    """`member` doesn't want to see `other`. Private: nobody is told, and moderators don't see it."""

    member = models.ForeignKey(Member, on_delete=models.CASCADE, related_name="blocks")
    other = models.ForeignKey(Member, on_delete=models.CASCADE, related_name="+")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["member", "other"], name="community_block_once"),
                       models.CheckConstraint(condition=~Q(member=models.F("other")), name="community_block_not_self")]


class Restriction(models.Model):
    """A moderator's limit on one member of one space. The rest of the app stays as it is."""

    KINDS = [("read", "Can read, not write"), ("out", "Can't open the community")]
    member = models.ForeignKey(Member, on_delete=models.CASCADE, related_name="restrictions")
    kind = models.CharField(max_length=4, choices=KINDS)
    reason = models.CharField(max_length=300)  # the member reads it
    starts_at = models.DateTimeField(default=timezone.now)
    until = models.DateTimeField(null=True, blank=True)  # none: until a moderator ends it
    above = models.BooleanField(default=False)  # set by one who stands above whoever runs the space (Kind.above)
    lifted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-starts_at"]


class Report(models.Model):
    """One member's report of one post, with the text as it was then. Moderators see the reports of a post together."""

    REASONS = [("abuse", "Rude or harassing"), ("danger", "Dangerous advice or medical claims"), ("private", "Someone's private details"),
               ("spam", "Spam or advertising"), ("underage", "Might be under 18"), ("other", "Something else")]
    space = models.ForeignKey(Space, on_delete=models.CASCADE, related_name="reports")
    post = models.ForeignKey(Post, null=True, on_delete=models.SET_NULL, related_name="reports")
    author = models.ForeignKey(Member, on_delete=models.CASCADE, related_name="reported")  # whose post it was
    reporter = models.ForeignKey(Member, null=True, on_delete=models.SET_NULL, related_name="+")
    reason = models.CharField(max_length=8, choices=REASONS)
    detail = models.CharField(max_length=400, blank=True)
    text = models.TextField(blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    closed_at = models.DateTimeField(null=True, blank=True)
    outcome = models.CharField(max_length=20, blank=True)
    upward = models.BooleanField(default=False)  # about somebody who moderates there, or sent past whoever runs the space: they never see or close it
    alerted_at = models.DateTimeField(null=True, blank=True)  # when an email about the open ones last went out

    class Meta:
        ordering = ["created_at", "pk"]
        constraints = [models.UniqueConstraint(fields=["post", "reporter"], condition=Q(closed_at__isnull=True), name="community_one_open_report")]


class Action(models.Model):
    """What a moderator did, and when. Only ever added to; it never holds what a member wrote."""

    space = models.ForeignKey(Space, on_delete=models.CASCADE, related_name="actions")
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    action = models.CharField(max_length=20)
    topic = models.ForeignKey(Topic, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    member = models.ForeignKey(Member, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    detail = models.CharField(max_length=300, blank=True)
    above = models.BooleanField(default=False)  # about a report that whoever runs the space isn't told of
    at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-at", "-pk"]


class ReplyAddress(models.Model):
    """An address that one email about a topic can be answered to. It's good for one member, in one topic, and from the very address that the email went
    to, as it was confirmed then (inbound.py). Only hashes are kept."""

    member = models.ForeignKey(Member, on_delete=models.CASCADE, related_name="reply_addresses")
    topic = models.ForeignKey(Topic, on_delete=models.CASCADE, related_name="+")
    key_hash = models.CharField(max_length=64, unique=True)
    account_hash = models.CharField(max_length=64)  # the account's address and when it was confirmed (by_mail.account)
    created_at = models.DateTimeField(default=timezone.now)


class Received(models.Model):
    """An email that was dealt with, so that the same one never counts twice. Only a hash of its number: not who sent it or what it says."""

    key_hash = models.CharField(max_length=64, unique=True)
    at = models.DateTimeField(default=timezone.now)
