"""Terms of Use acceptance (issue #15): required at signup, recorded with its version, asked again on a new version,
and required of existing accounts before any use of the app, the API or a connected AI app."""
import pytest
from django.test import Client
from django.urls import reverse

from accounts import terms
from accounts.models import TermsAcceptance, User
from conftest import make_user

SIGNUP = {"display_name": "Sam", "email": "sam@example.com", "password1": "correct horse battery"}


@pytest.mark.django_db
def test_signup_without_accepting_creates_nothing(settings):
    settings.PROJECT12_SIGNUP_OPEN = True
    r = Client().post(reverse("signup"), SIGNUP)
    assert r.status_code == 200 and "accept the Terms of Use" in r.content.decode()
    assert not User.objects.exists()


@pytest.mark.django_db
def test_signup_records_the_accepted_version(settings):
    settings.PROJECT12_SIGNUP_OPEN = True
    r = Client().post(reverse("signup"), {**SIGNUP, "accept_terms": "on"})
    assert r.status_code == 302
    row = TermsAcceptance.objects.get(user__email="sam@example.com")
    assert row.version == terms.current() and row.accepted_at is not None
    assert {f.name for f in TermsAcceptance._meta.fields} == {"id", "user", "version", "accepted_at"}  # nothing more


@pytest.mark.django_db
def test_existing_account_accepts_before_using_the_app(catalog):
    u = make_user("old@example.com", accept_terms=False)
    c = Client()
    c.force_login(u)
    r = c.get(reverse("today"))
    assert r.status_code == 302 and r["Location"].startswith(reverse("accept_terms"))
    assert c.get(reverse("api:me")).json()["error"]["code"] == "terms_not_accepted"
    page = c.get(r["Location"]).content.decode()
    assert 'name="accept_terms"' in page and reverse("terms") in page and reverse("safety") in page
    assert c.post(reverse("accept_terms"), {"next": reverse("today")}).status_code == 200  # unticked: refused
    assert not terms.accepted(u)
    r = c.post(reverse("accept_terms"), {"accept_terms": "on", "next": reverse("today")})
    assert r.status_code == 302 and r["Location"] == reverse("today")
    assert terms.accepted(u)


@pytest.mark.django_db
def test_a_new_version_is_asked_again_and_history_is_kept(catalog, monkeypatch):
    u = make_user("v@example.com")
    before = terms.current()
    c = Client()
    c.force_login(u)
    monkeypatch.setattr(terms, "VERSION", "2099-01-01")
    r = c.get(reverse("today"))
    assert r["Location"].startswith(reverse("accept_terms"))
    assert "The terms have changed" in c.get(r["Location"]).content.decode()
    c.post(reverse("accept_terms"), {"accept_terms": "on"})
    assert list(TermsAcceptance.objects.filter(user=u).values_list("version", flat=True).order_by("accepted_at")) == [
        before, "2099-01-01"]


@pytest.mark.django_db
def test_accept_page_never_redirects_off_site(catalog):
    u = make_user("n@example.com", accept_terms=False)
    c = Client()
    c.force_login(u)
    r = c.post(reverse("accept_terms"), {"accept_terms": "on", "next": "https://evil.example/"})
    assert r["Location"] == reverse("today")


@pytest.mark.django_db
def test_connected_ai_apps_need_accepted_terms(catalog, settings):
    from connector import tools
    settings.PROJECT12_COACH_ENABLED = settings.P12_MCP_ENABLED = True
    from django.utils import timezone
    u = make_user("ai@example.com", accept_terms=False, onboarded_at=timezone.now())
    assert tools._profile(u) is None  # account_not_ready for every tool
    terms.record(u)
    assert tools._profile(u) is not None


@pytest.mark.django_db
def test_terms_page_is_public_and_linked(client):
    page = client.get(reverse("terms")).content.decode()
    assert "Assumption of risk" in page or "assumption of risk" in page
    assert terms.current() in page
    for name in ("home", "safety", "signup"):
        assert reverse("terms") in client.get(reverse(name)).content.decode(), name


@pytest.mark.django_db
def test_opening_the_community_asks_everybody_once_and_closing_it_asks_nobody(catalog, settings):
    settings.P12_COMMUNITY = False
    u = make_user("c@example.com")
    c = Client()
    c.force_login(u)
    asked = lambda: not terms.accepted(u)  # noqa: E731
    assert not asked() and 'id="community"' not in c.get(reverse("terms")).content.decode()
    settings.P12_COMMUNITY = True
    assert asked() and c.get(reverse("today"))["Location"].startswith(reverse("accept_terms"))
    assert 'id="community"' in c.get(reverse("terms")).content.decode()
    c.post(reverse("accept_terms"), {"accept_terms": "on"})
    assert not asked()
    settings.P12_COMMUNITY = False
    assert not asked()
    settings.P12_COMMUNITY = True
    assert not asked()
