"""Progress photo check-ins on top of the shared day entries (docs/WELLNESS.md). Every query starts from the member,
and every write first takes `days.require_on`: it refuses while the module is off and keeps it on until the write commits.

The pictures are in the member's own Google Drive (drive.py) and never kept on this server. Nothing here scores or measures
one. Outside this app only `connector.tools` uses them, to show a photo to an AI app the member allowed to look (`small_copy`):
not the AI coach, not emails, not the JSON export."""
import datetime as dt
import io
import uuid

from django.db import IntegrityError, transaction
from django.db.models import Q
from PIL import Image, ImageOps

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


class NotThere(Refused):
    """The file isn't in the member's photo folder."""


class PartlyDeleted(Exception):
    """Google stopped answering after `done` photos of a check-in were removed here. The rest are still listed."""

    def __init__(self, done, left, how):
        self.done, self.left, self.how = done, left, how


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


GONE, NOT_FOUND, NOT_CONNECTED = "gone", "not found", "not connected"


def _remove(user, photo_pk):
    """One photo: its file first, then our record of it, so that a failure leaves something to try again with. Returns
    (the photo, GONE, NOT_FOUND or NOT_CONNECTED). Only with GONE has Google confirmed that the file is deleted."""
    for fresh in (False, True):
        try:  # before the transaction, so that access that ended is remembered
            access = drive.token(connection(user), fresh)
        except drive.NotConnected:
            access = None
        try:
            with transaction.atomic():
                days.require_on(user, MODULE)
                photo = photos(user).select_for_update(of=["self"]).get(pk=photo_pk)
                how = NOT_CONNECTED if not access else GONE if drive.delete(access, photo.drive_id) else NOT_FOUND
                photo.delete()
                return photo, how
        except drive.Rejected:
            if fresh:
                raise


def _least_certain(said):
    return next((how for how in (NOT_FOUND, NOT_CONNECTED) if how in said), GONE)


def delete_check_in(user, pk):
    """The check-in and its photos, one by one: Google can't delete several at once, so each is settled by itself.
    Returns what `_remove` said, the least certain one."""
    with transaction.atomic():
        found = list(_lock(user, pk).photos.order_by("created_at", "pk").values_list("pk", flat=True))
    said = []
    for photo_pk in found:
        try:
            said.append(_remove(user, photo_pk)[1])
        except ProgressPhoto.DoesNotExist:  # deleted somewhere else meanwhile
            continue
        except drive.Unavailable:
            if said:
                raise PartlyDeleted(len(said), photos(user).filter(entry=pk).count(), _least_certain(said)) from None
            raise
    with transaction.atomic():
        entry = _lock(user, pk)
        if entry.photos.exists():
            raise Refused("A photo was added while this check-in was being deleted. Delete it again to remove that one too.")
        entry.delete()
    return _least_certain(said)


def delete_photo(user, pk):
    """(check-in, view, what `_remove` said about the file)."""
    photo, how = _remove(user, pk)
    return photo.entry_id, photo.view, how


# ---- the member's Drive -------------------------------------------------------------------------------------------------

def connection(user):
    return DriveConnection.objects.filter(user=user).first()


TAKEN = "That Google account is already used by another member here. Choose a different one."


def connect(user, got, account_id, address):
    """Keep the access a member just gave. Photos stay in one account: another one can't read them. Access we don't keep
    is ended again."""
    try:
        old = _connect(user, got, account_id, address)
    except (Refused, days.ModuleOff):
        if not DriveConnection.objects.filter(account_id=account_id).exclude(refresh_token=b"").exists():  # else it would end that connection too
            try:
                drive.revoke(got["refresh_token"])
            except drive.Unavailable:
                raise Refused(f"Google Drive wasn't connected, and Google didn't confirm that our access has ended. {drive.BY_HAND}.") from None
        raise
    if old:
        drive.leave(old)


@transaction.atomic
def _connect(user, got, account_id, address):
    """Returns the connection to another account that this one replaced, if it did."""
    days.require_on(user, MODULE)
    old = DriveConnection.objects.select_for_update().filter(user=user).first()
    same = old is not None and old.account_id == account_id
    if old and not same and photos(user).exists():
        raise Refused(f"Your photos are in the Google Drive of {old.address}. Connect that account, or delete the photos here first.")
    try:
        with transaction.atomic():
            DriveConnection.objects.update_or_create(user=user, defaults={
                "account_id": account_id, "address": address, "key": uuid.uuid4(), "folder_id": old.folder_id if same else "",
                "old_folders": old.old_folders if same else [], **drive.fields(user.pk, got)})
    except IntegrityError:
        raise Refused(TAKEN) from None
    return None if same else old


def disconnect(user):
    """End our access. The photos stay in the member's Drive, and connecting the same account shows them again. Unless
    Google confirms it, the connection stays (drive.Unavailable), so that it can be tried again."""
    with transaction.atomic():
        days.require_on(user, MODULE)
    conn = connection(user)
    if conn is None or not conn.connected:
        return
    drive.end(conn)
    drive.forget(conn)


