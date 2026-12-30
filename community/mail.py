"""At most one email a day to a member who asked for them, and it only says how many new replies there are (docs/COMMUNITY.md)."""
from functools import partial

from django.utils import timezone

from . import kinds, services
from .models import Member


def send(claim, deliver, quiet):
    """Called by send_reminders with its own way to send each thing once. `quiet(local time)`: not now."""
    sent = 0
    for m in Member.objects.filter(emails=True, left_at__isnull=True, user__is_active=True, user__email_verified_at__isnull=False,
                                   notices__seen_at__isnull=True, notices__isnull=False).select_related("user__profile", "space").distinct():
        local, now = m.user.profile.local_now(), timezone.now()
        if quiet(local.time()):
            continue
        try:
            services.enter(m.user, m.space)  # nothing for somebody who can't open it any more
        except (services.NoEntry, services.NotJoined, services.ShutOut):
            continue
        count = services.unseen(m).filter(kind="reply", created_at__gt=m.emailed_at or m.joined_at).count()
        if not count:
            continue
        kind = kinds.of(m.space)
        d = claim(m.user, "community", f"community:{m.pk}:{local.date().isoformat()}")
        if d and deliver(d, "community", "New replies in the community", own=partial(kind.email, space=m.space), count=count, title=kind.title(m.space),
                         link=kind.address(m.space, "notices", m.user), settings_link=kind.address(m.space, "settings", m.user)):
            Member.objects.filter(pk=m.pk).update(emailed_at=now)
            sent += 1
    return sent
