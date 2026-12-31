"""Going to another day from Today, adding a meal with a photo, and the shortcut on a phone's home screen (#104). Synthetic data only."""
import datetime as dt
import json
import uuid

import pytest
from django.contrib.staticfiles import finders
from django.urls import reverse

from conftest import make_user
from measurements.models import Reading
from wellness import services
from wellness.models import DayEntry

pytestmark = pytest.mark.django_db


def url(day):
    return reverse("wellness:day", args=[day.isoformat()])


@pytest.fixture
def member(planned_user):
    services.set_enabled(planned_user, ["nutrition", "measurements", "meal_photos"])
    return planned_user


def test_today_leads_to_other_days_and_back(member, client_for):
    c, today = client_for(member), member.profile.today()
    yesterday = today - dt.timedelta(days=1)
    assert f'href="{url(yesterday)}"' in c.get(reverse("today")).content.decode()
    assert c.get(url(yesterday)).context["agenda"]["days"]["next"] == reverse("today")
    pick = reverse("wellness:day_pick")
    old = today - dt.timedelta(days=400)
    assert c.get(pick, {"date": old.isoformat()})["Location"] == url(old) and c.get(url(old)).status_code == 200
    assert c.get(pick, {"date": "nonsense"})["Location"] == c.get(pick)["Location"] == reverse("today")
    assert c.get(url(services.FIRST)).status_code == c.get(url(services.LAST)).status_code == 200  # the ends have no way further


def test_a_past_day_leads_to_that_days_own_pages(member, client_for):
    Reading.objects.create(user=member, metric="weight", value=80, unit="kg", date=member.profile.today() - dt.timedelta(days=3))
    Reading.objects.create(user=make_user("other@example.com"), metric="weight", value=70, unit="kg", date=member.profile.today() - dt.timedelta(days=3))
    c, day = client_for(member), member.profile.today() - dt.timedelta(days=3)
    page = c.get(url(day))
    links = {x["tile"]: x["url"] for x in page.context["agenda"]["links"]}
    assert links["Meals & recipes"] == reverse("nutrition:week_of", args=[day.isoformat()]) and "Photo of a meal" not in links
    r = Reading.objects.get(user=member)
    assert [x["pk"] for x in page.context["readings"]] == [r.pk]
    edit = reverse("measurements:edit", args=[r.pk]) + "?day"
    assert c.post(edit, {"weight": "81", "weight_unit": "kg", "date": day.isoformat()})["Location"] == url(day)
    services.set_enabled(member, ["nutrition"])
    assert c.get(url(day)).context["readings"] == []


@pytest.mark.parametrize("ago, happened, status", [(2, "1", "done"), (2, "", "planned"), (0, "1", "planned"), (-2, "1", "planned")])
def test_what_is_added_to_a_past_day_happened_then(member, client_for, ago, happened, status):
    day = member.profile.today() - dt.timedelta(days=ago)
    r = client_for(member).post(reverse("wellness:add"), {"module": "nutrition", "title": "Soup", "date": day.isoformat(), "time": "12:30", "happened": happened})
    e = DayEntry.objects.get()
    assert r["Location"] == services.day_url(member, day) and (e.date, e.status) == (day, status)
    if status == "done":
        at = e.done_at.astimezone(member.profile.tz)
        assert (at.date(), at.time()) == (day, dt.time(12, 30))


def test_a_meal_added_with_a_photo_goes_to_its_camera_page_once(member, client_for):
    c, day = client_for(member), member.profile.today() - dt.timedelta(days=1)
    data = {"module": "nutrition", "title": "", "date": day.isoformat(), "note": "At home", "photo": "1", "form_key": str(uuid.uuid4())}
    first, again = c.post(reverse("wellness:add"), data), c.post(reverse("wellness:add"), data)
    e = DayEntry.objects.get()
    assert first["Location"] == again["Location"] == reverse("nutrition:meal", args=[e.pk]) + "#p12-photos"
    assert (e.date, e.note, e.status) == (day, "At home", "planned")  # a photo is no record
    page = c.get(reverse("nutrition:meal", args=[e.pk]))
    assert page.context["photos_on"] and page.context["can_add_photo"] and page.context["day_url"] == url(day)
    later = {**data, "date": (day + dt.timedelta(days=3)).isoformat(), "form_key": str(uuid.uuid4())}
    assert c.post(reverse("wellness:add"), later).status_code == 200 and DayEntry.objects.count() == 1


def test_the_photo_is_only_for_meals_and_only_while_it_is_on(member, client_for):
    c, add = client_for(member), reverse("wellness:add")
    data = {"date": member.profile.today().isoformat(), "photo": "1", "title": "Something", "form_key": str(uuid.uuid4())}
    assert c.post(add, {**data, "module": "measurements"})["Location"] == reverse("today")
    services.set_enabled(member, ["nutrition"])
    assert 'name="photo"' not in c.get(add).content.decode()
    assert c.post(add, {**data, "module": "nutrition"})["Location"] == reverse("today")
    assert c.post(add, {**data, "module": "nutrition", "title": ""}).status_code == 200  # without a photo it needs a name


def test_the_shortcut_has_an_icon_and_opens_the_app(client):
    r = client.get(reverse("web_manifest"))
    data = json.loads(r.content)
    assert r["Content-Type"] == "application/manifest+json" and "Set-Cookie" not in r and data["start_url"] == reverse("today")
    from PIL import Image
    for icon in data["icons"]:
        with Image.open(finders.find(icon["src"].removeprefix("/static/"))) as im:
            assert im.format == "PNG" and f"{im.width}x{im.height}" == icon["sizes"]
    assert {i["sizes"] for i in data["icons"]} >= {"192x192", "512x512"}
    assert f'rel="manifest" href="{reverse("web_manifest")}"' in client.get(reverse("login")).content.decode()
