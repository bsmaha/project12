"""Programs members share publicly (#68, docs/OWN-PROGRAM.md). Synthetic data only."""
# ruff: noqa: F811 (pytest fixtures)
import io
import json

import pytest
from django.core.management import CommandError, call_command
from django.test import Client
from django.urls import reverse

from accounts.views import delete_user
from conftest import make_user
from training import engine, exchange, planner, programs, shared
from training import program_file as F
from training.models import Program, SharedProgram

from .test_own_exercises import own, with_own
from .test_own_program import ANSWERS, DAY, begin, clock, ex, file, member, on, stage, state  # noqa: F401 (fixtures)

VIDEO = "https://www.youtube.com/watch?v=abcdefghijk"


@pytest.fixture(autouse=True)
def sharing(settings, on):
    settings.P12_SHARED_PROGRAMS = True


def put(u, **kw):
    return shared.share(u, kw.get("alias", "Hill Walker"), kw.get("description", "For steady beginners."), shared.digest(programs.current(u)))


def other(clock, email="other@example.test", **kw):
    u = make_user(email=email, **{"equipment": ["band", "low_bar"], "session_minutes": 15, "strength_days": "tue,thu", **kw})
    planner.start_plan(u, clock.day)
    return u


def run(*args):
    out = io.StringIO()
    call_command("shared_programs", *args, stdout=out)
    return out.getvalue()


@pytest.mark.django_db
def test_private_until_shared_and_public_at_once(member, clock, client_for):
    begin(member, with_own(own(video=VIDEO)))
    page, c = reverse("program"), client_for(member)
    assert "Test Year" not in Client().get(page).content.decode() and "No shared programs yet" in Client().get(page).content.decode()
    assert "Shared programs:" in Client().get(reverse("privacy")).content.decode()
    form = c.get(reverse("share_program"))
    html = form.content.decode()
    assert "Reverse crunch" in html and VIDEO in html and "Curl your knees" in html and not SharedProgram.objects.exists()  # all of it is shown first
    body = {"alias": "Hill Walker", "description": "For steady beginners.", "seen": form.context["seen"]}
    assert c.post(reverse("share_program"), body).status_code == 400 and not SharedProgram.objects.exists()  # no tick, no sharing
    assert c.post(reverse("share_program"), {**body, "agree": "1", "seen": "old"}).status_code == 400 and not SharedProgram.objects.exists()
    assert c.post(reverse("share_program"), {**body, "agree": "1"}).status_code == 302
    c.post(reverse("share_program"), {**body, "agree": "1"})  # a second tap
    x = SharedProgram.objects.get()
    html = Client().get(page).content.decode()
    assert "Test Year" in html and "Hill Walker" in html and html.index("The original") < html.index("Test Year")
    detail = Client().get(reverse("shared_program", args=[x.key]))
    got = Client().get(reverse("shared_program_file", args=[x.key]))
    assert detail["X-Robots-Tag"] == got["X-Robots-Tag"] == "noindex" and "reviewed by nobody" in detail.content.decode()
    assert json.loads(got.content) == x.data == programs.current(member).data
    for text in (html, detail.content.decode(), got.content.decode()):
        assert member.email not in text and "Synthetic goal" not in text
    assert "Hill Walker" not in got.content.decode()


@pytest.mark.django_db
def test_someone_else_uses_it_with_their_own_settings(member, clock, client_for):
    begin(member)
    x = put(member)
    url = reverse("use_shared_program", args=[x.key])
    r = Client().get(url)
    assert r.status_code == 302 and "next=" in r.url
    u = other(clock)
    c, before = client_for(u), state(u)
    assert c.get(url).status_code == 200 and state(u) == before
    r = c.post(url)  # no dumbbells listed
    assert r.status_code == 400 and state(u) == before and "goblet-squat" in r.content.decode() and "Settings" in r.content.decode()
    u.profile.strength_gear = {"unit": "kg", "pairs": [5], "singles": [], "kettlebells": [], "bench": False}
    u.profile.save()
    assert c.post(url).url == reverse("own_program_preview")
    seen = c.get(reverse("own_program_preview")).context["seen"]
    assert programs.current(u) is None
    c.post(reverse("own_program_start"), {"seen": seen, "start_date": clock.day.isoformat()})
    mine = programs.current(u)
    assert mine.data == x.data and engine.own_program(planner.latest_version(u).template)["name"] == "Test Year"
    assert Program.objects.get(user=u).answers in ({}, None) and "Synthetic goal" not in json.dumps(mine.data)
    held = state(u)
    shared.withdraw(member, x.key)
    delete_user(member)
    assert state(u) == held and planner.latest_version(u)


