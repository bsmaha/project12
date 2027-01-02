"""Public launch readiness (issue #7): analytics only after opt-in and only on anonymous public pages, search
metadata, robots/sitemap, and the contact form (mock email, no stored messages). No live analytics IDs: the IDs
below are synthetic and nothing is fetched from Google."""
import pytest
from django.core import mail
from django.test import Client
from django.urls import reverse

from core import launch

GTM = "GTM-TEST123"
GA4 = "G-TEST12345"
PUBLIC = ["home", "program", "exercises", "equipment", "privacy", "safety"]


@pytest.fixture(autouse=True)
def _fresh(settings):
    from django.core.cache import cache
    cache.clear()
    settings.PUBLIC_BASE_URL = "https://project12.example"
    settings.P12_GTM_ID = ""
    settings.P12_GA4_ID = ""
    settings.P12_CONTACT_TO = "owner@example.test"


def tag_loaded(resp):
    return b"js/analytics.js" in resp.content and b'name="p12-analytics"' in resp.content


def consented(choice="granted"):
    c = Client()
    c.cookies[launch.CONSENT_COOKIE] = choice
    return c


@pytest.mark.django_db
def test_no_ids_means_no_tag_no_banner_and_default_csp(catalog):
    for name in PUBLIC:
        r = consented().get(reverse(name))
        assert not tag_loaded(r) and b"May we count visits" not in r.content
        assert "googletagmanager" not in r["Content-Security-Policy"]


@pytest.mark.django_db
def test_malformed_id_counts_as_not_configured(settings, catalog):
    settings.P12_GTM_ID = "GTM-<script>"
    assert launch.analytics_loader() is None
    assert not tag_loaded(consented().get(reverse("home")))


@pytest.mark.django_db
def test_asks_first_then_loads_only_after_allow(settings, catalog):
    settings.P12_GTM_ID = GTM
    first = Client().get(reverse("home"))
    assert b"May we count visits" in first.content and not tag_loaded(first)
    assert "googletagmanager" not in first["Content-Security-Policy"]
    c = Client()
    r = c.post(reverse("analytics_choice"), {"choice": "granted", "next": "/program/"})
    assert r.status_code == 302 and r["Location"] == "/program/"
    page = c.get(reverse("program"))
    assert tag_loaded(page) and GTM.encode() in page.content and b"May we count visits" not in page.content
    csp = page["Content-Security-Policy"]
    assert "https://*.googletagmanager.com" in csp.split("script-src")[1].split(";")[0]
    assert "unsafe-inline" not in csp.split("script-src")[1].split(";")[0]


@pytest.mark.django_db
def test_refusal_and_revocation(settings, catalog):
    settings.P12_GA4_ID = GA4
    c = Client()
    c.post(reverse("analytics_choice"), {"choice": "denied"})
    r = c.get(reverse("home"))
    assert not tag_loaded(r) and b"May we count visits" not in r.content and r.status_code == 200
    c.post(reverse("analytics_choice"), {"choice": "granted"})
    assert tag_loaded(c.get(reverse("home")))
    c.cookies["_ga"] = "GA1.1.123"
    r = c.post(reverse("analytics_choice"), {"choice": "denied"})
    assert r.cookies["_ga"]["max-age"] == 0  # Google's cookie on our domain is dropped on revocation
    assert not tag_loaded(c.get(reverse("home")))


@pytest.mark.django_db
def test_never_on_private_auth_contact_or_signed_in_pages(settings, planned_user, client_for):
    settings.P12_GTM_ID = GTM
    anon = consented()
    for name in ["login", "signup", "password_reset", "contact", "analytics_preferences"]:
        r = anon.get(reverse(name))
        assert not tag_loaded(r) and b"May we count visits" not in r.content, name
    member = client_for(planned_user)
    member.cookies[launch.CONSENT_COOKIE] = "granted"
    for name in ["home", "program", "today", "progress", "profile", "data:home"]:
        r = member.get(reverse(name))
        assert not tag_loaded(r) and b"May we count visits" not in r.content, name
        assert "googletagmanager" not in r.get("Content-Security-Policy", ""), name


