"""Public launch readiness (issue #7): which pages are public, search metadata, opt-in analytics, robots/sitemap,
and the contact form.

Analytics rules, enforced here rather than by tag configuration:
- off unless the server sets an ID (P12_GTM_ID, or P12_GA4_ID when no container is used: one loader, never both);
- loaded only on the anonymous public pages listed in PUBLIC_PAGES, never for a signed-in person, and never on
  sign-in, sign-up, account, app, health, data, API, admin or contact pages;
- loaded only after the visitor opts in (first-party cookie, revocable); refusing changes nothing else;
- the page location sent is origin + path, no query string; no form, account, training or health data is sent.
"""
import re

from django import forms
from django.conf import settings
from django.core.mail import EmailMessage
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST

from core.ratelimit import client_ip, rate_limited

CONSENT_COOKIE = "p12_analytics"
CONSENT_MAX_AGE = 180 * 24 * 3600
GTM_RE = re.compile(r"^GTM-[A-Z0-9]{4,12}$")
GA4_RE = re.compile(r"^G-[A-Z0-9]{4,15}$")

# url name -> meta description. These pages are indexable, carry a canonical URL and Open Graph tags, and are the only
# pages analytics may ever load on (after consent). Everything else is noindex.
PUBLIC_PAGES = {
    "home": "A free fitness and wellness app for adults 45 and over. Start with a gradual pull-up program, then add meals, "
            "supplements and health tracking if you want them.",
    "program": "How the Project12 program works: two or three short strength days a week, gentle mobility, and progress "
               "only after sessions feel comfortable. No streaks, no punishment for missed days.",
    "exercises": "The Project12 exercise library: rows, pull-ups, push-ups, legs, core and mobility, each with steps, cues, "
                 "common mistakes and when to stop.",
    "exercise": None,  # built from the exercise's own summary
    "equipment": "What you need for Project12: a sturdy low bar or rings to start, a pull-up bar later, and how to "
                 "check that a set-up is safe before you use it.",
    "privacy": "What Project12 stores, what it never collects, and how to export or delete your data.",
    "safety": "When to stop, when to see a professional, and how Project12 pauses your plan after pain or illness.",
    "contact": "Contact Project12 with feedback, a technical problem or a sponsorship or partnership inquiry.",
}
# Social card titles. A view may override og_title / meta_description in its own context (the exercise page does).
OG_TITLES = {"home": "Project12 · From zero to twelve", "program": "The Project12 program",
             "exercises": "Exercise library · Project12", "equipment": "Equipment · Project12",
             "privacy": "Privacy · Project12", "safety": "Safety · Project12", "contact": "Contact · Project12"}
# What the home page says about itself while members can bring their own program (P12_OWN_PROGRAM).
HOME_WITH_OWN_PROGRAM = {
    "og_title": "Project12 · My goal. Your program.",
    "og_image_alt": "Project12: My goal. Your program. Follow the zero-to-twelve pull-up program, or bring your own.",
    "meta_description": "Follow the free zero-to-twelve pull-up program, or have your own AI write a year of training around your goal and "
                        "follow it here. Meals, supplements and health tracking if you want them.",
}
NO_ANALYTICS = {"contact"}  # public but holds a form: never loads a tag


def analytics_loader():
    """("gtm", id) or ("ga4", id) or None. A malformed ID counts as not configured."""
    gtm, ga4 = settings.P12_GTM_ID, settings.P12_GA4_ID
    if gtm and GTM_RE.match(gtm):
        return ("gtm", gtm)
    if ga4 and GA4_RE.match(ga4):
        return ("ga4", ga4)
    return None


def og_image(name):
    return f"{settings.PUBLIC_BASE_URL}/static/project12/img/{name}"


def _url_name(request):
    match = getattr(request, "resolver_match", None)
    return match.url_name if match and not match.namespace else None


def is_public_page(request):
    return _url_name(request) in PUBLIC_PAGES


def analytics_eligible(request):
    """A tag may be offered on this response (the consent banner) — not yet that it loads."""
    user = getattr(request, "user", None)
    return (analytics_loader() is not None and is_public_page(request) and _url_name(request) not in NO_ANALYTICS
            and not (user is not None and user.is_authenticated))


def analytics_consent(request):
    return request.COOKIES.get(CONSENT_COOKIE)  # "granted", "denied" or None


def analytics_active(request):
    return analytics_eligible(request) and analytics_consent(request) == "granted"


def context(request):
    """Template context for search metadata and analytics. Marks the request so the CSP can allow the tag's origins."""
    public = is_public_page(request)
    out = {"is_public_page": public, "analytics_configured": analytics_loader() is not None}
    if public:
        name = _url_name(request)
        out["canonical_url"] = settings.PUBLIC_BASE_URL + request.path
        out["meta_description"] = PUBLIC_PAGES.get(name) or ""
        out["og_title"] = OG_TITLES.get(name, "Project12")
        out["og_image"] = og_image("og-card.png")
        out["og_image_alt"] = "Project12: From zero to twelve. A free fitness and wellness app for adults 45 and over."
    if analytics_eligible(request):
        consent = analytics_consent(request)
        out["analytics_ask"] = consent is None
        if consent == "granted":
            out["analytics"] = dict(zip(("kind", "id"), analytics_loader(), strict=True))
            request.p12_analytics = True
    return out


