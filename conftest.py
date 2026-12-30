import datetime as dt
import os

os.environ.setdefault("P12_TESTING", "1")

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def photos_offered(settings):
    """Progress photos are off on a real server (P12_PHOTOS); the switch itself is tested in test_photos.py."""
    settings.P12_PHOTOS = True


@pytest.fixture(autouse=True)
def alcohol_offered(settings):
    """Off on a real server (P12_ALCOHOL); the switch itself is tested in test_alcohol.py."""
    settings.P12_ALCOHOL = True


@pytest.fixture(autouse=True)
def community_open(settings):
    """Off on a real server (P12_COMMUNITY); the switch itself is tested in test_community.py."""
    settings.P12_COMMUNITY = True


@pytest.fixture
def catalog(db):
    from training import catalog as c
    from training.models import Exercise, ExerciseAlternative
    return c.load_catalog(Exercise, ExerciseAlternative)


def make_user(email="a@example.com", **profile):
    from accounts.models import Profile, User
    from django.utils import timezone
    u = User.objects.create_user(email, "a-long-test-password", display_name="Test", email_verified_at=timezone.now())
    accept = profile.pop("accept_terms", True)
    Profile.objects.create(user=u, **{"equipment": ["low_bar", "band", "high_bar"], **profile})
    if accept:
        from accounts import terms
        terms.record(u)
    return u


@pytest.fixture
def user(catalog):
    return make_user()


@pytest.fixture
def planned_user(user):
    """A user whose plan started last Monday, so today has a known slot."""
    from training import planner
    from django.utils import timezone
    today = timezone.now().date()
    p = user.profile
    p.strength_days = "mon,wed,fri"
    p.save()
    planner.start_plan(user, today - dt.timedelta(days=today.weekday()))
    return user


@pytest.fixture
def client_for():
    from django.test import Client

    def make(u):
        c = Client()
        c.force_login(u)
        return c
    return make


def due(session):
    """Make a session trainable today. Tests pick sessions by order, not date, and training is refused for
    future sessions and for unstarted ones more than two days old. Any session already on today moves far away."""
    from training.models import ScheduledSession
    today = session.user.profile.today()
    if session.date != today:
        ScheduledSession.objects.filter(user=session.user, date=today).exclude(pk=session.pk).update(
            date=dt.date(2099, 1, 1) + dt.timedelta(days=session.pk % 3000))
        session.date = today
        session.save(update_fields=["date"])
    return session