@pytest.mark.django_db
def test_open_redirect_refused_and_bad_choice_rejected(catalog):
    c = Client()
    assert c.post(reverse("analytics_choice"), {"choice": "granted", "next": "https://evil.example/"})["Location"] == "/"
    assert c.post(reverse("analytics_choice"), {"choice": "maybe"}).status_code == 400


@pytest.mark.django_db
def test_public_pages_have_canonical_meta_og_and_are_indexable(catalog):
    for name in PUBLIC:
        r = Client().get(reverse(name))
        html = r.content.decode()
        assert f'<link rel="canonical" href="https://project12.example{reverse(name)}">' in html
        assert 'name="description" content="' in html and 'content=""' not in html.split('name="description"')[1][:12]
        assert 'property="og:image" content="https://project12.example/static/project12/img/og-card.png"' in html
        assert html.count("<h1") == 1, name
        assert "X-Robots-Tag" not in r


@pytest.mark.django_db
def test_exercise_page_has_its_own_description(catalog):
    from training.models import Exercise
    e = Exercise.objects.filter(published=True).exclude(summary="").first()
    html = Client().get(reverse("exercise", args=[e.slug])).content.decode()
    assert f"{e.name} · Project12" in html.split('property="og:title"')[1][:200]


@pytest.mark.django_db
def test_private_pages_are_noindex_and_absent_from_sitemap(planned_user, client_for, catalog):
    c = client_for(planned_user)
    for name in ["today", "profile", "data:home"]:
        assert c.get(reverse(name))["X-Robots-Tag"] == "noindex, nofollow"
    assert Client().get(reverse("login"))["X-Robots-Tag"] == "noindex, nofollow"
    sm = Client().get(reverse("sitemap")).content.decode()
    assert "https://project12.example/program/" in sm and "/exercises/" in sm
    for private in ["/app/", "/account/", "/api/", "/admin/", "/analytics/"]:
        assert private not in sm
    robots = Client().get(reverse("robots")).content.decode()
    assert "Disallow: /app/" in robots and "Sitemap: https://project12.example/sitemap.xml" in robots


# ---- contact -------------------------------------------------------------------------------------------------------

def good(**kw):
    return {"name": "Sam Tester", "email": "sam@example.test", "topic": "sponsorship",
            "message": "We make pull-up bars and would like to talk.", "organization": "Bar Co", **kw}


@pytest.mark.django_db
def test_contact_sends_one_email_to_configured_destination_and_stores_nothing(catalog):
    r = Client().post(reverse("contact"), good())
    assert r.status_code == 302
    assert len(mail.outbox) == 1
    m = mail.outbox[0]
    assert m.to == ["owner@example.test"] and m.reply_to == ["sam@example.test"]
    assert m.subject == "Project12 contact: Sponsorship or partnership"
    assert "Bar Co" in m.body
    assert b"owner@example.test" not in Client().get(reverse("contact")).content  # destination never shown


@pytest.mark.django_db
def test_contact_closed_without_destination(settings, catalog):
    settings.P12_CONTACT_TO = ""
    assert b"isn't open yet" in Client().get(reverse("contact")).content
    Client().post(reverse("contact"), good())
    assert mail.outbox == []


@pytest.mark.parametrize("bad", [{"email": "not-an-email"}, {"message": "hi"}, {"topic": "ads"},
                                 {"name": "Sam\r\nBcc: x@example.test"}, {"website": "javascript:alert(1)"}])
@pytest.mark.django_db
def test_contact_validation(bad, catalog):
    r = Client().post(reverse("contact"), good(**bad))
    assert r.status_code == 200 and mail.outbox == []


@pytest.mark.django_db
def test_contact_honeypot_and_rate_limit(catalog):
    Client().post(reverse("contact"), good(nickname="bot"))
    assert mail.outbox == []
    for _ in range(3):
        Client().post(reverse("contact"), good())
    assert Client().post(reverse("contact"), good()).status_code == 429  # 4th from the same email within an hour
    assert len(mail.outbox) == 3


