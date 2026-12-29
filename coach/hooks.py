"""Optional AI entry points for existing pages (Today, Progress, Plan, Profile, Recovery). Each returns nothing when the
feature flag is off or the member hasn't set the coach up, so those pages stay exactly as they were."""
from contextlib import contextmanager

from django.conf import settings
from django.db import transaction
from django.urls import reverse

NOTICE_VERSION = "5"  # bump when the consent page's wording or scope changes: members are asked again
# Version 5 only added the two alcohol switches. Whoever agreed to 4 keeps what they chose there, and shares nothing about alcohol until
# they save the page as it is now (`since` in wellness.ai.SCOPES). Start again from one entry when what is already shared changes.
VALID_VERSIONS = ("4", NOTICE_VERSION)


def flag():
    return bool(settings.PROJECT12_COACH_ENABLED)


def _settings(user):
    from .models import CoachSettings
    return CoachSettings.objects.filter(user=user).first()


def consent_current(cs):
    return bool(cs and cs.consent_training_at and cs.consent_provider == cs.provider
                and cs.consent_version in VALID_VERSIONS)


def feature_scopes(user, cs=None):
    """What the member shares of their optional features, now: agreed to under the current notice, and the feature is on."""
    from wellness import ai, services
    cs = cs or _settings(user)
    if not cs or not cs.features or not consent_current(cs):
        return []
    return ai.usable([c for c in cs.features if ai.BY_SCOPE[c].since <= int(cs.consent_version)], services.enabled(user))


def lock_settings(user):
    """The member's AI settings, locked until the transaction ends, so nothing can be taken back meanwhile. Every write takes
    locks in this order: a feature (wellness.services.require_on), these settings, then drafts and the training profile."""
    from .models import CoachSettings
    CoachSettings.objects.get_or_create(user=user)
    return CoachSettings.objects.select_for_update().get(user=user)


@contextmanager
def sharing(user):
    """Read what AI may see, or keep what it returned, while no switch can change. A change made before this is seen here;
    one made during it waits. Never call a provider inside."""
    from wellness import ai, services
    with transaction.atomic():
        services.lock_settings(user, {s.module for s in ai.SCOPES})
        yield lock_settings(user)


def still_shared(user, version):
    """Nothing was taken back since `version` was read."""
    from .models import CoachSettings
    return CoachSettings.objects.filter(user=user, sharing_version=version).exists()


def withdraw(cs):
    """The member took something back (`cs` is locked): answers they haven't saved go, and one on its way is not kept."""
    from .models import CoachAnswer
    cs.sharing_version += 1
    cs.save(update_fields=["sharing_version"])
    CoachAnswer.objects.filter(user_id=cs.user_id, saved_at__isnull=True).delete()


def health_narrowed(user):
    """AI may see fewer kinds of Health Connect data than before."""
    from .models import CoachSettings
    cs = CoachSettings.objects.select_for_update().filter(user=user, consent_health_at__isnull=False).first()
    if cs:
        withdraw(cs)


def feature_off(user, modules):
    """Optional features were turned off: AI loses their switches for good, so turning one on again shares nothing."""
    from wellness import ai
    from . import proposals
    from .models import CoachSettings
    cs = CoachSettings.objects.select_for_update().filter(user=user).first()
    for module in modules:
        proposals.expire_pending(user, module=module)
    left = [c for c in cs.features if ai.BY_SCOPE[c].module not in modules] if cs else []
    if cs and left != cs.features:
        cs.features = left
        cs.save(update_fields=["features"])
        record_consent(cs)
        withdraw(cs)


def feature_deleted(user, module):
    """The member deleted a feature's data: drafts about it go too, and so do unsaved answers that may quote it."""
    from wellness import ai
    from .models import CoachProposal, CoachSettings
    cs = CoachSettings.objects.select_for_update().filter(user=user).first()
    CoachProposal.objects.filter(user=user, module=module).delete()
    if cs and any(ai.BY_SCOPE[c].module == module for c in cs.features):
        withdraw(cs)


def record_consent(cs):
    from .models import ConsentRecord
    ConsentRecord.objects.create(user=cs.user, training=bool(cs.consent_training_at), notes=bool(cs.consent_notes_at),
                                 health=bool(cs.consent_health_at), features=cs.features, notice_version=cs.consent_version or NOTICE_VERSION, provider=cs.provider)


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
        links.append({"label": "Recovery", "note": "Health Connect data and training, 14 days",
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
    rows.append({"label": "Health Connect", "value": f"{n} phone{'s' if n != 1 else ''}" if n else "No phone connected",
                 "url": reverse("health:overview")})
    return {"title": "AI and health data (optional)", "rows": rows}
