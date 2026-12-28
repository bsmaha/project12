"""A stand-in for Google: the sign-in answers and the few Drive calls the app makes, for the server (`request`) and for the
browser (`route`). It keeps files in memory and knows only what drive.file would show."""
import json
import re
from email.parser import BytesParser
from email.policy import HTTP
from urllib.parse import parse_qs, urlsplit

import requests

SCOPE = "https://www.googleapis.com/auth/drive.file"
FOLDER = "application/vnd.google-apps.folder"


class FakeDrive:
    def __init__(self):
        self.account, self.address = "perm-1", "member@example.com"
        self.files, self.calls, self.n = {}, [], 0
        self.live = set()  # access tokens that work
        self.refresh_ok, self.down, self.scope = True, False, SCOPE

    def settings(self, settings):
        import base64
        settings.GOOGLE_CLIENT_ID, settings.GOOGLE_CLIENT_SECRET = "client-id", "client-secret"
        settings.COACH_SECRET = base64.b64encode(b"k" * 32).decode()

    def new_id(self, kind):
        self.n += 1
        return f"{kind}_{self.n:012d}"

    def access(self):
        token = self.new_id("access-Synthetic-token")
        self.live.add(token)
        return token

    def put(self, name, data, parent="", mime="image/jpeg"):
        file_id = self.new_id("file")
        self.files[file_id] = {"name": name, "data": data, "parent": parent, "mime": mime, "trashed": False}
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
        if u.netloc == "oauth2.googleapis.com":
            if u.path == "/revoke":
                self.live.clear()
                self.refresh_ok = False
                return 200, {}
            if form["grant_type"] == "refresh_token":
                if not self.refresh_ok:
                    return 400, {"error": "invalid_grant"}
                return 200, {"access_token": self.access(), "expires_in": 3599}
            self.form = form
            self.refresh_ok = True
            return 200, {"access_token": self.access(), "expires_in": 3599, "refresh_token": "refresh-Synthetic-token", "scope": self.scope}
        if headers.get("Authorization", headers.get("authorization", "")).removeprefix("Bearer ") not in self.live:
            return 401, {"error": {"code": 401}}
        if u.path == "/drive/v3/about":
            return 200, {"user": {"permissionId": self.account, "emailAddress": self.address}}
        if u.path == "/upload/drive/v3/files":
            parts = BytesParser(policy=HTTP).parsebytes(b"Content-Type: " + content_type.encode() + b"\r\n\r\n" + raw).get_payload()
            about, data = json.loads(parts[0].get_payload(decode=True)), parts[1].get_payload(decode=True)
            if about["parents"][0] not in self.files:
                return 404, {}
            return 200, {"id": self.put(about["name"], data, about["parents"][0])}
        if u.path == "/drive/v3/files" and method == "POST":
            return 200, {"id": self.put(body["name"], b"", mime=body["mimeType"])}
        file_id = re.fullmatch(r"/drive/v3/files/([\w-]+)", u.path)[1]
        if file_id not in self.files:
            return 404, {}
        f = self.files[file_id]
        if method == "DELETE":
            del self.files[file_id]
            return 204, b""
        if method == "PATCH":
            f.update(body)
            return 200, {"id": file_id}
        return 200, f["data"] if q.get("alt") == "media" else {"trashed": f["trashed"]}

    def request(self, method, url, headers=None, timeout=None, allow_redirects=True, params=None, data=None, json=None):
        """Replaces requests.request in photos.drive."""
        assert timeout and not allow_redirects
        if self.down:
            raise requests.ConnectionError("no route to " + url)
        url = requests.Request(method, url, params=params).prepare().url
        status, out = self.answer(method, url, headers or {}, form=data, body=json)
        r = requests.Response()
        r.status_code = status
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
