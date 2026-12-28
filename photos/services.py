"""Progress photo check-ins on top of the shared day entries (docs/WELLNESS.md). Every query starts from the member,
and every write first takes `days.require_on`: it refuses while the module is off and keeps it on until the write commits.

The pictures are in the member's own Google Drive (drive.py) and never on this server. Nothing here scores or measures
one, and nothing outside this app knows about them: not the AI coach, not MCP apps, not emails, not the JSON export."""
import datetime as dt

from django.db import transaction
from django.db.models import Q

from wellness import services as days
from wellness.models import DayEntry

from . import drive
from .models import VIEWS, DriveConnection, PhotoSchedule, ProgressPhoto

MODULE = "photos"
TITLE = "Photo check-in"
MAX_VIEWS = 10  # photos in one check-in, so that deleting it is a few quick calls to Google
HORIZON = dt.timedelta(weeks=26)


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


def _access(user):
    """An access token for deleting files, or None when Drive isn't connected: then only our own record goes. Raises
    drive.Unavailable. Called before the transaction, so that access that ended is remembered."""
    try:
        return drive.token(connection(user))
    except drive.NotConnected:
        return None


def delete_check_in(user, pk):
    """The check-in and its photos. True when the files are gone from Drive too."""
    access = _access(user)
    with transaction.atomic():
        entry = _lock(user, pk)
        found = list(entry.photos.values_list("drive_id", flat=True))
        for drive_id in found if access else []:
            drive.delete(access, drive_id)  # first: if Google fails, the rows stay and the member can try again
        entry.delete()
    return bool(access) or not found


def delete_photo(user, pk):
    """(check-in, view, True when the file is gone from Drive too)."""
    access = _access(user)
    with transaction.atomic():
        days.require_on(user, MODULE)
        photo = photos(user).select_for_update(of=["self"]).get(pk=pk)
        if access:
            drive.delete(access, photo.drive_id)
        entry_pk, view = photo.entry_id, photo.view
        photo.delete()
    return entry_pk, view, bool(access)


# ---- the member's Drive -------------------------------------------------------------------------------------------------

def connection(user):
    return DriveConnection.objects.filter(user=user).first()


@transaction.atomic
def connect(user, got, account_id, address):
    """Keep the access a member just gave. Photos stay in one account: another one can't read them."""
    days.require_on(user, MODULE)
    old = DriveConnection.objects.select_for_update().filter(user=user).first()
    same = old is not None and old.account_id == account_id
    if old and not same and photos(user).exists():
        raise Refused(f"Your photos are in the Google Drive of {old.address}. Connect that account, or delete the photos here first.")
    DriveConnection.objects.update_or_create(user=user, defaults={
        "account_id": account_id, "address": address, "folder_id": old.folder_id if same else "", **drive.fields(user.pk, got)})


def disconnect(user):
    """End our access. The photos stay in the member's Drive, and connecting the same account shows them again."""
    with transaction.atomic():
        days.require_on(user, MODULE)
    conn = connection(user)
    try:
        access = drive.token(conn)
    except drive.NotConnected:
        return
    drive.revoke(conn, access)
    drive.forget(conn)


def stored(user):
    """What Your data counts besides the check-ins."""
    return DriveConnection.objects.filter(user=user).count()


def delete_all(user):
    """Everything but the check-ins, which the caller deletes. signals.py then sees to the folder in Drive."""
    PhotoSchedule.objects.filter(user=user).delete()
    return DriveConnection.objects.filter(user=user).delete()[1].get(DriveConnection._meta.label, 0)


# ---- adding a photo ---------------------------------------------------------------------------------------------------

def view_name(user, text):
    """One spelling per view, so the same view matches across dates."""
    text = " ".join(text.split())[:40]
    known = [*VIEWS, *photos(user).values_list("view", flat=True).distinct()]
    return next((v for v in known if v.lower() == text.lower()), text)


@transaction.atomic
def add_photo(user, entry_pk, view, drive_id, width, height):
    """Record a photo the member's browser has just put in their Drive, and mark the check-in done. When this refuses,
    the browser takes the file away again."""
    entry = _lock(user, entry_pk)
    conn = connection(user)
    if conn is None or not conn.connected:
        raise Refused("Connect Google Drive first.")
    view = view_name(user, view)
    if not view:
        raise Refused("Give the view a short name.")
    if entry.date > user.profile.today():
        raise Refused("That check-in is planned for a later day. Add photos on the day, or change its date.")
    if entry.photos.filter(view=view).exists():
        raise Refused(f"This check-in already has a {view} photo. Delete it first to use another.")
    if entry.photos.count() >= MAX_VIEWS:
        raise Refused(f"A check-in can have {MAX_VIEWS} photos.")
    photo = ProgressPhoto.objects.create(entry=entry, view=view, drive_id=drive_id, width=width, height=height)
    if entry.status == "skipped":
        days.record(user, entry.pk, "planned")
    days.record(user, entry.pk, "done")
    return photo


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
