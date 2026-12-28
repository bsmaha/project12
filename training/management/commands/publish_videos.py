import datetime as dt

from django.core.management.base import BaseCommand

from training import videos
from training.models import Exercise, ExerciseVideo


class Command(BaseCommand):
    help = ("Show the picked videos (exercise_videos.json, \"publish\": true) in the app, then check that each still plays "
            "elsewhere. Nobody has watched them. Safe to run again; never overrides an admin's approval or rejection.")

    def handle(self, *args, **options):
        done = videos.publish_picks()
        check = videos.recheck(older_than=dt.timedelta(0))
        covered = ExerciseVideo.objects.filter(review_state="approved", available=True).values("exercise")
        missing = Exercise.objects.exclude(pk__in=covered).values_list("name", flat=True)
        total = Exercise.objects.count()
        self.stdout.write(f"videos: {done['published']} newly shown, {done['hidden']} hidden, {done['kept']} left as an admin set them")
        self.stdout.write(f"YouTube check: {check['checked']} answered, {check['unavailable']} unavailable and not shown")
        self.stdout.write(f"exercises with a video: {total - len(missing)} of {total}"
                          + (f"; written steps only: {', '.join(missing)}" if missing else ""))
