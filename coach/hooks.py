"""Optional AI entry points for existing pages (Today, Progress, Plan, Profile, Recovery). Each returns nothing when the
feature flag is off or the member hasn't set the coach up, so those pages stay exactly as they were."""
from django.conf import settings
from django.urls import reverse

NOTICE_VERSION = "1"  # bump when the consent page's wording or scope changes: members are asked again


def flag():
    return bool(settings.PROJECT12_COACH_ENABLED)


def _settings(user):
    from .models import CoachSettings
    return CoachSettings.objects.filter(user=user).first()


def consent_current(cs):
    return bool(cs and cs.consent_training_at and cs.consent_provider == cs.provider
                and cs.consent_version == NOTICE_VERSION)


def coach_ready(user):
    cs = _settings(user)
    return flag() and bool(cs and cs.has_key) and consent_current(cs)


def phone_connected(user):
    return user.devices.filter(revoked_at__isnull=True).exists() if hasattr(user, "devices") else False


def coach_url_with_question(user, question):
    return reverse("coach:home") if coach_ready(user) else None


def today_links(user):
    return [{"label": "Ask the coach about this week", "url": reverse("coach:home")}] if coach_ready(user) else []


def progress_links(user):
    links = []
    if phone_connected(user):
        links.append({"label": "Recovery", "note": "Sleep, resting heart rate and training, 14 days",
                      "url": reverse("health:insights")})
    if coach_ready(user):
        links.append({"label": "Coach", "note": "Weekly review or one question", "url": reverse("coach:home")})
    return links


def plan_proposals(user):
    if not flag():
        return []
    from .presenters import open_proposals
    return open_proposals(user)


def profile_group(user):
    """The "AI and health data (optional)" group; shown even when everything is off so it can be found."""
    rows = []
    if flag():
        cs = _settings(user)
        on = bool(cs and cs.has_key)
        rows.append({"label": "AI connections", "value": "Coach on" if on else "Off", "url": reverse("ai:home")})
    n = user.devices.filter(revoked_at__isnull=True).count() if hasattr(user, "devices") else 0
    rows.append({"label": "Sleep and heart rate", "value": f"{n} phone{'s' if n != 1 else ''}" if n else "No phone connected",
                 "url": reverse("health:overview")})
    return {"title": "AI and health data (optional)", "rows": rows}
