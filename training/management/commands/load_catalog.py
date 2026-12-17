import json
from pathlib import Path

from django.core.management.base import BaseCommand

from training import catalog
from training.models import Exercise, ExerciseAlternative, ExerciseVideo

VIDEOS = Path(__file__).resolve().parents[2] / "exercise_videos.json"


class Command(BaseCommand):
    help = "Load or update the starter catalog and the picked video candidates. Idempotent; never approves a video."

    def handle(self, *args, **opts):
        by_slug = catalog.load_catalog(Exercise, ExerciseAlternative)
        added = 0
        for v in json.loads(VIDEOS.read_text())["videos"]:
            ex = by_slug.get(v["exercise"])
            if ex is None:
                continue
            _, created = ExerciseVideo.objects.get_or_create(
                exercise=ex, provider="youtube", provider_id=v["video_id"],
                defaults={"variant": v.get("variant", ""), "title": v.get("title", ""), "channel": v.get("channel", ""),
                          "start_seconds": v.get("start_seconds", 0), "rank": v.get("rank", 1), "review_state": "candidate",
                          "technique_notes": v.get("why", "")})
            added += created
        self.stdout.write(f"catalog: {len(by_slug)} exercises; {added} new video candidates (unreviewed, not shown)")
