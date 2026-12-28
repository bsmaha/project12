"""The member's own Google Drive, where their progress photos live (docs/GOOGLE-DRIVE.md).

Photos never pass through this server: the browser sends and reads them itself (photos.js) with the short-lived access
token from `token`. The server keeps the long-lived one encrypted, makes the folder, and deletes files. The only scope is
drive.file, so Google shows this app nothing but the files it made. No token, code or file id ever goes into a log."""
import base64
import datetime as dt
import hashlib
import logging
from urllib.parse import quote, urlencode

import requests
from django.conf import settings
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
TIMEOUT = (3, 6)  # seconds; the server has two workers
SPARE = dt.timedelta(minutes=10)  # an access token handed out lasts at least this long


class Unavailable(Exception):
    """Google can't be reached, or answered with something we can't use."""


class NotConnected(Exception):
    """No access: never connected, disconnected, or ended by the member or Google."""


def _call(method, url, token=None, **kw):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        return requests.request(method, url, headers=headers, timeout=TIMEOUT, allow_redirects=False, **kw)
    except requests.RequestException as e:
        log.warning("google drive: %s", type(e).__name__)  # the exception's own text has the address in it
        raise Unavailable from None


def _json(r):
    """The answer of a call that worked."""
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


def forget(conn):
    """Drop the tokens only: the photos are still known."""
    DriveConnection.objects.filter(pk=conn.pk).update(refresh_token=b"", access_token=b"", expires_at=None)


def token(conn, fresh=False):
    """An access token for this Drive. Not inside a transaction: when access has ended, that is stored."""
    if conn is None or not conn.connected:
        raise NotConnected
    try:
        if not fresh and conn.access_token and conn.expires_at > timezone.now() + SPARE:
            return vault.unseal(conn.user_id, conn.access_token, purpose="drive").reveal()
        refresh = vault.unseal(conn.user_id, conn.refresh_token, purpose="drive").reveal()
    except vault.VaultError:  # the server's secret changed
        forget(conn)
        raise NotConnected from None
    r = _tokens(grant_type="refresh_token", refresh_token=refresh)
    if r.status_code == 400 and "invalid_grant" in r.text:  # access ended on Google's side
        forget(conn)
        raise NotConnected
    got = _json(r)
    if not got.get("access_token"):
        raise Unavailable
    DriveConnection.objects.filter(pk=conn.pk).update(**fields(conn.user_id, {**got, "refresh_token": None}))
    return got["access_token"]


def revoke(conn, value):
    """End this app's access to the account, unless another member here uses the same one: Google ends it for both."""
    if not DriveConnection.objects.filter(account_id=conn.account_id).exclude(pk=conn.pk).exclude(refresh_token=b"").exists():
        _call("POST", REVOKE, data={"token": value})


# ---- files -------------------------------------------------------------------------------------------------------------

def _file(file_id):
    return f"{API}/files/{quote(file_id, safe='')}"


def folder(conn, access):
    """The id of the photo folder, made again when it is gone or in the trash: a photo added there would be lost with it."""
    if conn.folder_id:
        r = _call("GET", _file(conn.folder_id), access, params={"fields": "trashed"})
        if r.status_code != 404 and not _json(r).get("trashed"):
            return conn.folder_id
    made = _json(_call("POST", f"{API}/files", access, params={"fields": "id"},
                       json={"name": FOLDER, "mimeType": "application/vnd.google-apps.folder"}))
    conn.folder_id = made["id"]
    DriveConnection.objects.filter(pk=conn.pk).update(folder_id=conn.folder_id)
    return conn.folder_id


def delete(access, file_id):
    """Delete one photo for good. One that is already gone counts as deleted."""
    r = _call("DELETE", _file(file_id), access)
    if r.status_code not in (200, 204, 404):
        log.warning("google drive: delete answered %s", r.status_code)
        raise Unavailable


def leave(conn):
    """After a member deleted all their photos here, or their account: the folder goes to the trash of their Drive, where
    they have 30 days to take it back, and our access ends. Best effort, since their data here is already gone."""
    try:
        access = token(conn)
        if conn.folder_id:
            r = _call("PATCH", _file(conn.folder_id), access, params={"fields": "id"}, json={"trashed": True})
            if r.status_code != 200:
                log.warning("google drive: folder not moved to the trash, answered %s", r.status_code)
        revoke(conn, access)
    except NotConnected:
        pass
    except Unavailable:
        log.warning("google drive: a deleted member's photo folder may still be in their Drive")
