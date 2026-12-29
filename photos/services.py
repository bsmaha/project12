"""Progress photo check-ins on top of the shared day entries (docs/WELLNESS.md), and photos of the meals in the nutrition
calendar (docs/NUTRITION.md). Every query starts from the member, and every write first takes `days.require_on`: it refuses
while the module is off and keeps it on until the write commits.

The two kinds share the Drive connection and the code here, and nothing else: each has its own table, folder in Drive, switch,
and AI permission. `kind` is the code of the module: MODULE or MEALS.

The pictures are in the member's own Google Drive (drive.py) and never kept on this server. Nothing here scores or measures
one. Outside this app only `connector.tools` uses them, to show a photo to an AI app the member allowed to look (`small_copy`):
not the AI coach, not emails, not the JSON export."""
import datetime as dt
import io
import uuid

from django.conf import settings
from django.db import IntegrityError, connection as db, transaction
from django.db.models import Q
from PIL import Image, ImageOps

from wellness import services as days
from wellness.models import DayEntry

from . import drive
from .models import VIEWS, DriveConnection, MealPhoto, PhotoSchedule, ProgressPhoto

MODULE, MEALS = "photos", "meal_photos"
MODELS = {MODULE: ProgressPhoto, MEALS: MealPhoto}
ENTRIES = {MODULE: "photos", MEALS: "nutrition"}  # the module of the entries they belong to
TITLE = "Photo check-in"
MAX_VIEWS = 10  # photos in one check-in, so that deleting it is a few quick calls to Google
MAX_MEAL_PHOTOS = 4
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


def photos(user, kind=MODULE):
    return MODELS[kind].objects.filter(entry__user=user, entry__module=ENTRIES[kind])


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


def _remove(user, photo_pk, kind):
    """One photo: its file first, then our record of it, so that a failure leaves something to try again with. Returns
    (the photo, GONE, NOT_FOUND or NOT_CONNECTED). Only with GONE has Google confirmed that the file is deleted. A meal can
    be deleted with its photos while meal photos are off, so for those the meals have to be on."""
    for fresh in (False, True):
        try:  # before the transaction, so that access that ended is remembered
            access = drive.token(connection(user), fresh) if settings.P12_PHOTOS else None
        except drive.NotConnected:
            access = None
        try:
            with transaction.atomic():
                days.require_on(user, ENTRIES[kind])
                photo = photos(user, kind).select_for_update(of=["self"]).get(pk=photo_pk)
                how = NOT_CONNECTED if not access else GONE if drive.delete(access, photo.drive_id) else NOT_FOUND
                photo.delete()
                return photo, how
        except drive.Rejected:
            if fresh:
                raise


def _least_certain(said):
    return next((how for how in (NOT_FOUND, NOT_CONNECTED) if how in said), GONE)


def delete_photos_of(user, entry_pk, kind):
    """The photos of one entry, one by one: Google can't delete several at once, so each is settled by itself.
    Returns what `_remove` said, the least certain one."""
    said = []
    for photo_pk in list(photos(user, kind).filter(entry=entry_pk).order_by("created_at", "pk").values_list("pk", flat=True)):
        try:
            said.append(_remove(user, photo_pk, kind)[1])
        except MODELS[kind].DoesNotExist:  # deleted somewhere else meanwhile
            continue
        except drive.Unavailable:
            if said:
                raise PartlyDeleted(len(said), photos(user, kind).filter(entry=entry_pk).count(), _least_certain(said)) from None
            raise
    return _least_certain(said)


def delete_check_in(user, pk):
    """The check-in and its photos. Returns what `delete_photos_of` said."""
    with transaction.atomic():
        _lock(user, pk)
    how = delete_photos_of(user, pk, MODULE)
    with transaction.atomic():
        entry = _lock(user, pk)
        if entry.photos.exists():
            raise Refused("A photo was added while this check-in was being deleted. Delete it again to remove that one too.")
        entry.delete()
    return how


def delete_photo(user, pk, kind=MODULE):
    """(the photo as it was, what `_remove` said about the file)."""
    return _remove(user, pk, kind)


# ---- the member's Drive -------------------------------------------------------------------------------------------------

def connection(user):
    return DriveConnection.objects.filter(user=user).first()


