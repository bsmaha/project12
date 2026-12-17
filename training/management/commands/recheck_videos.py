from django.core.management.base import BaseCommand

from training import videos


class Command(BaseCommand):
    help = "Weekly: oEmbed-check approved videos; unavailable ones drop out and the next approved backup shows."

    def handle(self, *args, **options):
        self.stdout.write(str(videos.recheck()))
