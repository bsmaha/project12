"""Public launch pages in a real browser at phone size: consent banner works without JavaScript changes elsewhere,
the contact form sends through the mock backend. No Google request is ever made: the route is blocked and counted."""
import os

import pytest
from django.core import mail
from test_browser import no_overflow


pytestmark = pytest.mark.django_db(transaction=True)


def shot(page, name):
    d = os.environ.get("P12_SHOTS")
    if d:
        page.screenshot(path=os.path.join(d, f"{name}.png"), full_page=True)


def test_consent_banner_and_contact_form(new_page, settings):
    from training import catalog as c
    from training.models import Exercise, ExerciseAlternative
    c.load_catalog(Exercise, ExerciseAlternative)
    settings.P12_GTM_ID = "GTM-TEST123"
    settings.P12_CONTACT_TO = "owner@example.test"
    page = new_page()
    google = []
    page.route("**/*googletagmanager.com/**", lambda r: (google.append(r.request.url), r.abort()))
    page.goto("/")
    assert page.get_by_text("May we count visits").is_visible()
    shot(page, "launch-1-banner")
    page.get_by_role("button", name="No thanks").click()
    assert not page.get_by_text("May we count visits").is_visible()
    assert google == []  # refused: nothing requested
    page.get_by_role("link", name="Analytics choice").click()
    page.get_by_role("button", name="Allow", exact=True).click()
    page.goto("/program/")
    page.wait_for_timeout(300)
    assert any("gtm.js?id=GTM-TEST123" in u for u in google)  # loads only now (blocked before leaving the machine)
    page.goto("/contact/")
    n = len(google)
    page.wait_for_timeout(300)
    assert len(google) == n  # never on the contact page
    page.get_by_label("Your name").fill("Sam Tester")
    page.get_by_label("Your email").fill("sam@example.test")
    page.get_by_label("Topic").select_option("feedback")
    page.get_by_label("Message").fill("The rows felt great this week, thanks.")
    shot(page, "launch-2-contact")
    page.get_by_role("button", name="Send").click()
    assert page.get_by_text("your message was sent").is_visible()
    assert len(mail.outbox) == 1
    assert no_overflow(page) and not page.errors


@pytest.mark.parametrize("width", [320, 412, 1280])
def test_home_features_open_one_at_a_time(new_page, settings, width, tmp_path):
    settings.P12_FULL_BODY = settings.PROJECT12_COACH_ENABLED = settings.P12_MCP_ENABLED = True
    (tmp_path / "project12-companion-1.0.0.apk").write_bytes(b"apk")
    (tmp_path / "companion.json").write_text('{"version": "1.0.0", "version_code": 1, "file": "project12-companion-1.0.0.apk", "size": 3, "sha256": "%s"}' % ("0" * 64))
    settings.P12_DOWNLOADS_DIR = str(tmp_path)
    page = new_page(viewport={"width": width, "height": 846})
    page.goto("/")
    page.evaluate("() => Promise.all([...document.images].map(i => { i.loading = 'eager'; return i.decode(); }))")  # fails if one is missing

    def opened():
        return page.locator("details.p12-feature[open]").evaluate_all("all => all.map(d => d.id)")

    def on_screen(code):
        return page.locator(f"#{code} summary").evaluate("s => { const r = s.getBoundingClientRect(); return r.top >= 0 && r.bottom <= innerHeight; }")
    assert opened() == ["training"] and no_overflow(page)
    shot(page, f"home-{width}")
    for code in ["nutrition", "supplements", "health", "ai", "training"]:
        page.locator(f"#{code} summary").click()
        page.wait_for_timeout(100)
        assert opened() == [code] and on_screen(code) and no_overflow(page)
        assert page.locator(f"#{code} li").first.is_visible()
    summary = page.locator("#training summary")
    assert summary.bounding_box()["height"] >= 48
    summary.focus()
    page.keyboard.press("Enter")
    assert opened() == []  # the open one can be closed too
    page.keyboard.press("Tab")
    page.keyboard.press("Space")
    page.wait_for_timeout(100)
    assert opened() == ["nutrition"]
    page.evaluate("() => { location.hash = 'ai'; }")
    page.wait_for_timeout(100)
    assert opened() == ["ai"] and on_screen("ai")
    assert not page.errors


def test_a_link_to_one_feature_section_opens_it(new_page):
    page = new_page()
    page.goto("/#health")
    page.wait_for_timeout(200)
    assert page.locator("details.p12-feature[open]").evaluate_all("all => all.map(d => d.id)") == ["health"]
    top = page.locator("#health summary").evaluate("s => s.getBoundingClientRect().top")
    assert 0 <= top < 846


def test_home_features_open_one_at_a_time_without_javascript(new_page):
    page = new_page(java_script_enabled=False)
    page.goto("/")
    page.locator("#nutrition summary").click()
    assert page.locator("#nutrition li").first.is_visible() and not page.locator("#training li").first.is_visible()


@pytest.mark.parametrize("width", [320, 412, 1280])
def test_home_with_two_ways_to_start(new_page, settings, width):
    settings.P12_OWN_PROGRAM = settings.P12_FULL_BODY = settings.PROJECT12_COACH_ENABLED = settings.P12_MCP_ENABLED = True
    page = new_page(viewport={"width": width, "height": 846})
    page.goto("/")
    page.evaluate("() => Promise.all([...document.images].map(i => { i.loading = 'eager'; return i.decode(); }))")
    assert no_overflow(page)
    shot(page, f"home-own-{width}")
    page.get_by_role("link", name="Choose your path").click()
    page.wait_for_timeout(100)
    assert 0 <= page.get_by_role("heading", name="Two ways to start").bounding_box()["y"] < 846
    for path in ["Follow Project12", "Build your own"]:
        assert page.get_by_role("link", name=path, exact=True).get_attribute("href") == "/account/signup/"
    assert not page.errors
