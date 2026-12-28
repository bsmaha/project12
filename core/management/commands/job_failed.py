"""Tell the operator (P12_ADMIN_EMAIL) that a scheduled job failed. Called by deploy/cron_run.sh; needs no database."""
import socket

from django.conf import settings
from django.core.mail import mail_admins
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Email P12_ADMIN_EMAIL that a scheduled job failed."
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument("job")
        parser.add_argument("exit_code", type=int)

    def handle(self, *args, job, exit_code, **options):
        # Both would otherwise look like success: no recipient is a silent no-op, and the console backend only prints.
        if not settings.ADMINS:
            raise CommandError("nobody to tell: set P12_ADMIN_EMAIL")
        if settings.EMAIL_BACKEND == "django.core.mail.backends.console.EmailBackend":
            raise CommandError("no email is configured: set P12_RESEND_API_KEY")
        mail_admins(f"The {job} job failed",
                    f"The scheduled {job} job on {socket.gethostname()} failed (exit code {exit_code}).\n\n"
                    "Its log on the server says why. Until it is fixed, assume that this job is not doing its work.\n")
        self.stdout.write(f"told {len(settings.ADMINS)} admin(s) that {job} failed")