@pytest.mark.django_db
def test_the_recipients_safety_answers_hold(member, clock, client_for):
    data = file(stages=[stage("One", ("mon", ex("pull-up", 2, 3, up_to=5)), weeks=40, done=None)])
    begin(member, data, answers={**ANSWERS, "equipment": ["high_bar"]})
    x = put(member)
    u = other(clock, equipment=["high_bar"], gentle_start=True)
    r = client_for(u).post(reverse("use_shared_program", args=[x.key]))
    assert r.status_code == 400 and "safety answers" in r.content.decode() and programs.draft(u) is None


@pytest.mark.django_db
def test_the_command_hides_one_and_it_stays_hidden(member, clock, client_for):
    begin(member)
    x = put(member)
    assert f"{x.pk}  public" in run() and "Hill Walker" in run()
    urls = [reverse("shared_program", args=[x.key]), reverse("shared_program_file", args=[x.key])]
    assert "is hidden" in run("hide", str(x.pk)) and "hidden" in run()
    assert [Client().get(u).status_code for u in urls] == [404, 404] and "Hill Walker" not in Client().get(reverse("program")).content.decode()
    assert client_for(other(clock)).post(reverse("use_shared_program", args=[x.key])).status_code == 404
    shared.withdraw(member, x.key)
    with pytest.raises(shared.Refused, match="hidden"):
        put(member, alias="New name", description="New words")
    begin(member, file(name="Renamed Year"))  # the same stages under another name
    with pytest.raises(shared.Refused, match="hidden"):
        put(member)
    assert "Hidden by Project12" in client_for(member).get(reverse("share_program")).content.decode()
    assert "is public" in run("show", str(x.pk)) and Client().get(urls[0]).status_code == 200
    for bad in (["hide"], ["hide", "999"]):
        with pytest.raises(CommandError):
            run(*bad)


@pytest.mark.django_db
def test_sharing_again_replaces_it_and_taking_down_or_closing_the_account_ends_it(member, clock, client_for):
    begin(member)
    x = put(member)
    assert put(member, description="Better words").pk == x.pk and SharedProgram.objects.get().description == "Better words"
    stranger = client_for(other(clock))
    stranger.post(reverse("withdraw_program", args=[x.key]))
    assert SharedProgram.objects.filter(pk=x.pk).exists()  # only its owner can
    assert exchange_has(member) and not exchange_has(make_user(email="third@example.test"))
    client_for(member).post(reverse("withdraw_program", args=[x.key]))
    assert Client().get(reverse("shared_program", args=[x.key])).status_code == 404
    y = put(member)
    member.is_active = False
    member.save()
    assert Client().get(reverse("shared_program", args=[y.key])).status_code == 404
    delete_user(member)
    assert not SharedProgram.objects.exists()


def exchange_has(u):
    return "Hill Walker" in json.dumps(exchange.build_export(u, {"plan"}), default=str)


@pytest.mark.django_db
@pytest.mark.parametrize("kw", [
    {"alias": ""}, {"alias": "x" * 41}, {"description": ""}, {"description": "Write to me: a.b@example.com"}, {"description": "See https://example.com"},
    {"description": "Call +1 (555) 010-0199"}, {"description": "Call 01 23 45 67 89"},
    {"description": "More at example.com"}, {"description": "Find me: t.me/someone"}, {"description": "Ask @hillwalker"}, {"description": "Written by casey"}, {"alias": "<script>x</script>"}, {"alias": "A\x00B"}, {"alias": "A\u202eB"}])
def test_contact_details_and_odd_text_are_refused(member, clock, kw):
    begin(member)
    member.display_name = "Casey"
    with pytest.raises(shared.Refused):
        put(member, **kw)
    assert not SharedProgram.objects.exists()


