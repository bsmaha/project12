"""Turn models into the plain dicts the logic-free design templates expect."""
from types import SimpleNamespace

from . import planner
from .engine import load_note
from .models import ExerciseVideo, UserVideoChoice


def fmt_seconds(s):
    s = max(0, int(round(s)))
    return f"{s // 60}:{s % 60:02d}"


def video_queue(exercise, user=None):
    """Approved, available videos in rank order, rotated to start at this user's pick. Unreviewed ones never appear."""
    vids = list(ExerciseVideo.objects.filter(exercise=exercise, review_state="approved", available=True).order_by("rank", "pk"))
    seen, queue = set(), []
    for v in vids:
        if v.provider == "youtube" and v.provider_id not in seen:
            seen.add(v.provider_id)
            queue.append(v)
    if user is not None and user.is_authenticated and queue:
        choice = UserVideoChoice.objects.filter(user=user, exercise=exercise).values_list("video_id", flat=True).first()
        for i, v in enumerate(queue):
            if v.pk == choice:
                queue = queue[i:] + queue[:i]
                break
    return [{"provider_id": v.provider_id, "start_seconds": v.start_seconds,
             "channel": v.channel + (" · AI demonstration" if v.is_ai_generated else "")} for v in queue]


def exercise_view(exercise, user=None):
    return SimpleNamespace(pk=exercise.pk, slug=exercise.slug, name=exercise.name, cue=exercise.cue, own=exercise.program_id is not None,
                           instructions=exercise.instructions, videos=video_queue(exercise, user))


def target_text(attempt):
    unit = "s" if attempt.unit == "seconds" else ""
    side = " each side" if attempt.exercise.per_side else ""
    return f"{attempt.sets_planned} × {attempt.target}{unit}{side}{load_note(attempt.exercise.slug, attempt.weight)}"


def weights_used(attempt):
    """The weights the logged sets were done with, in order, each once."""
    return ", ".join(dict.fromkeys(s.load for s in attempt.sets.all() if s.load))


def results_display(attempt):
    parts = []
    for s in attempt.sets.all():
        if s.status in ("completed", "partial"):
            parts.append(f"{s.actual}/{s.target}")
        elif s.status == "skipped":
            parts.append("skip")
        elif s.status == "stopped":
            parts.append("stop")
        else:
            parts.append("–")
    return " ".join(parts)


STATUS_LABELS = {"completed": "Done", "partial": "Partial", "skipped": "Skipped", "postponed": "Postponed",
                 "planned": "Planned", "rest": "Rest", "missed": "Missed", "in_progress": "In progress", "paused": "Paused"}


def calendar_status(session, today):
    if session.status in ("completed", "partial", "skipped"):
        return session.status
    if session.status in ("in_progress", "paused"):
        return "partial" if session.date < today else "planned"
    if session.date < today:
        return "skipped"  # missed: kept as a record, never made up automatically
    return "planned"


def calendar_label(status, session, profile):
    """A day in a pause reads the same before and after resuming, and so does a missed one."""
    today = profile.today()
    if planner.in_pause(session, profile):
        return "Paused"
    if status == "skipped" and (session.status == "planned" or not session.started_at and session.status_reason == "missed"):
        return "Missed"
    if session.status in ("in_progress", "paused") and session.date == today:
        return "In progress"
    return STATUS_LABELS.get(status, status.title())
