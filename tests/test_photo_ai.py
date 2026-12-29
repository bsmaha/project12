"""Progress photos for a connected AI app (docs/MCP.md, Progress photos): only with the member's permission and switch, only
their own, never kept. A stand-in for Google and drawn pictures only."""
import base64
import io
import json

import pytest
from django.urls import reverse
from PIL import Image

from connector import tools
from connector.models import ConnectorCall
from photos import services
from tests.test_mcp import call, connect as connect_app, on, result, rpc  # noqa: F401
from tests.test_photos import commit, connect as connect_drive, google, member, photo  # noqa: F401
from wellness import services as days

SCOPE = "training:read photos:read"


def jpeg(size=(1200, 1600), noise=False, **kw):
    im = Image.effect_noise(size, 90).convert("RGB") if noise else Image.new("RGB", size, "teal")
    out = io.BytesIO()
    im.save(out, "JPEG", quality=95, **kw)
    return out.getvalue()


def share(client, *features):
    return client.post(reverse("ai:consent"), {"training": "on", "features": list(features)})


def picture(user, google, view="Front", ago=0, data=None):  # noqa: F811
    p = photo(user, google, view, ago)
    google.files[p.drive_id]["data"] = data or jpeg()
    return p


def look(token, p):
    return result(call(token, "get_progress_photo", {"photo_id": str(getattr(p, "pk", p))}))


@pytest.fixture
def app(on, member, client_for):  # noqa: F811
    share(client_for(member), "photos:read")
    return connect_app(member, scope=SCOPE)[0]["access_token"]


def test_the_app_lists_and_sees_the_members_photos(app, member, google, commit):  # noqa: F811
    old, new = picture(member, google, "Side", 30), picture(member, google, data=jpeg(noise=True, comment=b"secret place"))
    listed = result(call(app, "list_progress_photos"))["structuredContent"]
    assert [(d["date"], [x["photo_id"] for x in d["photos"]]) for d in listed["days"]] == [(p.entry.date.isoformat(), [str(p.pk)]) for p in (new, old)]
    out = look(app, new)
    image, text = out["content"]
    assert "structuredContent" not in out and not out["isError"]  # some clients drop the picture when both are there
    assert image["type"] == "image" and image["mimeType"] == "image/jpeg" and len(image["data"]) < 90_000
    data = base64.b64decode(image["data"])
    assert b"secret place" not in data and max(Image.open(io.BytesIO(data)).size) <= 1024
    assert json.loads(text["text"])["view"] == "Front" and new.drive_id not in json.dumps(listed) + text["text"]
    assert not any(m in ("DELETE", "PATCH") for m, _ in google.calls)
    assert {c.error for c in ConnectorCall.objects.all()} == {""}


def test_it_needs_both_the_permission_and_the_switch(on, member, google, client_for):  # noqa: F811
    p, c = picture(member, google), client_for(member)
    both = connect_app(member, scope=SCOPE)[0]["access_token"]
    google.calls.clear()
    assert look(both, p)["structuredContent"]["error"] == "not_shared"
    assert result(call(both, "list_progress_photos"))["structuredContent"]["error"] == "not_shared"
    share(c, "photos:read")
    assert look(both, p)["content"][0]["type"] == "image"
    share(c)
    google.calls.clear()
    assert look(both, p)["structuredContent"]["error"] == "not_shared" and not google.calls


def test_an_app_without_the_permission_gets_none(on, member, google, client_for):  # noqa: F811
    p = picture(member, google)
    share(client_for(member), "photos:read")
    token = connect_app(member, scope=SCOPE, grant=[])[0]["access_token"]
    assert call(token, "get_progress_photo", {"photo_id": str(p.pk)}).status_code == 403
    assert not any("photo" in t["name"] for t in result(rpc(token, "tools/list"))["tools"])


def test_only_the_members_own_photos(app, member, google):  # noqa: F811
    from conftest import make_user
    other = make_user("other@example.com")
    days.set_enabled(other, ["photos"])
    google.account, google.address = "perm-2", "other@example.com"
    connect_drive(other, google)
    theirs = picture(other, google)
    google.calls.clear()
    for wrong in (theirs, "nonsense"):
        assert look(app, wrong)["structuredContent"]["error"] == "invalid_arguments"
    assert result(call(app, "list_progress_photos"))["structuredContent"]["days"] == [] and not google.calls


@pytest.mark.parametrize("how", ["switch", "feature", "disconnect", "deleted"])
def test_a_photo_on_its_way_is_not_sent_once_it_was_taken_back(app, member, google, client_for, monkeypatch, how):  # noqa: F811
    p, c, real = picture(member, google), client_for(member), services.small_copy

    def meanwhile(user, pk, kind):
        data = real(user, pk, kind)
        if how == "switch":
            share(c)
        elif how == "feature":
            days.set_enabled(member, [])
        elif how == "disconnect":
            tools.revoke_all(member)
        else:
            p.delete()
        return data
    monkeypatch.setattr(services, "small_copy", meanwhile)
    out = look(app, p)
    assert out["isError"] and [x["type"] for x in out["content"]] == ["text"]


def test_google_problems_are_said_and_an_old_token_is_renewed(app, member, google):  # noqa: F811
    p = picture(member, google)
    google.live.clear()
    assert look(app, p)["content"][0]["type"] == "image"
    google.files[p.drive_id]["data"] = b"\xff\xd8 not a picture"
    assert "isn't a picture" in look(app, p)["structuredContent"]["message"]
    google.fails[("GET", "/drive/v3/files/")] = 503
    assert "can't be reached" in look(app, p)["structuredContent"]["message"]
    google.fails.clear()
    google.files[p.drive_id]["owner"] = None
    assert "couldn't find" in look(app, p)["structuredContent"]["message"]
    google.end()
    assert "isn't connected" in look(app, p)["structuredContent"]["message"]


def test_photos_an_hour_are_limited(app, member, google, monkeypatch):  # noqa: F811
    p = picture(member, google)
    monkeypatch.setattr(tools, "PHOTOS_PER_HOUR", 1)
    assert not look(app, p)["isError"]
    assert look(app, p)["structuredContent"]["error"] == "rate_limited"


def test_the_pages_say_where_a_shared_photo_goes(on, member, client_for, settings):  # noqa: F811
    c = client_for(member)
    page = c.get(reverse("ai:consent")).content.decode()
    assert "sent to the company behind that app" in page and 'value="photos:read" role="switch"  aria' in page
    privacy = c.get(reverse("privacy")).content.decode()
    assert "never go to our server" not in privacy and "such as Anthropic for Claude" in privacy
