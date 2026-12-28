"""The member's own Google Drive, where their progress photos live (docs/GOOGLE-DRIVE.md).

The browser sends and reads photos itself (photos.js) with the short-lived access token from `token`. The one time a photo
passes through this server is `download`, for an AI app the member lets look at it; it is never stored. The server keeps the
long-lived token encrypted, makes the folder, and deletes files. The only scope is
drive.file, so Google shows this app nothing but the files it made. No token, code or file id ever goes into a log."""
import base64
import datetime as dt
import hashlib
import logging
import time
import uuid
from contextvars import ContextVar
from urllib.parse import quote, urlencode

import requests
from django.conf import settings
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from coach import vault

from .models import DriveConnection

log = logging.getLogger("project12.photos")
SCOPE = "https://www.googleapis.com/auth/drive.file"
AUTHORIZE = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
REVOKE = "https://oauth2.googleapis.com/revoke"
API = "https://www.googleapis.com/drive/v3"
FOLDER = "Project12 progress photos"
FOLDER_TYPE = "application/vnd.google-apps.folder"
TIMEOUT = (3, 6)  # seconds; the server has two workers
SPARE = dt.timedelta(minutes=10)  # an access token handed out lasts at least this long


class Unavailable(Exception):
    """Google can't be reached, or answered with something we can't use."""


class Rejected(Unavailable):
    """Google no longer takes this access token. A new one may work."""


class NotConnected(Exception):
    """No access: never connected, disconnected, ended by the member or Google, or replaced since this call began."""


def _call(method, url, token=None, **kw):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        return requests.request(method, url, headers=headers, timeout=TIMEOUT, allow_redirects=False, **kw)
    except requests.RequestException as e:
        log.warning("google drive: %s", type(e).__name__)  # the exception's own text has the address in it
        raise Unavailable from None


def _json(r):
    """The answer of a call that worked."""
    if r.status_code == 401:
        raise Rejected
    if r.status_code != 200:
        log.warning("google drive: answered %s", r.status_code)
        raise Unavailable
    try:
        data = r.json()
    except ValueError:
        raise Unavailable from None
    if not isinstance(data, dict):
        raise Unavailable
    return data


def _seal(user_id, value):
    return vault.seal(user_id, value, purpose="drive")


# ---- connecting -------------------------------------------------------------------------------------------------------

def redirect_uri():
    return settings.PUBLIC_BASE_URL + reverse("photos:drive_callback")


def authorize_url(state, verifier):
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return AUTHORIZE + "?" + urlencode({
        "client_id": settings.GOOGLE_CLIENT_ID, "redirect_uri": redirect_uri(), "response_type": "code", "scope": SCOPE, "state": state,
        "access_type": "offline", "prompt": "consent select_account", "code_challenge": challenge, "code_challenge_method": "S256"})


def _tokens(**data):
    return _call("POST", TOKEN, data={"client_id": settings.GOOGLE_CLIENT_ID, "client_secret": settings.GOOGLE_CLIENT_SECRET, **data})


def exchange(code, verifier):
    """(tokens as Google gave them, account id, address) for the code of a finished consent."""
    got = _json(_tokens(grant_type="authorization_code", code=code, code_verifier=verifier, redirect_uri=redirect_uri()))
    if not got.get("refresh_token") or not got.get("access_token") or SCOPE not in str(got.get("scope", "")).split():
        raise Unavailable
    who = _json(_call("GET", f"{API}/about", got["access_token"], params={"fields": "user(permissionId,emailAddress)"})).get("user") or {}
    if not who.get("permissionId"):
        raise Unavailable
    return got, who["permissionId"], who.get("emailAddress", "")


def fields(user_id, got):
    """The stored form of an access token, and of a refresh token when there is one."""
    out = {"access_token": _seal(user_id, got["access_token"]),
           "expires_at": timezone.now() + dt.timedelta(seconds=int(got.get("expires_in", 0)))}
    if got.get("refresh_token"):
        out["refresh_token"] = _seal(user_id, got["refresh_token"])
    return out


def _update(conn, **values):
    """Change this very connection. False when it has ended or been replaced since `conn` was read."""
    return bool(DriveConnection.objects.filter(pk=conn.pk, key=conn.key).update(**values))


def forget(conn):
    """Drop the tokens only: the photos are still known."""
    _update(conn, key=uuid.uuid4(), refresh_token=b"", access_token=b"", expires_at=None)


def _refresh(conn):
    """Google's answer with a new access token."""
    r = _tokens(grant_type="refresh_token", refresh_token=vault.unseal(conn.user_id, conn.refresh_token, purpose="drive").reveal())
    if r.status_code == 400 and "invalid_grant" in r.text:  # access ended on Google's side
        raise NotConnected
    got = _json(r)
    if not got.get("access_token"):
        raise Unavailable
    return got


def _stored(conn):
    if conn.access_token and conn.expires_at > timezone.now() + SPARE:
        return vault.unseal(conn.user_id, conn.access_token, purpose="drive").reveal()


def token(conn, fresh=False):
    """An access token for this Drive. Not inside a transaction: when access has ended, that is stored."""
    if conn is None or not conn.connected:
        raise NotConnected
    try:
        have = None if fresh else _stored(conn)
        if have:
            return have
        got = _refresh(conn)
    except (vault.VaultError, NotConnected):  # VaultError: the server's secret changed
        forget(conn)
        raise NotConnected from None
    if not _update(conn, **fields(conn.user_id, {**got, "refresh_token": None})):
        raise NotConnected
    return got["access_token"]


