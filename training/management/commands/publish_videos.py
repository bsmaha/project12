import datetime as dt

from django.core.management.base import BaseCommand

from training import videos
from training.catalog import EXERCISES, FULL_BODY

PULL_UP_PROGRAM = [e["slug"] for e in EXERCISES if e["slug"] not in FULL_BODY]


class Command(BaseCommand):
    help = ("Show the picked videos (exercise_videos.json, \"publish\": true) in the app, then check that each still plays "
            "elsewhere. Nobody has watched them. Safe to run again; never overrides an admin's approval or rejection.")

    def handle(self, *args, **options):
        done = videos.publish_picks()
        check = videos.recheck(older_than=dt.timedelta(0))
        missing = videos.exercises_without_queue().filter(slug__in=PULL_UP_PROGRAM).values_list("name", flat=True)
        self.stdout.write(f"videos: {done['published']} newly shown, {done['hidden']} hidden, {done['kept']} left as an admin set them")
        self.stdout.write(f"YouTube check: {check['checked']} answered, {check['unavailable']} unavailable and not shown")
        self.stdout.write(f"exercises with a video: {len(PULL_UP_PROGRAM) - len(missing)} of {len(PULL_UP_PROGRAM)}"
                          + (f"; written steps only: {', '.join(missing)}" if missing else ""))
