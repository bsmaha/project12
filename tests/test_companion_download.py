"""The Android companion download on the Health Connect page (issue #19): served same-origin from a folder outside
the checkout, only the file the release file names, and an honest "not available" state otherwise."""
import hashlib
import json

import pytest
from django.test import Client
from django.urls import reverse

APK = b"PK\x03\x04 synthetic test apk, not a real app"


def publish(folder, version="0.2.0", name=None, size=None, body=APK):
    name = name or f"project12-companion-{version}.apk"
    (folder / name).write_bytes(body)
    (folder / "companion.json").write_text(json.dumps({
        "version": version, "version_code": 2, "file": name, "size": len(body) if size is None else size,
        "sha256": hashlib.sha256(body).hexdigest()}))


@pytest.fixture
def downloads(tmp_path, settings):
    settings.P12_DOWNLOADS_DIR = str(tmp_path)
    return tmp_path


@pytest.mark.django_db
def test_published_apk_downloads_as_an_attachment(planned_user, client_for, downloads):
    publish(downloads)
    c = client_for(planned_user)
    page = c.get(reverse("health:overview")).content.decode()
    assert reverse("health:download_companion") in page and "0.2.0" in page
    r = c.get(reverse("health:download_companion"))
    assert r.status_code == 200 and b"".join(r.streaming_content) == APK
    assert r["Content-Type"] == "application/vnd.android.package-archive"
    assert r["Content-Disposition"] == 'attachment; filename="project12-companion-0.2.0.apk"'


@pytest.mark.django_db
@pytest.mark.parametrize("broken", ["missing", "size", "name", "symlink", "junk"])
def test_no_valid_release_means_unavailable_not_a_dead_button(planned_user, client_for, downloads, broken):
    if broken == "size":
        publish(downloads, size=len(APK) + 1)
    elif broken == "name":
        publish(downloads, name="other.apk")
    elif broken == "symlink":
        (downloads / "real.bin").write_bytes(APK)
        (downloads / "project12-companion-0.2.0.apk").symlink_to(downloads / "real.bin")
        (downloads / "companion.json").write_text(json.dumps({"version": "0.2.0", "version_code": 2, "size": len(APK),
                                                              "file": "project12-companion-0.2.0.apk", "sha256": "0" * 64}))
    elif broken == "junk":
        (downloads / "companion.json").write_text("{not json")
    c = client_for(planned_user)
    page = c.get(reverse("health:overview")).content.decode()
    assert reverse("health:download_companion") not in page and "isn't available for download" in page
    assert c.get(reverse("health:download_companion")).status_code == 404


@pytest.mark.django_db
def test_download_needs_a_signed_in_member(downloads):
    publish(downloads)
    r = Client().get(reverse("health:download_companion"))
    assert r.status_code == 302 and "login" in r["Location"]
