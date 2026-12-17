from django.core.management.base import BaseCommand, CommandError

from training import videos
from training.models import Exercise


class Command(BaseCommand):
    help = ("Queue YouTube candidates for review (never published). Each exercise costs about 300 of the "
            "default 10,000 daily quota units. Needs P12_YOUTUBE_API_KEY.")

    def add_arguments(self, parser):
        parser.add_argument("--exercise", help="slug; default: exercises with no approved video")
        parser.add_argument("--max-exercises", type=int, default=3)

    def handle(self, *args, exercise=None, max_exercises=3, **options):
        qs = Exercise.objects.filter(slug=exercise) if exercise else videos.exercises_without_queue()
        if exercise and not qs.exists():
            raise CommandError("unknown exercise")
        for ex in qs[:max_exercises]:
            try:
                made = videos.search(ex)
            except Exception as e:  # noqa: BLE001 - report and continue with the next exercise
                self.stderr.write(f"{ex.slug}: {e.__class__.__name__}: {e}")
                continue
            self.stdout.write(f"{ex.slug}: {len(made)} new candidate(s) for review")
