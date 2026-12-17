"""Browser regression suite (Playwright, Chromium) against pytest-django's live server.

Each test gets its own database. Accounts are seeded with the ORM and signed in by cookie, except the signup test,
which goes through the real forms. Skipped automatically when Playwright or its browser isn't installed.
"""
import importlib.util
import os
import pathlib

import pytest

# Re-export the root conftest's helpers: this file shadows the name `conftest` for modules in this folder.
_spec = importlib.util.spec_from_file_location("p12_root_conftest", pathlib.Path(__file__).parents[2] / "conftest.py")
_root = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_root)
make_user, due = _root.make_user, _root.due

os.environ.setdefault("DJANGO_ALLOW_ASYNC_UNSAFE", "true")  # Playwright's sync API runs an event loop in this thread
if os.path.isdir("/opt/pw-browsers"):
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", "/opt/pw-browsers")

sync_api = pytest.importorskip("playwright.sync_api")

PHONE = {"viewport": {"width": 412, "height": 846}, "device_scale_factor": 1, "is_mobile": True, "has_touch": True}
NARROW = {"viewport": {"width": 320, "height": 640}, "device_scale_factor": 1, "is_mobile": True, "has_touch": True}


@pytest.fixture(scope="session")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # noqa: BLE001
            pytest.skip(f"no Chromium for Playwright: {e}")
        yield b
        b.close()


@pytest.fixture
def new_page(browser, live_server):
    """new_page(user=None, **context_options) -> page with JS errors collected on page.errors."""
    contexts = []

    def make(user=None, **opts):
        ctx = browser.new_context(base_url=live_server.url, **{**PHONE, **opts})
        contexts.append(ctx)
        if user is not None:
            from django.test import Client
            c = Client()
            c.force_login(user)
            ctx.add_cookies([{"name": "sessionid", "value": c.cookies["sessionid"].value, "url": live_server.url}])
        page = ctx.new_page()
        page.errors = []
        page.on("pageerror", lambda e: page.errors.append(str(e)))
        page.on("dialog", lambda d: d.accept())
        return page
    yield make
    for ctx in contexts:
        ctx.close()
