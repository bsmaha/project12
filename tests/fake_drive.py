"""A stand-in for Google: the sign-in answers and the few Drive calls the app makes, for the server (`request`) and for the
browser (`route`). It keeps files in memory and, like drive.file, shows an account only its own. It refuses what Google's
documentation doesn't allow, so that a test can't pass with a request the real one would turn down."""
import json
import re
from urllib.parse import parse_qs, urlsplit

import requests

SCOPE = "https://www.googleapis.com/auth/drive.file"
FOLDER = "application/vnd.google-apps.folder"


def related(content_type, raw):
    """The (metadata, media type, media) of a multipart/related upload, or None when Google wouldn't take it
    (developers.google.com/workspace/drive/api/guides/manage-uploads#multipart)."""
    m = re.fullmatch(r"multipart/related; ?boundary=([\w-]{1,70})", content_type)
    if not m:
        return None
    mark = b"--" + m[1].encode()
    if not raw.startswith(mark + b"\r\n") or not raw.rstrip(b"\r\n").endswith(b"\r\n" + mark + b"--"):
        return None
    parts = raw[len(mark) + 2:raw.rindex(b"\r\n" + mark + b"--")].split(b"\r\n" + mark + b"\r\n")
    if len(parts) != 2:
        return None
    (about_type, about), (media_type, media) = ((h.decode().partition("Content-Type: ")[2], b) for h, _, b in (p.partition(b"\r\n\r\n") for p in parts))
    if about_type != "application/json; charset=UTF-8" or not media_type:
        return None
    return json.loads(about), media_type, media