@pytest.mark.django_db
def test_text_in_the_program_itself_is_checked_and_shown_as_text(member, clock):
    begin(member, file(summary="Mail me@example.com"))
    with pytest.raises(shared.Refused, match="contact details"):
        put(member)
    begin(member, file(name="A & B \"Year\"", summary="{{ x }} javascript:alert(1)"))
    x = put(member, alias="Tom & \"T\"", description="1 < 2")
    html = Client().get(reverse("shared_program", args=[x.key])).content.decode()
    assert "Tom &amp; &quot;T&quot;" in html and "1 &lt; 2" in html
    assert Client().get(reverse("shared_program_file", args=[x.key]))["Content-Disposition"] == 'attachment; filename="a-b-year.json"'


@pytest.mark.django_db
def test_switched_off_nothing_is_public_but_taking_down_still_works(member, clock, client_for, settings):
    begin(member)
    x, c = put(member), client_for(member)
    settings.P12_SHARED_PROGRAMS = False
    for name, args in (("shared_program", [x.key]), ("shared_program_file", [x.key]), ("use_shared_program", [x.key]), ("share_program", [])):
        assert c.get(reverse(name, args=args)).status_code == 404
    assert "Shared programs:" not in Client().get(reverse("privacy")).content.decode()
    assert "Pick a program" not in Client().get(reverse("program")).content.decode() and "Share it" not in c.get(reverse("own_program")).content.decode()
    assert c.post(reverse("withdraw_program", args=[x.key])).status_code == 302 and not SharedProgram.objects.exists()


@pytest.mark.django_db
def test_five_at_most(member, clock):
    begin(member)
    for n in range(shared.MAX_OPEN):
        SharedProgram.objects.create(owner=member, key=f"k{n}", alias="A", description="B", data={"name": f"P{n}", "stages": [n]})
    with pytest.raises(shared.Refused, match="at a time"):
        put(member)


@pytest.mark.django_db
def test_personal_details_the_ai_wrote_are_pointed_out_first(member, clock, client_for):
    member.display_name = "Casey"
    member.save()
    begin(member, file(summary="For Casey, a 46 year old with two rotator cuff injuries."))
    r = client_for(member).get(reverse("share_program"))
    html = r.content.decode()
    assert r.context["look_at"] == ["Casey", "46 year old", "rotator cuff", "injuries"] and r.context["description"] == ""
    assert html.index("Look at these words") < html.index('name="agree"') < html.index("Everything that becomes public")
    assert "Put nothing about me in the file" in programs.prompt_for(member, ANSWERS)
    assert shared.look_at(member, file()) == []
    assert put(member, alias="Casey", description="Casey's own plan").alias == "Casey"  # typed as the name to show, so it's their choice


@pytest.mark.django_db
def test_ladders_and_plain_sentences_are_not_contact_details(member, clock):
    begin(member)
    assert put(member, description="Do 10-9-8-7-6-5-4-3-2-1, then 12 10 8 10 12. Rest 60-90 s. Bands and/or a bar, e.g. a low one.")


@pytest.mark.django_db
def test_odd_addresses_are_simply_not_found():
    for path in ("/program/shared/%00/", "/program/shared/a%00b/file/", "/program/shared/a.b/", "/program/shared/none/"):
        assert Client().get(path).status_code == 404


@pytest.mark.django_db
def test_a_very_large_program_in_another_alphabet_can_be_used_and_loaded_again(member, clock, client_for):
    many = [own(id=f"my-move-{n}", name=f"Вправа {n}", steps=["Повільно опускайся вниз. " * 10] * 6) for n in range(39)]
    data = with_own(*many[:13])
    for n, w in enumerate(w for s in data["stages"] for w in s["workouts"]):
        w["exercises"] = [ex("wall-push-up")] + [{**ex("squat"), "id": d["id"]} for d in many[13 * (n % 2):13 * (n % 2) + 13]]
    data["stages"][1]["workouts"][0]["exercises"][1:] = [{**ex("squat"), "id": d["id"]} for d in many[26:]]
    data["exercises"] = many
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    assert len(text.encode()) < F.MAX_BYTES < len(json.dumps(data))  # it fits, but not with every letter escaped
    programs.save_answers(member, ANSWERS)
    assert programs.save_file(member, text) == []
    programs.approve(member, programs.token(programs.draft(member)), clock.day)
    x, u = put(member), other(clock)
    assert client_for(u).post(reverse("use_shared_program", args=[x.key])).url == reverse("own_program_preview")
    assert programs.draft(u).data == x.data
    got = Client().get(reverse("shared_program_file", args=[x.key])).content
    assert programs.save_file(u, got) == [] and programs.draft(u).data == x.data