@pytest.mark.django_db
def test_contact_provider_failure_keeps_the_message(monkeypatch, catalog):
    def boom(self, *a, **k):
        raise OSError("provider down")
    monkeypatch.setattr("django.core.mail.EmailMessage.send", boom)
    r = Client().post(reverse("contact"), good())
    assert r.status_code == 200 and b"be sent just now" in r.content and b"would like to talk" in r.content


@pytest.mark.django_db
def test_signed_in_footer_still_offers_contact(planned_user, client_for):
    assert reverse("contact").encode() in client_for(planned_user).get(reverse("home")).content


# ---- the features on the home page (#49) ------------------------------------------------------------------------------------

def tags():
    from core import features
    return {i["name"]: i["tag"] for g in features.groups() for i in g["items"]}


BEHIND_A_SWITCH = {"Full-body strength", "Meal photos", "AI-assisted food logging", "Progress photos", "Health Connect", "ChatGPT and Claude",
                   "Coach in the app", "Personalized suggestions", "Privacy controls"}


@pytest.fixture
def released(settings, tmp_path):
    """Every server switch on, with an Android release to download."""
    import json
    settings.P12_FULL_BODY = settings.P12_PHOTOS = settings.PROJECT12_COACH_ENABLED = settings.P12_MCP_ENABLED = True
    settings.P12_DOWNLOADS_DIR = str(tmp_path)
    (tmp_path / "project12-companion-1.0.0.apk").write_bytes(b"apk")
    (tmp_path / "companion.json").write_text(json.dumps({"version": "1.0.0", "version_code": 1, "file": "project12-companion-1.0.0.apk",
                                                         "size": 3, "sha256": "0" * 64}))
    return settings


@pytest.mark.django_db
def test_home_shows_every_group_and_how_to_turn_options_on(released, catalog):
    html = Client().get(reverse("home")).content.decode()
    for code in ["training", "nutrition", "supplements", "health", "ai"]:
        assert f'<details class="p12-feature" id="{code}" name="features"' in html
    assert "Start with the basics. Enable the optional features you need in Settings." in html
    assert "From zero to twelve." in html and "Coming soon" not in html
    assert all(name in html for name in tags())


def test_every_optional_module_is_on_the_home_page_as_optional(released):
    from wellness.modules import CODES
    shown = {"nutrition": "Meal planning", "supplements": "Schedules", "measurements": "Body measurements", "photos": "Progress photos",
             "meal_photos": "Meal photos", "strength": "Full-body strength"}
    assert set(shown) == set(CODES) - {"alcohol"}  # a new module needs a place on the home page. Alcohol tracking (#79) gets one when it is released
    assert "alcohol" not in Client().get(reverse("home")).content.decode().lower()
    assert {tags()[name] for name in shown.values()} == {"Optional"}


@pytest.mark.django_db
def test_what_the_server_has_not_released_is_coming_soon(settings, tmp_path, catalog):
    settings.P12_FULL_BODY = settings.P12_PHOTOS = settings.PROJECT12_COACH_ENABLED = False
    settings.P12_MCP_ENABLED = True  # does nothing without AI
    settings.P12_DOWNLOADS_DIR = str(tmp_path)
    assert {name for name, tag in tags().items() if tag == "Coming soon"} == BEHIND_A_SWITCH
    assert Client().get(reverse("home")).content.decode().count("Coming soon") == len(BEHIND_A_SWITCH)


@pytest.mark.parametrize("switch, soon", [
    ("P12_FULL_BODY", {"Full-body strength"}),
    ("P12_PHOTOS", {"Meal photos", "Progress photos", "AI-assisted food logging"}),
    ("P12_MCP_ENABLED", {"ChatGPT and Claude", "AI-assisted food logging"})])
def test_each_switch_marks_only_its_own_features(released, switch, soon):
    setattr(released, switch, False)
    assert {name for name, tag in tags().items() if tag == "Coming soon"} == soon


