"""Integrated acceptance of the optional features (#27, parent #25): each alone and all together, at the member's local time, private,
reversible, and never touching a workout. Each feature's own rules are tested in its own file. Synthetic data only."""
import datetime as dt
import json
import logging
import re
from unittest import mock

import pytest
from django.apps import apps
from django.core import mail
from django.core.management import call_command
from django.urls import URLPattern, get_resolver, reverse
from django.utils import timezone

from accounts.models import User
from coach import context
from conftest import make_user
from tests.test_photos import connect, google, sent  # noqa: F401 (google is a fixture)
from training.exchange import EXPORT_CODES, build_export
from training.models import ScheduledSession
from wellness import services
from wellness.models import DayEntry, ModuleSetting
from wellness.modules import CODES, DAY_CODES

pytestmark = pytest.mark.django_db
DAY = dt.timedelta(days=1)
HOMES = {"nutrition": "nutrition:week", "supplements": "supplements:home", "measurements": "measurements:home", "photos": "photos:journal",
         "strength": "settings_full_body"}
SECRET = "Synthetic-secret"
PUBLIC = {"app/data/schema/", "app/data/optional/schema/"}  # the import formats, with made-up examples
USES = {"nutrition": "Lentil soup", "supplements": "Sample D", "measurements": "Measure waist", "photos": "Photo check-in"}


@pytest.fixture(autouse=True)
def full_body(settings):
    settings.P12_FULL_BODY = True


def use(client, user, today, google):  # noqa: F811
    """One day of everything, entered through the same forms a member uses."""
    def post(url, data, *args):
        r = client.post(reverse(url, args=args), data)
        assert r.status_code == 302, (url, r.status_code, r.content.decode()[:3000])
    for module, title in USES.items():
        DayEntry.objects.create(user=user, module=module, title=title, note=SECRET, date=today, time=dt.time(8))
    front = DayEntry.objects.get(module="photos")
    connect(user, google)
    assert client.post(reverse("photos:add", args=[front.pk]), sent("Front", google.put("x.jpg", b"synthetic"))).status_code == 200
    for e in DayEntry.objects.exclude(module="photos"):
        post("wellness:record", {"status": "done"}, e.pk)


def workouts(user):
    """Everything about the plan and what was logged, to compare before and after."""
    out = {}
    for model in apps.get_app_config("training").get_models():
        names = {f.name for f in model._meta.fields}
        if "user" in names:
            out[model.__name__] = list(model.objects.filter(user=user).order_by("pk").values())
    return out


def pages(client, today):
    names = ["today", "plan", "progress", "history", "profile", "settings_reminders", "data:home"]
    return {n: re.sub(r'csrfmiddlewaretoken" value="[^"]+', "", client.get(reverse(n)).content.decode()) for n in names}


def test_off_for_new_and_existing_members_and_off_again_is_the_original_app(planned_user, client_for, google):  # noqa: F811
    c, today = client_for(planned_user), planned_user.profile.today()
    assert not ModuleSetting.objects.exists()
    first, plan = pages(c, today), workouts(planned_user)
    services.set_enabled(planned_user, CODES)
    use(c, planned_user, today, google)
    assert pages(c, today) != first
    services.set_enabled(planned_user, [])
    assert pages(c, today)["today"] == first["today"] and pages(c, today)["plan"] == first["plan"]
    after = workouts(planned_user)
    for name in ("ScheduledSession", "PlanVersion"):
        assert after[name] == plan[name], name
    assert DayEntry.objects.filter(status="done").count() == 4  # hidden, not lost


@pytest.mark.parametrize("on", [[c] for c in CODES] + [CODES], ids=[*CODES, "all"])
def test_each_feature_alone_and_all_together(planned_user, client_for, on):
    c, today = client_for(planned_user), planned_user.profile.today()
    for module, title in USES.items():
        DayEntry.objects.create(user=planned_user, module=module, title=title, date=today)
    before = workouts(planned_user)
    services.set_enabled(planned_user, on)
    for code, name in HOMES.items():
        assert (c.get(reverse(name)).status_code == 200) == (code in on), name
    for name in ("today", "plan", "progress", "profile", "settings_reminders", "data:home", "ai:consent"):
        assert c.get(reverse(name)).status_code in (200, 404)  # 404: AI is off on this server
    text = c.get(reverse("today")).content.decode()
    assert [t for m, t in USES.items() if t in text] == [t for m, t in USES.items() if m in on]
    assert workouts(planned_user) == before


def _paths(patterns, prefix=""):
    for p in patterns:
        route = prefix + str(p.pattern)
        if isinstance(p, URLPattern):
            yield route, p
        else:
            yield from _paths(p.url_patterns, route)


