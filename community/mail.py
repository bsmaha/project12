"""At most one email a day to a member who asked for them, and it only says how many new replies and announcements there are (docs/COMMUNITY.md).
Who asked for the text of replies gets those by_mail.py, and here only what is above its limits."""
from functools import partial

from django.db.models import Exists, OuterRef, Q
from django.db.models.functions import Coalesce
from django.utils import timezone

from . import by_mail, kinds, services
from .models import Member, Notice, Topic


def send(claim, deliver, quiet):
    """Called by send_reminders with its own way to send each thing once. `quiet(local time)`: not now."""
    sent = 0
    since = Coalesce(OuterRef("emailed_at"), OuterRef("joined_at"))  # only who may have something new is asked for the rest
    replies = Exists(Notice.objects.filter(member=OuterRef("pk"), kind="reply", seen_at__isnull=True, mailed_at__isnull=True, created_at__gt=since))
    topics = Exists(Topic.objects.filter(space=OuterRef("space"), category=kinds.ANNOUNCEMENTS, mail=True, removed_at__isnull=True, created_at__gt=since))
    for m in Member.objects.filter(Q(emails=True) & replies | Q(news=True) & topics, left_at__isnull=True, user__is_active=True, user__email_verified_at__isnull=False).select_related("user__profile", "space"):
        local, now = m.user.profile.local_now(), timezone.now()
        if quiet(local.time()):
            continue
        try:
            services.enter(m.user, m.space)  # nothing for somebody who can't open it any more
        except (services.NoEntry, services.NotJoined, services.ShutOut):
            continue
        count = by_mail.waiting(m).count() if m.emails else 0
        news = services.news(m).count() if m.news else 0
        if count and m.texts and by_mail.is_on():
            left, only_counted = by_mail.room(m), by_mail.waiting(m).filter(post__mailable=False).exists()  # its author didn't agree to more
            if left:
                sent += by_mail.send(m, claim, deliver)
            if left and not news and not only_counted:  # the others come with the next runs
                continue
            count = by_mail.waiting(m).count()
        if not count and not news:
            continue
        kind = kinds.of(m.space)
        d = claim(m.user, "community", f"community:{m.pk}:{local.date().isoformat()}")
        if d and deliver(d, "community", "New replies in the community" if count else "An announcement in the community", own=partial(kind.email, space=m.space), count=count, news=news, title=kind.title(m.space),
                         link=kind.address(m.space, "notices" if count else "home", m.user), settings_link=kind.address(m.space, "settings", m.user)):
            Member.objects.filter(pk=m.pk).update(emailed_at=now)
            sent += 1
    return sent