# ---- consent ---------------------------------------------------------------------------------------------------------

@require_POST
def analytics_choice(request):
    choice = request.POST.get("choice")
    if choice not in ("granted", "denied"):
        return HttpResponseBadRequest("Unknown choice.")
    nxt = request.POST.get("next") or reverse("analytics_preferences")
    if not url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        nxt = reverse("home")
    resp = redirect(nxt)
    resp.set_cookie(CONSENT_COOKIE, choice, max_age=CONSENT_MAX_AGE, samesite="Lax", secure=request.is_secure(),
                    httponly=True)
    if choice == "denied":  # drop the cookies Google Analytics sets on this site's domain
        for name in request.COOKIES:
            if name == "_ga" or name.startswith("_ga_") or name in ("_gid", "_gat"):
                resp.delete_cookie(name)
    return resp


def analytics_preferences(request):
    return render(request, "project12/public/analytics.html", {
        "configured": analytics_loader() is not None, "consent": analytics_consent(request)})


# ---- robots and sitemap ----------------------------------------------------------------------------------------------

PRIVATE_PREFIXES = ["/app/", "/account/", "/api/", "/admin/", "/stripe/", "/analytics/"]


@require_GET
def robots(request):
    lines = ["User-agent: *", *[f"Disallow: {p}" for p in PRIVATE_PREFIXES], "",
             f"Sitemap: {settings.PUBLIC_BASE_URL}{reverse('sitemap')}", ""]
    return HttpResponse("\n".join(lines), content_type="text/plain")


@require_GET
def sitemap(request):
    from training import catalog
    from training.models import Exercise
    paths = [reverse(n) for n in PUBLIC_PAGES if n != "exercise"]
    paths += [reverse("exercise", args=[slug]) for slug in
              catalog.public(Exercise.objects).order_by("slug").values_list("slug", flat=True)]
    base = settings.PUBLIC_BASE_URL
    body = "".join(f"<url><loc>{base}{p}</loc></url>" for p in paths)
    xml = f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{body}</urlset>'
    return HttpResponse(xml, content_type="application/xml")


# ---- contact ---------------------------------------------------------------------------------------------------------

TOPICS = [("general", "General question"), ("feedback", "Feedback"), ("sponsorship", "Sponsorship or partnership"),
          ("technical", "Technical problem")]


class ContactForm(forms.Form):
    name = forms.CharField(max_length=80)
    email = forms.EmailField(max_length=200)
    topic = forms.ChoiceField(choices=TOPICS)
    message = forms.CharField(max_length=4000, min_length=10, widget=forms.Textarea)
    organization = forms.CharField(max_length=120, required=False)
    website = forms.URLField(max_length=200, required=False, assume_scheme="https")
    # honeypot: hidden from people, filled by naive bots
    nickname = forms.CharField(required=False, max_length=200)

    def clean_name(self):
        v = self.cleaned_data["name"]
        if any(c in v for c in "\r\n"):
            raise forms.ValidationError("Please use one line.")
        return v.strip()


def contact(request):
    to = settings.P12_CONTACT_TO
    if not to:
        return render(request, "project12/public/contact.html", {"closed": True})
    form = ContactForm(request.POST or None)
    state = None
    if request.method == "POST":
        if rate_limited("contact-ip", client_ip(request), 5, 3600):
            return HttpResponse("Too many messages. Please try again later.", status=429, content_type="text/plain")
        if form.is_valid():
            d = form.cleaned_data
            if d["nickname"]:  # a bot: answer as if sent, send nothing
                return redirect(reverse("contact") + "?sent=1")
            if rate_limited("contact-email", d["email"].lower(), 3, 3600):
                return HttpResponse("Too many messages. Please try again later.", status=429, content_type="text/plain")
            topic = dict(TOPICS)[d["topic"]]
            lines = [f"Topic: {topic}", f"From: {d['name']} <{d['email']}>"]
            if d["organization"]:
                lines.append(f"Organization: {d['organization']}")
            if d["website"]:
                lines.append(f"Website: {d['website']}")
            lines += ["", d["message"]]
            msg = EmailMessage(subject=f"Project12 contact: {topic}", body="\n".join(lines),
                               from_email=settings.DEFAULT_FROM_EMAIL, to=[to], reply_to=[d["email"]])
            try:
                msg.send()
            except Exception:  # noqa: BLE001 - provider failure: keep what they typed, say so plainly
                state = "failed"
            else:
                return redirect(reverse("contact") + "?sent=1")
    return render(request, "project12/public/contact.html", {
        "form": form, "state": state or ("sent" if request.GET.get("sent") == "1" else None)})