def _require_drive(user):
    """At least one kind of photos is on, and stays on until the write commits."""
    on = [k for k in MODELS if k in days.enabled(user)]
    days.require_on(user, on[0] if on else MODULE)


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
    _require_drive(user)
    old = DriveConnection.objects.select_for_update().filter(user=user).first()
    same = old is not None and old.account_id == account_id
    if old and not same and any(photos(user, k).exists() for k in MODELS):
        raise Refused(f"Your photos are in the Google Drive of {old.address}. Connect that account, or delete the photos here first.")
    try:
        with transaction.atomic():
            DriveConnection.objects.update_or_create(user=user, defaults={
                "account_id": account_id, "address": address, "key": uuid.uuid4(), **drive.fields(user.pk, got),
                **{f: getattr(old, f) if same else empty for field, replaced, *_ in drive.FOLDERS.values() for f, empty in ((field, ""), (replaced, []))}})
    except IntegrityError:
        raise Refused(TAKEN) from None
    return None if same else old


def disconnect(user):
    """End our access. The photos stay in the member's Drive, and connecting the same account shows them again. Unless
    Google confirms it, the connection stays (drive.Unavailable), so that it can be tried again."""
    with transaction.atomic():
        _require_drive(user)
    conn = connection(user)
    if conn is None or not conn.connected:
        return
    drive.end(conn)
    drive.forget(conn)


def drive_access(user, fresh=False, folder=""):
    """(token, connection, the id of the folder for the kind of photo in `folder`, or ""). For the browser, and only ever for the member's own Drive."""
    conn = connection(user)
    access = drive.token(conn, fresh)
    if not folder:
        return access, conn, ""
    try:
        return access, conn, drive.folder(conn, access, folder)
    except drive.Rejected:
        access = drive.token(conn, fresh=True)
        return access, conn, drive.folder(conn, access, folder)


# ---- for an AI app the member lets look ----------------------------------------------------------------------------------

COPY_SIZE, COPY_BYTES = 1024, 66_000  # as base64 under 90,000 characters: what AI apps take in one answer


def small_copy(user, photo_pk, kind=MODULE):
    """(a small JPEG of one of the member's own photos, the key of the connection it came through). Fetched from their Drive and
    never stored. The caller has checked that they share this kind, and asks `still_connected` before it passes the picture on.
    Not inside a transaction (drive.token). The file must still be in a folder for this kind, also by the time it is here: the
    member may have moved it, and sharing one kind is not sharing the other."""
    p = photos(user, kind).filter(pk=photo_pk).first()
    if p is None:
        raise NotThere("There is no such photo.")
    conn = connection(user)
    try:
        data, there = _fetch(conn, drive.token(conn), p.drive_id, kind)
    except drive.Rejected:
        data, there = _fetch(conn, drive.token(conn, fresh=True), p.drive_id, kind)
    if data is None:
        raise NotThere("Google couldn't find this photo's file.")
    if not there:
        raise NotThere("This photo's file isn't in its photo folder in Google Drive any more.")
    return _shrink(data), conn.key


def _fetch(conn, access, drive_id, kind):
    field, old, *_rest = drive.FOLDERS[kind]
    data = drive.download(access, drive_id)
    return data, data is not None and drive.is_photo([getattr(conn, field), *getattr(conn, old)], access, drive_id)


def still_connected(user, key):
    """The member's Drive is connected, and never was disconnected since this key was read."""
    return DriveConnection.objects.filter(user=user, key=key).exclude(refresh_token=b"").exists()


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


def _shared(conn, kind):
    """The other kind has a folder in this Drive too, so the connection stays when this kind is deleted."""
    return any(getattr(conn, field) for k, (field, *_rest) in drive.FOLDERS.items() if k != kind)


def stored(user, kind=MODULE):
    """What Your data counts besides the entries. The connection counts for a kind that can end it."""
    conn = connection(user)
    counts = conn is not None and not _shared(conn, kind) and (kind == MODULE or bool(conn.meal_folder_id))
    return counts + (photos(user, MEALS).count() if kind == MEALS else 0)


def delete_all(user, kind=MODULE):
    """Everything of this kind but the entries, which the caller deletes if they are its own. The folder goes to the trash of
    their Drive, and our access ends unless the other kind still needs it: signals.py then sees to both. Returns what
    `stored` counted."""
    n = stored(user, kind)
    if kind == MODULE:
        PhotoSchedule.objects.filter(user=user).delete()
    else:
        photos(user, MEALS).delete()
    conn = DriveConnection.objects.select_for_update().filter(user=user).first()
    if conn is None or (kind == MEALS and not conn.meal_folder_id):
        return n
    if not _shared(conn, kind):
        conn.delete()
        return n
    field, old, *_rest = drive.FOLDERS[kind]
    if getattr(conn, field):
        DriveConnection.objects.filter(pk=conn.pk).update(**{field: "", old: []})  # `conn` still says which folders those were
        transaction.on_commit(lambda: drive.leave_folder(conn, kind), robust=True)
    return n


