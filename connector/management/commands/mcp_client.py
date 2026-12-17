"""Pre-register, list or remove an AI app that may ask a member to connect (#6). Adapted from Dogear Studio's
command of the same name (bsmaha/dogear, studio/management/commands/mcp_client.py).

    manage.py mcp_client add "ChatGPT" --redirect-uri https://chatgpt.com/connector/oauth/<id>
    manage.py mcp_client add "Local test" --public --redirect-uri http://localhost:33418/callback
    manage.py mcp_client list
    manage.py mcp_client remove <client_id>

A registered app gains nothing by itself: a member must sign in and allow it. Redirect URIs are matched exactly; http
only on a loopback address. A confidential app's secret is shown once and stored hashed. Enter it only in the AI app's
connector settings, never in a chat.
"""
from urllib.parse import urlsplit

from django.core.management.base import BaseCommand, CommandError

LOOPBACK = {"localhost", "127.0.0.1", "::1"}


def _check_redirect(uri):
    parts = urlsplit(uri)
    if parts.fragment or not parts.hostname:
        raise CommandError(f"Not a usable redirect URI: {uri}")
    if parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in LOOPBACK):
        return uri
    raise CommandError(f"Redirect URIs must be https (or http on loopback): {uri}")


class Command(BaseCommand):
    help = "Pre-register, list or remove an AI app for Project12's MCP sign-in."

    def add_arguments(self, parser):
        parser.add_argument("action", choices=["add", "list", "remove"])
        parser.add_argument("name_or_id", nargs="?")
        parser.add_argument("--redirect-uri", action="append", default=[])
        parser.add_argument("--public", action="store_true", help="A public client (no secret; PKCE only).")

    def handle(self, action, name_or_id=None, redirect_uri=(), public=False, **_):
        from oauth2_provider.generators import generate_client_secret
        from oauth2_provider.models import get_application_model

        Application = get_application_model()
        if action == "list":
            for app in Application.objects.order_by("name"):
                kind = "public" if app.client_type == Application.CLIENT_PUBLIC else "confidential"
                self.stdout.write(f"{app.client_id}  {app.name}  ({kind})")
                for uri in app.redirect_uris.split():
                    self.stdout.write(f"    {uri}")
            return
        if not name_or_id:
            raise CommandError("Give the app's name (add) or client id (remove).")
        if action == "remove":
            deleted, _ = Application.objects.filter(client_id=name_or_id).delete()
            if not deleted:
                raise CommandError("No app with that client id.")
            self.stdout.write("Removed, with every token it held.")
            return
        uris = [_check_redirect(u) for u in redirect_uri]
        if not uris:
            raise CommandError("At least one --redirect-uri is needed.")
        secret = "" if public else generate_client_secret()
        app = Application(name=name_or_id[:255],
                          client_type=Application.CLIENT_PUBLIC if public else Application.CLIENT_CONFIDENTIAL,
                          authorization_grant_type=Application.GRANT_AUTHORIZATION_CODE,
                          redirect_uris=" ".join(uris), skip_authorization=False)
        if secret:
            app.client_secret = secret
        app.save()
        self.stdout.write(f"client_id: {app.client_id}")
        if secret:
            self.stdout.write(f"client_secret (shown once, stored hashed): {secret}")