# ---- two ways to start (#66) ------------------------------------------------------------------------------------------------

NEW = ["Your program.", "Follow Project12", "Build your own", "Your own program", "Shared programs", "og-card-own.png"]


@pytest.mark.django_db
def test_own_programs_are_not_mentioned_while_the_switch_is_off(released, catalog):
    released.P12_SHARED_PROGRAMS = True  # does nothing alone
    html = Client().get(reverse("home")).content.decode()
    assert "From zero to twelve." in html and not [t for t in NEW if t in html]


@pytest.mark.django_db
def test_home_offers_both_paths_once_own_programs_are_on(released, catalog):
    released.P12_OWN_PROGRAM, released.P12_SHARED_PROGRAMS = True, False
    html = Client().get(reverse("home")).content.decode()
    assert not [t for t in NEW if t not in html]
    assert html.count("<h1") == 1 and html.count("Coming soon") == 1 and tags()["Shared programs"] == "Coming soon"
    head = html.split("</head>")[0]
    assert 'content="Project12 · My goal. Your program."' in head and "have your own AI" in head and "og-card.png" not in head
    released.P12_SHARED_PROGRAMS = True
    assert tags()["Shared programs"] == "Optional"
    assert "og-card.png" in Client().get(reverse("program")).content.decode()  # the other pages keep theirs


@pytest.mark.django_db
def test_signed_in_members_are_not_sent_to_sign_up_from_their_program(released, planned_user, client_for):
    released.P12_OWN_PROGRAM = True
    html = client_for(planned_user).get(reverse("home")).content.decode()
    assert f'href="{reverse("today")}" data-p12-event="cta_signup">Follow Project12' in html


def test_own_program_switches_are_off_by_default_and_shared_needs_own():
    import os
    import subprocess
    import sys
    from pathlib import Path
    root = Path(__file__).parents[1]
    clean = {k: v for k, v in os.environ.items() if k not in ("P12_OWN_PROGRAM", "P12_SHARED_PROGRAMS")} | {"P12_TESTING": "1"}
    for env, want in [({}, "False False"), ({"P12_SHARED_PROGRAMS": "1"}, "False False"), ({"P12_OWN_PROGRAM": "1"}, "True False"),
                      ({"P12_OWN_PROGRAM": "1", "P12_SHARED_PROGRAMS": "1"}, "True True")]:
        out = subprocess.run([sys.executable, "-c", "from config import settings as s; print(s.P12_OWN_PROGRAM, s.P12_SHARED_PROGRAMS)"],
                             check=True, text=True, capture_output=True, env=clean | env, cwd=root)
        assert out.stdout.strip() == want
    example = (root / "deploy" / "project12.env.example").read_text()
    assert "\nP12_OWN_PROGRAM=0\n" in example and "\nP12_SHARED_PROGRAMS=0\n" in example


@pytest.mark.django_db
def test_privacy_page_is_no_draft_claims_no_review_and_covers_own_programs_once_on(settings):
    settings.P12_OWN_PROGRAM = False
    html = Client().get(reverse("privacy")).content.decode()
    assert not [t for t in ("private testing", "Draft", "reviewed", "Optional own program") if t in html]
    assert "whether your plan has a gentle start" in html
    settings.P12_OWN_PROGRAM = True
    assert "Optional own program" in Client().get(reverse("privacy")).content.decode()


@pytest.mark.django_db
def test_coach_cross_promotion_on_official_free_site_only(settings, catalog):
    settings.ALLOWED_HOSTS = ["p12.fit", "testserver"]
    html = Client(HTTP_HOST="p12.fit").get(reverse("home")).content.decode()
    assert html.count('href="https://coaches.p12.fit/"') == 3
    assert 'id="for-coaches"' in html and "For Coaches" in html
    assert 'href="https://coaches.p12.fit/"' in Client(HTTP_HOST="p12.fit").get(reverse("program")).content.decode()
    assert "coaches.p12.fit" not in Client().get(reverse("home")).content.decode()