def revoke(refresh):
    """End this app's access to the account. Raises Unavailable unless Google confirms it, or says it had already ended."""
    r = _call("POST", REVOKE, data={"token": refresh})
    if r.status_code != 200 and not (r.status_code == 400 and "invalid_token" in r.text):
        log.warning("google drive: revoke answered %s", r.status_code)
        raise Unavailable


def end(conn):
    """Revoke the access of a connection that has one."""
    try:
        refresh = vault.unseal(conn.user_id, conn.refresh_token, purpose="drive").reveal()
    except vault.VaultError:
        raise Unavailable from None  # we can't open it any more, so we can't end it either
    revoke(refresh)


# ---- files -------------------------------------------------------------------------------------------------------------

def _file(file_id):
    return f"{API}/files/{quote(file_id, safe='')}"


@transaction.atomic
def folder(conn, access):
    """The id of the photo folder, made again when it is gone or in the trash: a photo added there would be lost with it.
    The connection stays locked meanwhile, so two first photos at once get the same folder."""
    now = DriveConnection.objects.select_for_update().filter(pk=conn.pk, key=conn.key).first()
    if now is None:
        raise NotConnected
    if now.folder_id:
        r = _call("GET", _file(now.folder_id), access, params={"fields": "trashed"})
        if r.status_code != 404 and not _json(r).get("trashed"):
            return now.folder_id
        now.old_folders = [*now.old_folders, now.folder_id]
    now.folder_id = _json(_call("POST", f"{API}/files", access, params={"fields": "id"}, json={"name": FOLDER, "mimeType": FOLDER_TYPE}))["id"]
    now.save(update_fields=["folder_id", "old_folders"])
    return now.folder_id


def is_photo(conn, access, file_id):
    """Whether this is a JPEG in the member's photo folder, by Google's own description of it. Never asks for the picture."""
    r = _call("GET", _file(file_id), access, params={"fields": "id,mimeType,trashed,parents"})
    if r.status_code == 404:
        return False
    f = _json(r)
    return (f.get("id") == file_id and f.get("mimeType") == "image/jpeg" and f.get("trashed") is False
            and bool(conn.folder_id) and f.get("parents") == [conn.folder_id])


def download(access, file_id, most=8_000_000):
    """The bytes of one photo, or None when Google can't find it. In memory only."""
    r = _call("GET", _file(file_id), access, params={"alt": "media"}, stream=True)
    try:
        if r.status_code == 404:
            return None
        if r.status_code == 401:
            raise Rejected
        if r.status_code != 200:
            log.warning("google drive: download answered %s", r.status_code)
            raise Unavailable
        data, until = b"", time.monotonic() + 15
        for part in r.iter_content(65536):
            data += part
            if len(data) > most or time.monotonic() > until:
                raise Unavailable
        return data
    except requests.RequestException as e:
        log.warning("google drive: %s", type(e).__name__)
        raise Unavailable from None
    finally:
        r.close()


def delete(access, file_id):
    """Delete one photo for good. True when Google confirms it. False when it can't find the file: that is also its answer
    for a file this app may no longer see, so the file may still be in the member's Drive."""
    r = _call("DELETE", _file(file_id), access)
    if r.status_code == 401:
        raise Rejected
    if r.status_code not in (200, 204, 404):
        log.warning("google drive: delete answered %s", r.status_code)
        raise Unavailable
    return r.status_code != 404


# ---- leaving -----------------------------------------------------------------------------------------------------------

BY_HAND = "Remove Project12 yourself at https://myaccount.google.com/connections"
_left = ContextVar("photos_left", default="")


def parting_words():
    """What the last `leave` in this request has to tell the member; "" when there was none. Read once."""
    text = _left.get()
    _left.set("")
    return text


def _to_trash(conn):
    """True when Google confirmed that every photo folder is in the trash. A folder it can't find may still be there
    (`delete`)."""
    done = True
    try:
        access = _stored(conn) or _refresh(conn)["access_token"]
        for folder_id in filter(None, [conn.folder_id, *conn.old_folders]):
            r = _call("PATCH", _file(folder_id), access, params={"fields": "id"}, json={"trashed": True})
            if r.status_code != 200:
                log.warning("google drive: folder not moved to the trash, answered %s", r.status_code)
                done = False
    except (Unavailable, NotConnected, vault.VaultError):
        return False
    return done


def leave(conn):
    """After a member deleted all their photos here, or their account, or chose another Google account: the folder goes to
    the trash of their Drive, where they have 30 days to take it back, and our access ends. The connection is already
    deleted here, so whatever Google doesn't confirm is for the member to finish: `parting_words` tells them."""
    if not conn.connected:
        _left.set("Your progress photos are still in your Google Drive, because it wasn't connected." if conn.folder_id else "")
        return
    words = ("Your photo folder is in the trash of your Google Drive." if _to_trash(conn) else
             "Google didn't confirm that your photo folder is in the trash, so it may still be in your Google Drive. You can delete it there.") if conn.folder_id else ""
    try:
        end(conn)
    except Unavailable:
        log.warning("google drive: access of a deleted connection not confirmed as ended")
        words += f" Google didn't confirm that our access has ended. {BY_HAND}."
    _left.set(words.strip())
