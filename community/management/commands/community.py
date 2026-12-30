from django.contrib.auth.models import Permission
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q

from accounts.models import User


class Command(BaseCommand):
    help = "Who moderates the members' community: community moderators | community add <email> | community remove <email>"

    def add_arguments(self, parser):
        parser.add_argument("action", nargs="?", default="moderators", choices=["moderators", "add", "remove"])
        parser.add_argument("email", nargs="?")

    def handle(self, *args, action, email, **options):
        right = Permission.objects.get(codename="moderate", content_type__app_label="community")
        if action != "moderators":
            user = User.objects.filter(email=(email or "").strip().lower()).first()
            if user is None:
                raise CommandError("There is no account with that email.")
            (user.user_permissions.add if action == "add" else user.user_permissions.remove)(right)
        for user in User.objects.filter(Q(user_permissions=right) | Q(groups__permissions=right) | Q(is_superuser=True), is_active=True).distinct():
            self.stdout.write(user.email)
