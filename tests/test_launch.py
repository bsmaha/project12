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
