"""Opt-in daily reminders and Monday summaries. Cron runs this every 15 minutes under flock.

There is one reminder email a day at most. It names the day's workout (workout reminders on, plan not paused) and only
counts entries from optional features that are on with reminders on; what those entries are never goes in an email.

Idempotent: EmailDelivery.key is unique per user/kind/local date, claimed before sending, so overlapping runs or retries
never send twice. A failed send is retried on later runs, at most 3 attempts. No health details in any email.
"""
import datetime as dt

from django.core.management.base import BaseCommand
from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef, Q
from django.urls import reverse
from django.utils import timezone

from accounts import emails
from accounts.models import EmailDelivery, Profile
from community import mail as community_mail, services as community
from measurements.services import extend_due
from training.models import ScheduledSession
from training.planner import withdraw_full_body
from training.stages import full_body_released
from wellness import exchange
from wellness.models import ModuleSetting
from wellness.services import planned_for_reminder

MAX_ATTEMPTS = 3
QUIET_START, QUIET_END = dt.time(21, 30), dt.time(5, 0)


def claim(user, kind, key):
    try:
        with transaction.atomic():
            return EmailDelivery.objects.create(user=user, kind=kind, key=key)
    except IntegrityError:
        d = EmailDelivery.objects.get(key=key)
        return d if d.sent_at is None and d.attempts < MAX_ATTEMPTS else None


def deliver(d, template, subject, own=None, **ctx):
    """`own(user, **ctx)` may send it another way and answer True."""
    d.attempts += 1
    try:
        if not (own and own(d.user, **ctx)):
            emails.send_optional(template, d.user, subject, **ctx)
        d.sent_at = timezone.now()
        d.last_error = ""
    except Exception as e:  # noqa: BLE001 - recorded, retried next run
        d.last_error = type(e).__name__
    d.save(update_fields=["attempts", "sent_at", "last_error"])
    return d.sent_at is not None


class Command(BaseCommand):
    help = "Send due reminder and weekly summary emails."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, dry_run=False, **opts):
        sent = 0
        if not dry_run:
            extend_due()  # keeps repeat measurement reminders written ahead
            exchange.forget_previews(older_than=exchange.KEEP_PREVIEW)
        settings_link = emails.absolute(reverse("settings_reminders"))
        workouts_on = Q(reminder_enabled=True, paused_at__isnull=True)
        entries_on = Exists(ModuleSetting.objects.filter(user=OuterRef("user"), enabled=True, reminders=True))
        # Asked once for everybody, because this runs 96 times a day and mostly has nothing to say. Three days, because
        # it isn't the same day everywhere.
        days = [timezone.now().date() + dt.timedelta(days=n) for n in (-1, 0, 1)]
        told = set(EmailDelivery.objects.filter(kind__in=("reminder", "weekly"), sent_at__isnull=False,
                                                created_at__gt=timezone.now() - dt.timedelta(days=2)).values_list("key", flat=True))
        planned = set(ScheduledSession.objects.filter(date__in=days, status="planned", started_at__isnull=True).values_list("user", "date"))
        counted = set(ModuleSetting.objects.filter(enabled=True, reminders=True).values_list("user", flat=True))
        for p in Profile.objects.filter(workouts_on | Q(entries_on), onboarded_at__isnull=False,
                                        user__is_active=True, user__email_verified_at__isnull=False).select_related("user"):
            now = p.local_now()
            if now.time() >= QUIET_START or now.time() < QUIET_END or now.time() < p.reminder_time:
                continue
            day = now.date()
            workouts = p.reminder_enabled and p.paused_at is None
            key = f"reminder:{p.user_id}:{day.isoformat()}"
            s, entries = None, 0
            if key not in told:
                if workouts and not dry_run:
                    withdraw_full_body(p.user)  # never announce a session this server doesn't prescribe
                if workouts and ((p.user_id, day) in planned or not full_body_released()):  # what was just withdrawn may have another one now
                    s = ScheduledSession.objects.filter(user=p.user, date=day, status="planned", started_at__isnull=True).first()
                entries = planned_for_reminder(p.user, day) if p.user_id in counted else 0
            if s is not None or entries:
                if dry_run:
                    self.stdout.write(f"would remind user {p.user_id}")
                else:
                    d = claim(p.user, "reminder", key)
                    if d and deliver(d, "reminder", "Today's Project12 session" if s else "Your day in Project12",
                                     title=s.title if s else "", minutes=s.minutes if s else 0, entries=entries,
                                     link=emails.absolute(reverse("today")), settings_link=settings_link):
                        sent += 1
            if workouts and day.weekday() == 0 and f"weekly:{p.user_id}:{day.isoformat()}" not in told:
                last = day - dt.timedelta(days=7)
                wk = ScheduledSession.objects.filter(user=p.user, date__gte=last, date__lt=day)
                if wk.exists() and not dry_run:
                    d = claim(p.user, "weekly", f"weekly:{p.user_id}:{day.isoformat()}")
                    if d and deliver(d, "weekly", "Your Project12 week", done=wk.filter(status="completed").count(),
                                     partial=wk.filter(status="partial").count(), planned=wk.count(),
                                     next_planned=ScheduledSession.objects.filter(user=p.user, date__gte=day, date__lt=day + dt.timedelta(days=7)).count(),
                                     link=emails.absolute(reverse("progress")), settings_link=settings_link):
                        sent += 1
        if not dry_run:
            sent += community_mail.send(claim, deliver, lambda t: t >= QUIET_START or t < QUIET_END)
            community.tidy()
        self.stdout.write(f"reminders: {sent} sent")