def drive_access(user, fresh=False, folder=False):
    """(token, connection, folder id or ""). For the browser, and only ever for the member's own Drive."""
    conn = connection(user)
    access = drive.token(conn, fresh)
    if not folder:
        return access, conn, ""
    try:
        return access, conn, drive.folder(conn, access)
    except drive.Rejected:
        access = drive.token(conn, fresh=True)
        return access, conn, drive.folder(conn, access)


# ---- for an AI app the member lets look ----------------------------------------------------------------------------------

COPY_SIZE, COPY_BYTES = 1024, 66_000  # as base64 under 90,000 characters: what AI apps take in one answer


def small_copy(user, photo_pk):
    """A small JPEG of one of the member's own photos, fetched from their Drive and never stored. The caller has checked that they
    share photos. Not inside a transaction (drive.token)."""
    p = photos(user).filter(pk=photo_pk).first()
    if p is None:
        raise NotThere("There is no such photo.")
    access, conn, _folder = drive_access(user)
    try:
        data = drive.download(access, p.drive_id)
    except drive.Rejected:
        data = drive.download(drive.token(conn, fresh=True), p.drive_id)
    if data is None:
        raise NotThere("Google couldn't find this photo's file.")
    return _shrink(data)


def _shrink(data):
    """Drawn again, so nothing but the picture itself is in the copy."""
    try:
        with Image.open(io.BytesIO(data), formats=["JPEG"]) as im:
            if max(im.size) > 6000:
                raise NotThere("This photo's file is too large.")
            im = ImageOps.exif_transpose(im).convert("RGB")
        im.info.clear()  # comments and the like, which saving would copy
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise NotThere("This photo's file isn't a picture we can read.") from None
    for size in (COPY_SIZE, 768, 512):
        im.thumbnail((size, size))
        for quality in (85, 75, 65):
            out = io.BytesIO()
            im.save(out, "JPEG", quality=quality, optimize=True)
            if out.tell() <= COPY_BYTES:
                return out.getvalue()
    raise NotThere("This photo can't be made small enough.")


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


def _addable(user, entry_pk, view, drive_id):
    """(check-in, locked; the view's name; this very photo when it is already recorded). Refuses what can't be added."""
    entry = _lock(user, entry_pk)
    view = view_name(user, view)
    known = ProgressPhoto.objects.filter(drive_id=drive_id).first()
    if known:
        if known.entry_id == entry.pk and known.view == view:
            return entry, view, known
        raise Refused("That file is already used for another photo.")
    if not view:
        raise Refused("Give the view a short name.")
    if entry.date > user.profile.today():
        raise Refused("That check-in is planned for a later day. Add photos on the day, or change its date.")
    if entry.photos.filter(view=view).exists():
        raise Refused(f"This check-in already has a {view} photo. Delete it first to use another.")
    if entry.photos.count() >= MAX_VIEWS:
        raise Refused(f"A check-in can have {MAX_VIEWS} photos.")
    return entry, view, None


CHANGED = "Google Drive was disconnected or connected again meanwhile, so the photo wasn't added. Load the page again."


def add_photo(user, entry_pk, view, drive_id, key, width, height):
    """Record a photo the member's browser has just put in their Drive, and mark the check-in done. `key` is the
    connection it was sent with. Google is asked first whether the file is what the browser says: later we delete it by
    this id. Saying the same thing again is fine: the browser does that when an answer got lost."""
    with transaction.atomic():
        known = _addable(user, entry_pk, view, drive_id)[2]
    if known:
        return known
    conn = connection(user)
    if conn is None or not conn.connected:
        raise Refused("Connect Google Drive first.")
    if conn.key != key:
        raise Refused(CHANGED)
    try:
        try:
            found = drive.is_photo(conn, drive.token(conn), drive_id)
        except drive.Rejected:
            found = drive.is_photo(conn, drive.token(conn, fresh=True), drive_id)
    except drive.NotConnected:
        raise Refused(CHANGED) from None
    if not found:
        raise NotThere("The photo isn't in your photo folder in Google Drive, so it wasn't added. Choose it again.")
    with transaction.atomic():
        entry, view, known = _addable(user, entry_pk, view, drive_id)
        if known:
            return known
        if not DriveConnection.objects.select_for_update().filter(user=user, key=key, folder_id=conn.folder_id).exists():
            raise Refused(CHANGED)
        photo = ProgressPhoto.objects.create(entry=entry, view=view, drive_id=drive_id, width=width, height=height)
        if entry.status == "skipped":
            days.record(user, entry.pk, "planned")
        days.record(user, entry.pk, "done")
    return photo


def recorded(drive_id):
    return ProgressPhoto.objects.filter(drive_id=drive_id).exists()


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
