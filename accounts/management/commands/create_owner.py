"""Create the first (owner) account from the server shell, so public signup can stay closed.

    deploy/manage.sh create_owner --email you@example.com --name "Your name"

The password is asked for interactively (never on the command line). The address is marked confirmed because the
person creating it has shell access; onboarding happens in the app on first sign-in. Refuses an existing address.
"""
import getpass

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from accounts.models import Profile, User


class Command(BaseCommand):
    help = "Create a confirmed account without opening public signup."

    def add_arguments(self, parser):
        parser.add_argument("--email", required=True)
        parser.add_argument("--name", default="")
        parser.add_argument("--staff", action="store_true", help="Also allow /admin/ (catalog and video review).")

    def handle(self, *args, email, name, staff, **options):
        email = User.objects.normalize_email(email).strip().lower()
        if User.objects.filter(email=email).exists():
            raise CommandError("An account with that email already exists. Nothing was changed.")
        password = getpass.getpass("Password: ")
        if getpass.getpass("Again: ") != password:
            raise CommandError("Passwords didn't match. Nothing was changed.")
        try:
            validate_password(password)
        except ValidationError as e:
            raise CommandError(" ".join(e.messages))
        with transaction.atomic():
            user = User.objects.create_user(email, password, display_name=name.strip(), is_staff=staff, is_superuser=staff)
            user.email_verified_at = timezone.now()
            user.save(update_fields=["email_verified_at"])
            Profile.objects.create(user=user)
        self.stdout.write(f"Created {email}{' (staff)' if staff else ''}. Sign in and finish setup in the app.")