# ---- adding a photo ---------------------------------------------------------------------------------------------------

def view_name(user, text):
    """One spelling per view, so the same view matches across dates."""
    text = " ".join(text.split())[:40]
    known = [*VIEWS, *photos(user).values_list("view", flat=True).distinct()]
    return next((v for v in known if v.lower() == text.lower()), text)


USED = "That file is already used for another photo."


def recorded(user, drive_id):
    """Whether this file is one of the member's own photos, of either kind. Says nothing about anyone else's."""
    return any(photos(user, kind).filter(drive_id=drive_id).exists() for kind in MODELS)


def _claim(drive_id):
    """One file is one photo, across both tables and all members. The lock is on the file's id for the whole database until
    the transaction ends, so whoever comes second sees what the first one recorded."""
    with db.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 59))", [drive_id])
    if any(m.objects.filter(drive_id=drive_id).exists() for m in MODELS.values()):
        raise Refused(USED)


def _addable(user, entry_pk, view, drive_id):
    """(check-in, locked; the view's name; this very photo when it is already recorded). Refuses what can't be added."""
    entry = _lock(user, entry_pk)
    view = view_name(user, view)
    known = entry.photos.filter(drive_id=drive_id, view=view).first()
    if known:
        return entry, view, known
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


def _addable_meal(user, entry_pk, drive_id):
    """(meal, locked; this very photo when it is already recorded). Refuses what can't be added."""
    days.require_on(user, MEALS)
    entry = DayEntry.objects.select_for_update().get(pk=entry_pk, user=user, module=ENTRIES[MEALS])
    known = entry.meal_photos.filter(drive_id=drive_id).first()
    if known:
        return entry, known
    if entry.date > user.profile.today():
        raise Refused("That meal is planned for a later day. Add photos on the day.")
    if entry.status == "skipped":
        raise Refused("That meal is recorded as skipped. Undo that first.")
    if entry.meal_photos.count() >= MAX_MEAL_PHOTOS:
        raise Refused(f"A meal can have {MAX_MEAL_PHOTOS} photos.")
    return entry, None


def add_meal_photo(user, entry_pk, drive_id, key, width, height, view=""):
    """Record a photo of a meal. What became of the meal stays as it is: only the member says that they ate it."""
    from nutrition.services import meal_of

    def write(entry):
        meal = meal_of(entry)
        if meal.pk is None:  # an entry from the short form: from now on it is changed and deleted with the meals
            meal.save()
        return MealPhoto.objects.create(entry=entry, drive_id=drive_id, width=width, height=height)
    return _add(user, MEALS, lambda: _addable_meal(user, entry_pk, drive_id), write, drive_id, key)


def add_photo(user, entry_pk, view, drive_id, key, width, height):
    """Record a photo of a check-in, and mark the check-in done."""
    def check():
        entry, _view, known = _addable(user, entry_pk, view, drive_id)
        return entry, known

    def write(entry):
        photo = ProgressPhoto.objects.create(entry=entry, view=view_name(user, view), drive_id=drive_id, width=width, height=height)
        if entry.status == "skipped":
            days.record(user, entry.pk, "planned")
        days.record(user, entry.pk, "done")
        return photo
    return _add(user, MODULE, check, write, drive_id, key)


def _add(user, kind, check, write, drive_id, key):
    """Record a photo the member's browser has just put in their Drive. `key` is the connection it was sent with. Google is
    asked first whether the file is what the browser says: later we delete it by this id. Until Google has said that it is in the member's own folder for
    this kind, nothing in the answer tells whether we know the file. Saying the same thing again is fine: the browser does
    that when an answer got lost."""
    with transaction.atomic():
        _entry, known = check()
    if known:
        return known
    conn = connection(user)
    if conn is None or not conn.connected:
        raise Refused("Connect Google Drive first.")
    if conn.key != key:
        raise Refused(CHANGED)
    field = drive.FOLDERS[kind][0]
    folder = getattr(conn, field)
    try:
        try:
            found = drive.is_photo([folder], drive.token(conn), drive_id)
        except drive.Rejected:
            found = drive.is_photo([folder], drive.token(conn, fresh=True), drive_id)
    except drive.NotConnected:
        raise Refused(CHANGED) from None
    if not found:
        raise NotThere("The photo isn't in your photo folder in Google Drive, so it wasn't added. Choose it again.")
    with transaction.atomic():
        entry, known = check()
        if known:
            return known
        if not DriveConnection.objects.select_for_update().filter(user=user, key=key, **{field: folder}).exists():
            raise Refused(CHANGED)
        _claim(drive_id)
        return write(entry)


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