def test_no_private_address_answers_without_signing_in(client):
    """Every address under /app/, also ones added later."""
    fill = {"int": "1", "uuid": "7b0c8c0e-0000-4000-8000-000000000001", "slug": "x", "str": "x", "path": "x"}
    seen = 0
    for route, _p in _paths(get_resolver().url_patterns):
        if not route.startswith("app/") or route in PUBLIC:
            continue
        path = "/" + re.sub(r"<(?:(\w+):)?\w+>", lambda m: fill[m.group(1) or "str"], route)
        for r in (client.get(path), client.post(path)):
            assert r.status_code in (302, 401, 403, 404, 405) and (r.status_code != 302 or "/app/" not in r["Location"].split("?")[0]), path
        seen += 1
    assert seen > 80


@pytest.mark.parametrize("zone, now, local", [
    ("Pacific/Kiritimati", dt.datetime(2027, 1, 4, 10, 30, tzinfo=dt.UTC), dt.date(2027, 1, 5)),   # already tomorrow
    ("America/Los_Angeles", dt.datetime(2027, 1, 5, 7, 30, tzinfo=dt.UTC), dt.date(2027, 1, 4)),   # still yesterday
    ("America/New_York", dt.datetime(2027, 3, 14, 6, 30, tzinfo=dt.UTC), dt.date(2027, 3, 14)),    # the 23-hour day
    ("Europe/Kyiv", dt.datetime(2027, 10, 30, 22, 30, tzinfo=dt.UTC), dt.date(2027, 10, 31)),      # the 25-hour day
])
def test_every_feature_uses_the_members_own_day(catalog, client_for, google, zone, now, local):  # noqa: F811
    from training import planner
    u = make_user(timezone=zone, onboarded_at=now)
    with mock.patch("django.utils.timezone.now", return_value=now):
        planner.start_plan(u, u.profile.today())
        services.set_enabled(u, CODES)
        assert u.profile.today() == local
        c = client_for(u)
        use(c, u, local, google)
        assert set(DayEntry.objects.values_list("date", "status")) == {(local, "done")}
        text = c.get(reverse("today")).content.decode()
        assert all(t in text for t in USES.values())
        assert c.get(reverse("wellness:day", args=[local.isoformat()])).status_code == 200


def test_another_member_changes_nothing_and_private_words_reach_no_log_mail_or_ai(planned_user, client_for, caplog, google):  # noqa: F811
    c, today = client_for(planned_user), planned_user.profile.today()
    services.set_enabled(planned_user, CODES)
    other = make_user("b@example.com", onboarded_at=timezone.now())
    services.set_enabled(other, CODES)
    with caplog.at_level(logging.DEBUG):
        use(c, planned_user, today, google)
        stranger = client_for(other)
        for e in DayEntry.objects.all():
            assert stranger.get(reverse("wellness:edit", args=[e.pk])).status_code == 404
            assert stranger.post(reverse("wellness:record", args=[e.pk]), {"status": "undo"}).status_code == 404
            assert stranger.post(reverse("wellness:delete", args=[e.pk])).status_code == 404
        services.set_reminders(planned_user, DAY_CODES)
        DayEntry.objects.create(user=planned_user, module="nutrition", title=SECRET, date=today)
        noon = dt.datetime.combine(today, dt.time(12), tzinfo=planned_user.profile.tz)
        with mock.patch("django.utils.timezone.now", return_value=noon):
            call_command("send_reminders")
    assert DayEntry.objects.filter(status="done").count() == 4
    names = [*google.photos, *google.live, google.address]
    ours = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith(("project12", "django.request")))
    sent = "\n".join(m.subject + m.body + str(m.alternatives) for m in mail.outbox)
    assert mail.outbox and not any(w in ours + sent for w in [SECRET, *USES.values(), *names])
    assert SECRET not in json.dumps(context.build(planned_user, include_notes=True, include_health=True)[0])  # shared nothing yet
    assert SECRET not in json.dumps(build_export(planned_user, set()), default=str)  # and the export without extras


def test_private_pages_are_never_cached(planned_user, client_for):
    services.set_enabled(planned_user, CODES)
    c = client_for(planned_user)
    for name in ["today", "plan", "progress", "data:home", *HOMES.values()]:
        assert "no-store" in c.get(reverse(name))["Cache-Control"], name


def test_export_covers_every_feature_and_deleting_the_account_leaves_no_row(planned_user, client_for, google, django_capture_on_commit_callbacks):  # noqa: F811
    c, today = client_for(planned_user), planned_user.profile.today()
    services.set_enabled(planned_user, CODES)
    use(c, planned_user, today, google)
    data = json.dumps(build_export(planned_user, set(EXPORT_CODES)), default=str)
    assert all(t in data for t in USES.values())
    with django_capture_on_commit_callbacks(execute=True):
        c.post(reverse("delete_account"), {"password": "a-long-test-password", "confirm": "DELETE"})
    assert not User.objects.filter(pk=planned_user.pk).exists()
    left = {}
    for model in apps.get_models():
        for f in model._meta.fields:
            if f.remote_field and f.remote_field.model is User and model.objects.filter(**{f.name: planned_user.pk}).exists():
                left[model.__name__] = f.name
    assert not left and not DayEntry.objects.exists() and not ScheduledSession.objects.exists()
    assert not google.live and all(f["trashed"] for f in google.folders.values())