class FakeDrive:
    def __init__(self):
        self.account, self.address = "perm-1", "member@example.com"  # who signs in next
        self.files, self.calls, self.n = {}, [], 0
        self.live, self.grants = {}, {}  # access tokens and refresh tokens that work, with their account
        self.down, self.scope = False, SCOPE
        self.forgets = False  # after access ends, Google no longer shows the app its earlier files, even once it is back
        self.fails = {}  # (method, start of the path) -> the status to answer instead
        self.before = None  # called with (method, path) while a call is on its way

    def settings(self, settings):
        import base64
        settings.GOOGLE_CLIENT_ID, settings.GOOGLE_CLIENT_SECRET = "client-id", "client-secret"
        settings.COACH_SECRET = base64.b64encode(b"k" * 32).decode()

    def new_id(self, kind):
        self.n += 1
        return f"{kind}_{self.n:012d}"

    def access(self, account=None):
        token = self.new_id("access-Synthetic-token")
        self.live[token] = account or self.account
        return token

    def consent(self, account=None):
        """What Google gives after a member allowed access."""
        refresh = self.new_id("refresh-Synthetic-token")
        self.grants[refresh] = account or self.account
        return {"access_token": self.access(account), "expires_in": 3599, "refresh_token": refresh, "scope": self.scope}

    def end(self, account=None):
        """The member removes the app's access in their Google account: every token of it stops working."""
        for tokens in (self.live, self.grants):
            for t in [t for t, a in tokens.items() if account in (None, a)]:
                del tokens[t]
        if self.forgets:
            for f in self.files.values():
                if account in (None, f["owner"]):
                    f["owner"] = None

    def put(self, name, data, parent="", mime="image/jpeg", owner=None, file_id=None):
        file_id = file_id or self.new_id("file")
        self.files[file_id] = {"name": name, "data": data, "parent": parent, "mime": mime, "trashed": False, "owner": owner or self.account}
        return file_id

    @property
    def photos(self):
        return {k: f for k, f in self.files.items() if f["mime"] != FOLDER}

    @property
    def folders(self):
        return {k: f for k, f in self.files.items() if f["mime"] == FOLDER}

    def answer(self, method, url, headers, form=None, body=None, raw=b"", content_type=""):
        """(status, dict or bytes) as Google would give it."""
        u = urlsplit(url)
        q = {**{k: v[0] for k, v in parse_qs(u.query).items()}}
        self.calls.append((method, u.netloc + u.path))
        if self.before:
            self.before(method, u.path)
        for (m, start), status in self.fails.items():
            if m == method and u.path.startswith(start):
                return status, {"error": {"code": status}}
        if u.netloc == "oauth2.googleapis.com":
            if u.path == "/revoke":
                account = self.grants.get(form["token"]) or self.live.get(form["token"])
                if not account:
                    return 400, {"error": "invalid_token"}
                self.end(account)
                return 200, {}
            if form["grant_type"] == "refresh_token":
                if form["refresh_token"] not in self.grants:
                    return 400, {"error": "invalid_grant"}
                return 200, {"access_token": self.access(self.grants[form["refresh_token"]]), "expires_in": 3599}
            self.form = form
            return 200, self.consent()
        account = self.live.get(headers.get("Authorization", headers.get("authorization", "")).removeprefix("Bearer "))
        if not account:
            return 401, {"error": {"code": 401}}
        mine = {k: f for k, f in self.files.items() if f["owner"] == account}
        if u.path == "/drive/v3/about":
            return 200, {"user": {"permissionId": self.account, "emailAddress": self.address}}
        if u.path == "/drive/v3/files/generateIds":
            assert q["type"] == "files" and q["space"] == "drive"
            return 200, {"ids": [self.new_id("file") for _ in range(int(q["count"]))]}
        if u.path == "/upload/drive/v3/files":
            assert q["uploadType"] == "multipart"
            parts = related(content_type, raw)
            if not parts or parts[1] != parts[0]["mimeType"]:
                return 400, {"error": {"code": 400}}
            about, mime, data = parts
            if about["id"] in self.files:
                return 409, {"error": {"code": 409}}
            if about["parents"][0] not in mine:
                return 404, {}
            return 200, {"id": self.put(about["name"], data, about["parents"][0], mime, account, about["id"])}
        if u.path == "/drive/v3/files" and method == "POST":
            return 200, {"id": self.put(body["name"], b"", mime=body["mimeType"], owner=account)}
        file_id = re.fullmatch(r"/drive/v3/files/([\w-]+)", u.path)[1]
        if file_id not in mine:
            return 404, {}
        f = self.files[file_id]
        if method == "DELETE":
            del self.files[file_id]
            return 204, b""
        if method == "PATCH":
            f.update(body)
            return 200, {"id": file_id}
        if q.get("alt") == "media":
            return 200, f["data"]
        known = {"id": file_id, "mimeType": f["mime"], "trashed": f["trashed"], "parents": [f["parent"] or "root"]}
        return 200, {k: known[k] for k in q["fields"].split(",")}

    def request(self, method, url, headers=None, timeout=None, allow_redirects=True, params=None, data=None, json=None, stream=False):
        """Replaces requests.request in photos.drive."""
        assert timeout and not allow_redirects
        if self.down:
            raise requests.ConnectionError("no route to " + url)
        url = requests.Request(method, url, params=params).prepare().url
        status, out = self.answer(method, url, headers or {}, form=data, body=json)
        r = requests.Response()
        r.status_code = status
        r._content_consumed = True
        r._content = out if isinstance(out, bytes) else __import__("json").dumps(out).encode()
        return r

    def route(self, route):
        """For page.route("https://www.googleapis.com/**"): what the browser itself asks."""
        r = route.request
        cors = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "authorization,content-type",
                "Access-Control-Allow-Methods": "DELETE,GET,PATCH,POST"}
        if r.method == "OPTIONS":
            return route.fulfill(status=200, headers=cors)
        if self.down:
            return route.abort()
        status, out = self.answer(r.method, r.url, r.headers, raw=r.post_data_buffer or b"", content_type=r.headers.get("content-type", ""))
        route.fulfill(status=status, headers={**cors, "Content-Type": "image/jpeg" if isinstance(out, bytes) else "application/json"},
                      body=out if isinstance(out, bytes) else json.dumps(out))
