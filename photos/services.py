"""Progress photo check-ins on top of the shared day entries (docs/WELLNESS.md). Every query starts from the member,
and every write first takes `days.require_on`: it refuses while the module is off and keeps it on until the write commits.

Nothing here scores, measures or changes a photo, and nothing outside this app reads one: not the AI coach, not MCP
apps, not emails, not the JSON export."""
import datetime as dt
import json
import logging
import tempfile
import uuid
import zipfile

from django.db import connection, transaction
from django.db.models import Q
from django.utils.text import slugify

from wellness import services as days
from wellness.models import DayEntry

from . import images, storage
from .models import VIEWS, PhotoSchedule, ProgressPhoto

log = logging.getLogger("project12.photos")
MODULE = "photos"
TITLE = "Photo check-in"
MAX_PHOTOS = 300  # per member: about 120 MB with thumbnails
EXPORT_PART = 40  # photos per download, so one finishes well inside the server's 30-second limit
HORIZON = dt.timedelta(weeks=26)
UPLOAD_LOCK = 31  # any constant: one upload at a time, so decoding stays inside the memory limit


class Refused(Exception):
    """The message is for the member."""


def check_ins(user):
    return DayEntry.objects.filter(user=user, module=MODULE)


def photos(user):
    return ProgressPhoto.objects.filter(entry__user=user, entry__module=MODULE)


def view_order(view):
    return (VIEWS.index(view) if view in VIEWS else len(VIEWS), view)


def journal(user):
    """Check-ins to look back on, newest first. A planned day that passed without photos is simply not listed."""
    today = user.profile.today()
    return (check_ins(user).filter(date__lte=today)
            .filter(Q(photos__isnull=False) | Q(status="done") | Q(status="planned", date=today))
            .distinct().order_by("-date", "-pk").prefetch_related("photos"))


def _lock(user, pk):
    """The member's own check-in, locked, with the module held on. Raises ModuleOff or DoesNotExist."""
    days.require_on(user, MODULE)  # first, so another module's entry is never even locked
    return check_ins(user).select_for_update().get(pk=pk)


@transaction.atomic
def open_day(user, day):
    """The check-in on that day, planned or not, or a new one."""
    days.require_on(user, MODULE)
    type(user.profile).objects.select_for_update().get(user=user)  # a double tap must not add two
    return check_ins(user).filter(date=day).first() or DayEntry.objects.create(user=user, module=MODULE, date=day, title=TITLE)


@transaction.atomic
def change(user, pk, data):
    """Correct the day, name and note. Also once done: the date is the day the photos were taken."""
    entry = _lock(user, pk)
    if data["date"] > user.profile.today() and (entry.status == "done" or entry.photos.exists()):
        raise Refused("This check-in already happened. Choose today or an earlier day.")
    entry.date, entry.title, entry.note = data["date"], data["title"], data["note"]
    entry.save(update_fields=["date", "title", "note", "updated_at"])


@transaction.atomic
def delete_check_in(user, pk):
    _lock(user, pk).delete()


@transaction.atomic
def delete_photo(user, pk):
    days.require_on(user, MODULE)
    photo = photos(user).select_for_update(of=["self"]).get(pk=pk)
    entry_pk, view = photo.entry_id, photo.view
    photo.delete()
    return entry_pk, view


# ---- adding a photo ---------------------------------------------------------------------------------------------------

def view_name(user, text):
    """One spelling per view, so the same view matches across dates."""
    text = " ".join(text.split())[:40]
    known = [*VIEWS, *photos(user).values_list("view", flat=True).distinct()]
    return next((v for v in known if v.lower() == text.lower()), text)


def add_photo(user, entry_pk, view, upload):
    """Store a clean copy and mark the check-in done. Nothing is kept when any step fails."""
    pk = uuid.uuid4()
    try:
        with transaction.atomic():
            with connection.cursor() as c:
                c.execute("SELECT pg_advisory_xact_lock(%s)", [UPLOAD_LOCK])
            entry = _lock(user, entry_pk)
            view = view_name(user, view)
            if not view:
                raise Refused("Give the view a short name.")
            if entry.date > user.profile.today():
                raise Refused("That check-in is planned for a later day. Add photos on the day, or change its date.")
            if entry.photos.filter(view=view).exists():
                raise Refused(f"This check-in already has a {view} photo. Delete it first to use another.")
            if photos(user).count() >= MAX_PHOTOS:
                raise Refused(f"You've reached the limit of {MAX_PHOTOS} photos. Download and delete some to add more.")
            files, (width, height) = images.clean(upload)
            storage.save(pk, files)
            photo = ProgressPhoto.objects.create(pk=pk, entry=entry, view=view, width=width, height=height)
            if entry.status == "skipped":
                days.record(user, entry.pk, "planned")
            days.record(user, entry.pk, "done")
            return photo
    except images.BadImage as e:
        raise Refused(str(e)) from e
    except OSError as e:
        log.exception("photo storage failed")
        raise Refused("Photos can't be saved right now. Nothing was added. Try again later.") from e
    except Exception:
        storage.remove(pk)
        raise


