"""Render every transactional email with synthetic data, for design review.

    manage.py email_samples OUTDIR             writes <name>.html and <name>.txt per email
    manage.py email_samples --send-to ADDRESS  sends them through the configured email backend

Links are placeholders, never real tokens, and no account is read or created.
"""
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.urls import reverse

from accounts import emails
from accounts.models import User


def samples(to):
    u = User(display_name="Sam", email=to)
    link = emails.absolute
    return [
        ("verify", emails.build("verify", u, "Confirm your email for Project12", link=link("/account/verify/sample-token/"))),
        ("password_reset", emails.build("password_reset", u, "Reset your Project12 password",
                                        base_url=link(""), uid="sample", token="sample-token")),
        ("reminder", emails.build("reminder", u, "Today's Project12 session", title="Strength A", minutes=15,
                                  link=link(reverse("today")), settings_link=link(reverse("settings_reminders")),
                                  unsubscribe_link=link("/account/unsubscribe/sample-token/"))),
        ("weekly", emails.build("weekly", u, "Your Project12 week", done=2, partial=1, planned=3, next_planned=3,
                                link=link(reverse("progress")), settings_link=link(reverse("settings_reminders")),
                                unsubscribe_link=link("/account/unsubscribe/sample-token/"))),
    ]


class Command(BaseCommand):
    help = "Render or send sample transactional emails with synthetic data."

    def add_arguments(self, parser):
        parser.add_argument("outdir", nargs="?")
        parser.add_argument("--send-to")

    def handle(self, *args, outdir=None, send_to=None, **opts):
        if not outdir and not send_to:
            raise CommandError("give OUTDIR or --send-to")
        built = samples(send_to or "sam@example.com")
        for name, msg in built:
            if outdir:
                Path(outdir).mkdir(parents=True, exist_ok=True)
                (Path(outdir) / f"{name}.txt").write_text(msg.body)
                (Path(outdir) / f"{name}.html").write_text(msg.alternatives[0][0])
            if send_to:
                msg.subject = f"[Sample] {msg.subject}"
                msg.send()
        self.stdout.write(f"email samples: {len(built)} {'sent' if send_to else 'written'}")