# ---- repeating check-ins -----------------------------------------------------------------------------------------------

@transaction.atomic
def set_schedule(user, weeks, start):
    """Repeat every `weeks` weeks from `start`, or stop with weeks=0. Only planned days from today on change."""
    days.require_on(user, MODULE)
    type(user.profile).objects.select_for_update().get(user=user)
    check_ins(user).filter(status="planned", date__gte=user.profile.today(), origin__startswith="schedule:",
                           photos__isnull=True).delete()
    if not weeks:
        PhotoSchedule.objects.filter(user=user).delete()
        return
    PhotoSchedule.objects.update_or_create(user=user, defaults={"weeks": weeks, "start": start, "through": None})
    top_up(user)


@transaction.atomic
def top_up(user):
    """Keep about half a year of check-ins planned. Runs when the member opens their photos, so it needs no cron job."""
    days.require_on(user, MODULE)
    s = PhotoSchedule.objects.select_for_update().filter(user=user).first()
    today = user.profile.today()
    if s is None or (s.through and s.through >= today + HORIZON / 2):
        return
    first = max(today, s.start, s.through + dt.timedelta(days=1) if s.through else s.start)
    until = max(today, s.start) + HORIZON
    step = dt.timedelta(weeks=s.weeks)
    day = s.start + step * -(-(first - s.start) // step)
    taken = set(check_ins(user).filter(date__range=(first, until)).values_list("date", flat=True))
    new = []
    while day <= until:
        if day not in taken:
            new.append(DayEntry(user=user, module=MODULE, date=day, title=TITLE, origin=f"schedule:{s.pk}:{day}"))
        day += step
    DayEntry.objects.bulk_create(new, ignore_conflicts=True)
    s.through = until
    s.save(update_fields=["through"])


# ---- comparing ---------------------------------------------------------------------------------------------------------

def comparison(user, view, first, second):
    """Two check-ins in one view. Without a choice: the oldest and newest that have it."""
    entries = list(check_ins(user).filter(photos__isnull=False).distinct().order_by("date", "pk").prefetch_related("photos"))
    by_entry = {e.pk: {p.view: p for p in e.photos.all()} for e in entries}
    views = sorted({v for found in by_entry.values() for v in found}, key=view_order)
    counts = {v: sum(v in found for found in by_entry.values()) for v in views}
    if view not in counts:
        view = next((v for v in views if counts[v] > 1), views[0] if views else "")
    having = [e for e in entries if view in by_entry[e.pk]]
    sides = []
    for chosen, fallback in ((first, having[:1]), (second, having[-1:])):
        entry = next((e for e in entries if str(e.pk) == chosen), fallback[0] if fallback else None)
        sides.append({"entry": entry, "photo": by_entry[entry.pk].get(view) if entry else None})
    return {"views": views, "view": view, "entries": entries, "sides": sides}


# ---- the member's own copy: works while the module is off ------------------------------------------------------------------

def export_parts(user):
    """[(part number, first photo, last photo)] for the download links on Your data."""
    n = photos(user).count()
    return [(i // EXPORT_PART + 1, i + 1, min(i + EXPORT_PART, n)) for i in range(0, n, EXPORT_PART)]


def export_zip(user, part):
    """An open temporary file with one part of the member's photos and what they belong to, or None."""
    start = (part - 1) * EXPORT_PART
    chosen = photos(user).select_related("entry").order_by("entry__date", "entry_id", "created_at", "pk")[start:start + EXPORT_PART]
    if not chosen:
        return None
    out = tempfile.TemporaryFile()
    rows = []
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:  # JPEGs don't compress further
        for p in chosen:
            name = f"{p.entry.date}-{slugify(p.view) or 'photo'}-{p.pk.hex[:8]}.jpg"
            try:
                z.write(storage.path(p.pk), name)
            except FileNotFoundError:
                log.error("photo %s has no file", p.pk)
                name = None
            rows.append({"date": p.entry.date.isoformat(), "view": p.view, "check_in": p.entry.title,
                         "note": p.entry.note or None, "file": name})
        z.writestr("photos.json", json.dumps({"schema_version": "project12.photos.v1", "photos": rows}, indent=2))
    out.seek(0)
    return out
