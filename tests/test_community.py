"""The community (#87, docs/COMMUNITY.md). Synthetic members and posts only."""
import datetime as dt
import re
import uuid

import pytest
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client
from django.urls import get_resolver, reverse
from django.utils import timezone

from accounts import emails
from accounts.models import EmailDelivery, User
from accounts.views import delete_user
from community import kinds, services as s
from community.models import Action, Member, Notice, Post, Reaction, Report, Restriction, Space, Topic
from conftest import make_user
from training import exchange
from training.models import Program

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def fresh_limits():
    cache.clear()


@pytest.fixture
def space(db):
    return kinds.Members().spaces(None)[0]


@pytest.fixture
def person(space):
    def make(name, joined=True, moderator=False, days=30):
        u = make_user(email=f"{name.lower()}@example.test", onboarded_at=timezone.now())
        if moderator:
            call_command("community", "add", u.email)
            u = User.objects.get(pk=u.pk)  # permissions are cached on the object
        if joined:
            m = s.join(u, space, name, adult=True, agreed=True)
            Member.objects.filter(pk=m.pk).update(joined_at=timezone.now() - dt.timedelta(days=days))
        return u
    return make


def me(u, space):
    return Member.objects.get(user=u, space=space)


def start(u, space, title="Grip gives out first", text="Any tips for the last reps?", category="questions"):
    return s.start(u, space, category, title, text, uuid.uuid4())


def reply(u, p, text="Shorter sets helped me."):
    return s.reply(u, p.topic.space, p.topic.uid, text, uuid.uuid4())


def url(name, space, *args):
    return reverse(f"community:{name}", args=[space.uid, *args])


def every_address(space, p, member):
    """Each address of the app, with real things in it, so that a new page is in these tests by itself."""
    for name in get_resolver().namespace_dict["community"][1].reverse_dict:
        if isinstance(name, str) and name != "index":
            uid = {"topic": p.topic.uid, "reply": p.topic.uid, "follow": p.topic.uid, "mark": p.topic.uid, "member": member.uid, "unhide": member.uid}.get(name, p.uid)
            args = [space.uid] if name in ("home", "join", "guidelines", "new", "notices", "settings", "leave", "reports", "dismiss", "pass_up", "ask") else [space.uid, uid]
            yield name, reverse(f"community:{name}", args=args)


def test_closed_to_everybody_until_the_server_opens_it(settings, person, space, client_for):
    ann = person("Ann")
    p = start(ann, space)
    settings.P12_COMMUNITY = False
    c = client_for(ann)
    for name, address in every_address(space, p, me(ann, space)):
        if name != "leave":
            assert (c.get(address).status_code, c.post(address).status_code) in ((404, 404), (405, 404)), name
    assert c.get(reverse("community:index")).status_code == 404
    assert reverse("community:index") not in c.get(reverse("today")).content.decode() + c.get(reverse("profile")).content.decode()
    with pytest.raises(s.NoEntry):
        reply(ann, p)
    assert exchange.build_export(ann, {"community"})["community"][0]["posts"][0]["text"] == p.text  # still theirs to take and to delete
    assert c.post(url("leave", space), {"confirm": "1"}).status_code == 302 and not Topic.objects.exists()


def test_nobody_reads_or_writes_without_an_account_and_a_yes(person, space, client_for):
    ann, bob = person("Ann"), person("Bob", joined=False)
    p = start(ann, space)
    c = client_for(bob)
    for name, address in every_address(space, p, me(ann, space)):
        for r in (Client().get(address), Client().post(address)):
            assert r.status_code == 405 or (r.status_code == 302 and reverse("login") in r["Location"]), name
        if name not in ("join", "guidelines"):
            r = c.get(address)
            assert r.status_code in (404, 405) or r["Location"] == url("join", space), name
            assert c.post(address, {"text": "hello", "form_key": uuid.uuid4()}).status_code in (302, 404, 405), name
    assert Post.objects.count() == 1 and not Member.objects.filter(user=bob).exists()
    c.post(url("join", space), {"name": "Bob", "agree": "1"})  # didn't say that they are 18
    c.post(url("join", space), {"name": "Bob", "adult": "1"})
    assert not Member.objects.filter(user=bob).exists()
    c.post(url("join", space), {"name": "Bob", "agree": "1", "adult": "1"})
    assert c.get(url("home", space)).status_code == 200


class OneProgram(kinds.Kind):
    """A second kind, as another part of an installation would add it."""
    allowed, staff = set(), set()

    def may_enter(self, user, space):
        return (user.pk, space.ref) in self.allowed

    def moderates(self, user, space):
        return (user.pk, space.ref) in self.staff


@pytest.fixture
def program(monkeypatch):
    kind = OneProgram()
    kind.allowed, kind.staff = set(), set()
    monkeypatch.setitem(kinds._kinds, "test-program", kind)
    return kind


def test_two_spaces_never_reach_each_other(program, person, space, client_for):
    one, two = Space.objects.create(kind="test-program", ref="1"), Space.objects.create(kind="test-program", ref="2")
    ann, bob, boss = person("Ann"), person("Bob"), person("Boss", moderator=True)
    program.allowed = {(ann.pk, "1"), (bob.pk, "2")}
    program.staff = {(bob.pk, "2")}
    a = s.join(ann, one, "Ann", adult=True, agreed=True)
    s.join(bob, two, "Bob", adult=True, agreed=True)
    p = start(ann, one, "Only here")
    for who in (bob, boss):  # a moderator elsewhere, and the moderator of everybody's community
        c = client_for(who)
        for place in (one, two, space):  # its own address, and its posts under an address they can open
            for name, address in every_address(place, p, a):
                if place is one or name not in ("home", "join", "guidelines", "new", "notices", "settings", "leave", "reports", "dismiss", "pass_up", "ask"):
                    assert (c.get(address).status_code in (404, 405)) and c.post(address, {"reason": "x", "text": "x"}).status_code == 404, (who.email, name)
    assert "Only here" not in client_for(bob).get(url("home", two), {"q": "Only"}).content.decode()
    assert Post.objects.get().removed_at is None
    program.allowed.clear()  # access ended: the next click is too late, and no email comes
    assert client_for(ann).get(url("topic", one, p.topic.uid)).status_code == 404
    with pytest.raises(s.NoEntry):
        reply(ann, p)
    s.leave(ann, one)  # but what they wrote is still theirs to delete
    assert not Post.objects.exists()


def test_a_page_never_shows_who_is_behind_a_name(person, space, client_for):
    ann, bob, boss = person("Ann"), person("Bob"), person("Boss", moderator=True)
    User.objects.filter(pk=ann.pk).update(display_name="Realname Surname")
    p = start(ann, space)
    s.report(bob, space, p.uid, "other")
    for u in (bob, boss):
        for name, address in every_address(space, p, me(ann, space)):
            html = client_for(u).get(address).content.decode()
            assert "Realname" not in html and "ann@example.test" not in html, name
    with pytest.raises(s.Refused):
        reply(ann, p, "Write to ANN@example.test")


def test_what_members_write_is_only_ever_text(person, space, client_for):
    ann = person("Ann")
    p = start(ann, space, "<img src=x onerror=1>", "<script>alert(1)</script> https://example.com/")
    html = client_for(ann).get(url("topic", space, p.topic.uid)).content.decode() + client_for(ann).get(url("home", space), {"q": "<script>"}).content.decode()
    assert "<script>alert" not in html and "<img src=x" not in html and 'href="https://example.com' not in html
    for bad in ("x" * 5001, "a\u202eb", "  "):
        with pytest.raises(s.Refused):
            reply(ann, p, bad)


@pytest.mark.parametrize("name", ["a", "Project12 Team", "Moderator", "me@example.com", "www.example.com", "Ann\u200b", "ann", "x" * 41])
def test_names_that_are_refused(person, space, name):
    person("Ann")
    with pytest.raises(s.Refused):
        s.join(person("Bob", joined=False), space, name, adult=True, agreed=True)


def test_reply_makes_one_notice_for_each_follower(person, space, client_for):
    ann, bob, cid = person("Ann"), person("Bob"), person("Cid")
    p = start(ann, space)
    first = reply(bob, p)
    key = uuid.uuid4()
    again = [s.reply(cid, space, p.topic.uid, "Same here", key) for _ in range(2)]  # a second tap
    assert again[0] == again[1] and Post.objects.count() == 3
    count = lambda u: s.unseen(me(u, space)).count()
    assert (count(ann), count(bob), count(cid)) == (2, 1, 0)
    client_for(ann).get(url("topic", space, p.topic.uid))
    assert (count(ann), count(bob)) == (0, 1)
    s.follow(ann, space, p.topic.uid, False)
    s.reply(ann, space, p.topic.uid, "Thank you both", uuid.uuid4())  # writing again doesn't start the notices again
    reply(bob, p)
    assert count(ann) == 0
    s.hide(cid, space, first.uid)
    assert count(cid) == 1  # only Ann's
    s.delete(ann, space, Post.objects.get(text="Thank you both").uid)
    assert count(cid) == 0


def test_hiding_somebody_is_private_and_complete(person, space, client_for):
    ann, bob, boss = person("Ann"), person("Bob"), person("Boss", moderator=True)
    p, theirs = start(ann, space, "Ann asks"), start(bob, space, "Bob asks", "a zebra")
    r = reply(bob, p, "Bob answers")
    s.hide(ann, space, r.uid)
    c = client_for(ann)
    assert c.get(url("topic", space, theirs.topic.uid)).status_code == c.get(url("post", space, r.uid)).status_code == 404
    for q in ({}, {"q": "zebra"}):
        page = c.get(url("home", space), q)
        assert "Bob asks" not in page.content.decode()
    assert [t.replies for t in c.get(url("home", space)).context["page"]] == [0] and "Bob answers" not in c.get(url("topic", space, p.topic.uid)).content.decode()
    assert client_for(bob).get(url("topic", space, p.topic.uid)).status_code == 200 and not me(bob, space).notices.exists()
    with pytest.raises(s.Refused):
        s.hide(ann, space, start(boss, space, "News", "x", "announcements").uid)
    s.unhide(ann, space, me(bob, space).uid)
    assert c.get(url("topic", space, theirs.topic.uid)).status_code == 200


def test_only_the_author_changes_or_deletes(person, space, client_for):
    ann, bob = person("Ann"), person("Bob")
    p = start(ann, space)
    r = reply(bob, p)
    c = client_for(ann)
    assert c.get(url("edit", space, r.uid)).status_code == c.post(url("edit", space, r.uid), {"text": "x"}).status_code == c.post(url("delete", space, r.uid)).status_code == 404
    c.post(url("edit", space, p.uid), {"title": "Grip", "text": "Better words", "seen": "new"})
    p.refresh_from_db(); p.topic.refresh_from_db()
    assert (p.text, p.topic.title) == ("Better words", "Grip") and p.edited_at
    c.post(url("delete", space, p.uid))  # others replied: theirs stays, hers is gone
    p.refresh_from_db(); p.topic.refresh_from_db()
    assert (p.text, p.author, p.topic.title, p.topic.locked) == ("", None, "Deleted topic", True) and Post.objects.filter(pk=r.pk).exists()
    alone = start(ann, space, "Nobody replied")
    c.post(url("delete", space, alone.uid))
    assert not Topic.objects.filter(pk=alone.topic_id).exists()


def test_reactions_once_each_and_not_on_your_own(person, space, client_for):
    ann, bob = person("Ann"), person("Bob")
    p = start(ann, space)
    s.react(bob, space, p.uid, "helpful"); s.react(bob, space, p.uid, "same")
    assert Reaction.objects.count() == 2
    s.react(bob, space, p.uid, "helpful")
    assert Reaction.objects.get().kind == "same"
    for u, kind in ((ann, "helpful"), (bob, "bad")):
        with pytest.raises(s.Refused):
            s.react(u, space, p.uid, kind)


@pytest.mark.django_db(transaction=True)
def test_reports_reach_a_moderator_who_decides(person, space, client_for, settings):
    settings.ADMINS = [("Owner", "owner@example.test")]
    ann, bob, cid, boss = person("Ann"), person("Bob"), person("Cid"), person("Boss", moderator=True)
    p = start(ann, space)
    r = reply(bob, p, "Just train through the pain")
    for u in (ann, ann, cid):
        client_for(u).post(url("report", space, r.uid), {"reason": "danger", "detail": "Could hurt someone"})
    assert Report.objects.count() == 2 and len(mail.outbox) == 1  # one email until the reports are dealt with
    assert "pain" not in mail.outbox[0].body and "Bob" not in mail.outbox[0].body
    s.edit(bob, space, r.uid, "new", "Something harmless")
    c = client_for(boss)
    html = c.get(url("reports", space)).content.decode()
    assert "Just train through the pain" in html and "Could hurt someone" in html
    for u in (ann, bob):
        assert client_for(u).get(url("reports", space)).status_code == client_for(u).post(url("remove", space, r.uid), {"reason": "x"}).status_code == 404
    c.post(url("remove", space, r.uid))  # no reason
    assert Post.objects.get(pk=r.pk).removed_at is None
    c.post(url("remove", space, r.uid), {"reason": "Dangerous advice", "back": "reports"})
    assert not Report.objects.filter(closed_at__isnull=True).exists() and Action.objects.get().action == "removed reply"
    page = client_for(cid).get(url("topic", space, p.topic.uid)).content.decode()
    assert "harmless" not in page and "A moderator removed this" in page
    assert "Dangerous advice" in client_for(bob).get(url("notices", space)).content.decode()
    c.post(url("restore", space, r.uid))
    assert "harmless" in client_for(cid).get(url("topic", space, p.topic.uid)).content.decode()


def test_a_removed_topic_is_gone_for_everybody_else(person, space, client_for):
    ann, bob, boss = person("Ann"), person("Bob"), person("Boss", moderator=True)
    p = start(ann, space, "Buy my zebra")
    r = reply(bob, p, "zebra?")
    s.remove(boss, space, p.uid, "Advertising")
    for u in (ann, bob):
        c = client_for(u)
        assert {c.get(url(n, space, x)).status_code for n, x in (("topic", p.topic.uid), ("post", p.uid), ("post", r.uid), ("edit", p.uid))} == {404}
        assert "Buy my" not in c.get(url("home", space), {"q": "zebra"}).content.decode()
        with pytest.raises((s.NoEntry, s.Refused)):
            reply(u, p)
    assert client_for(boss).get(url("topic", space, p.topic.uid)).status_code == 200
    assert not s.unseen(me(ann, space)).filter(kind="reply").exists()


def test_a_limit_holds_against_open_forms_and_leaving(person, space, client_for):
    ann, bob, boss = person("Ann"), person("Bob"), person("Boss", moderator=True)
    p = start(ann, space)
    r = reply(bob, p)
    s.restrict(boss, space, me(bob, space).uid, "read", "7", "Insults")
    for act in (lambda: start(bob, space), lambda: reply(bob, p), lambda: s.edit(bob, space, r.uid, "new", "x"), lambda: s.react(bob, space, p.uid, "helpful"),
                lambda: s.settings(bob, space, "Other", "blue", False)):
        with pytest.raises(s.Refused):
            act()
    assert "Insults" in client_for(bob).get(url("home", space)).content.decode()
    s.leave(bob, space)
    assert not Post.objects.filter(pk=r.pk).exists() and me(bob, space).name == ""
    s.tidy()
    s.join(bob, space, "Bobby", adult=True, agreed=True)
    with pytest.raises(s.Refused):
        reply(bob, p)
    s.restrict(boss, space, me(bob, space).uid, "out", "", "Again")
    c = client_for(bob)
    assert c.get(url("home", space)).status_code == c.get(url("topic", space, p.topic.uid)).status_code == 403 and "Grip" not in c.get(url("home", space)).content.decode()
    assert c.get(reverse("today")).status_code == 200
    s.lift(boss, space, me(bob, space).uid)
    reply(bob, p)
    Restriction.objects.create(member=me(bob, space), kind="read", reason="x", until=timezone.now() - dt.timedelta(seconds=1))  # over by itself
    reply(bob, p)
    with pytest.raises(s.Refused):
        s.restrict(boss, space, me(boss, space).uid, "read", "7", "x")  # never a moderator


def test_closed_topics_and_announcements(person, space):
    ann, boss = person("Ann"), person("Boss", moderator=True)
    with pytest.raises(s.Refused):
        start(ann, space, category="announcements")
    old, news = start(ann, space, "Older"), start(boss, space, "News", "Hello", "announcements")
    start(ann, space, "Newest")
    s.mark(boss, space, news.topic.uid, "pinned", True)
    s.mark(boss, space, old.topic.uid, "locked", True)
    assert s.topics(s.enter(ann, space)).first() == news.topic
    with pytest.raises(s.NoEntry):
        s.mark(ann, space, old.topic.uid, "pinned", True)
    with pytest.raises(s.Refused):
        reply(ann, old)
    s.delete(ann, space, old.uid)  # always possible


def test_new_members_and_floods(person, space):
    new, ann = person("New", days=0), person("Ann")
    p = start(ann, space, text="See www.example.com")
    with pytest.raises(s.Refused):
        reply(new, p, "Cheap at www.example.com")
    for _ in range(4):
        start(ann, space)
    with pytest.raises(s.Refused):
        start(ann, space)


def test_leaving_and_deleting_the_account_leave_nothing(person, space, client_for):
    ann, bob, boss = person("Ann"), person("Bob"), person("Boss", moderator=True)
    p = start(ann, space, "Ann's title", "Ann's text")
    r = reply(bob, p, "Bob's text")
    reply(ann, p, "Ann's answer")
    s.react(ann, space, r.uid, "done")
    s.report(bob, space, p.uid, "other", "Bob's words")
    s.report(ann, space, r.uid, "other", "Ann's words")
    s.leave(ann, space)
    assert Report.objects.get(reason="other", reporter=me(bob, space)).text  # an open report outlives leaving
    s.restrict(boss, space, me(ann, space).uid, "read", "", "x")
    delete_user(ann)
    left = [str(v) for model in (Member, Topic, Post, Notice, Report, Action, Restriction, Reaction) for row in model.objects.values() for v in row.values()]
    assert not [v for v in left if "Ann" in v]
    assert Post.objects.get(pk=r.pk).text == "Bob's text" and client_for(bob).get(url("topic", space, p.topic.uid)).status_code == 200
    bob.delete()  # as Admin does it
    assert not Topic.objects.exists() and not Report.objects.exists()


def test_export_has_only_their_own_words(person, space, client_for):
    ann, bob = person("Ann"), person("Bob")
    reply(bob, start(ann, space, text="Ann's text"), "Bob's text")
    out = client_for(ann).get(reverse("data:export"), {"include": ["community"]}).content.decode()
    assert "Ann's text" in out and "Bob" not in out
    assert "community" not in client_for(ann).get(reverse("data:export"), {"include": ["profile", "wellness"]}).json()


def test_one_email_a_day_and_only_a_number(person, space, program, monkeypatch):
    ann, bob = person("Ann"), person("Bob")
    noon = timezone.now().replace(hour=12, minute=0)
    monkeypatch.setattr("accounts.models.Profile.local_now", lambda self: noon)
    p = start(ann, space, "Secret title")
    reply(bob, p, "Secret reply")
    call_command("send_reminders")
    assert not mail.outbox  # off until she asks
    s.settings(ann, space, "Ann", "blue", True)
    reply(bob, p, "Secret reply"); reply(bob, p, "Secret reply")
    call_command("send_reminders"); call_command("send_reminders")
    body = mail.outbox[0].body
    assert len(mail.outbox) == 1 and "2 new replies" in body and "Secret" not in str(mail.outbox[0].message()) and "Bob" not in body
    noon += dt.timedelta(days=1)
    call_command("send_reminders")
    assert len(mail.outbox) == 1  # nothing new since
    assert EmailDelivery.objects.filter(kind="community").count() == 1
    Client().post(reverse("unsubscribe", args=[emails.unsubscribe_token(ann)]))
    reply(bob, p)
    call_command("send_reminders")
    assert len(mail.outbox) == 1 and re.search(r"/account/unsubscribe/", body)


def test_no_email_after_access_ended(person, program):
    ann, bob = person("Ann"), person("Bob")
    one = Space.objects.create(kind="test-program", ref="1")
    program.allowed = {(ann.pk, "1"), (bob.pk, "1")}
    for u, n in ((ann, "Ann"), (bob, "Bob")):
        s.join(u, one, n, adult=True, agreed=True)
    s.settings(ann, one, "Ann", "blue", True)
    reply(bob, start(ann, one))
    program.allowed = {(bob.pk, "1")}
    from community import mail as m
    sent = []
    m.send(lambda *a: True, lambda *a, **k: sent.append(a) or True, lambda t: False)
    assert not sent
    program.allowed.add((ann.pk, "1"))
    m.send(lambda *a: True, lambda *a, **k: sent.append(a) or True, lambda t: False)
    assert len(sent) == 1


def test_old_reports_and_empty_rows_go(person, space):
    ann, bob, boss = person("Ann"), person("Bob"), person("Boss", moderator=True)
    r = reply(bob, start(ann, space))
    s.report(ann, space, r.uid, "spam")
    s.dismiss(boss, space, list(Report.objects.values_list("pk", flat=True)))
    s.restrict(boss, space, me(bob, space).uid, "read", "1", "x")
    s.leave(bob, space)
    s.tidy(timezone.now() + dt.timedelta(days=89))
    assert Report.objects.exists() and Action.objects.exists()
    Restriction.objects.update(until=timezone.now())
    s.tidy(timezone.now() + dt.timedelta(days=91))
    assert not Report.objects.exists() and not Member.objects.filter(user=bob).exists()
    s.tidy(timezone.now() + dt.timedelta(days=366))
    assert not Action.objects.exists()


def test_an_address_can_show_only_some_communities(program, person, space, client_for, monkeypatch):
    """An installation with more than one address: what doesn't belong there isn't reached or offered there, whoever asks."""
    one, ann = Space.objects.create(kind="test-program", ref="1"), person("Ann")
    program.allowed, program.spaces = {(ann.pk, "1")}, lambda user: [one]
    s.join(ann, one, "Ann", adult=True, agreed=True)
    here, there = start(ann, space), start(ann, one)
    monkeypatch.setattr(kinds, "_places", [lambda request, found: found.kind == "test-program"])
    c = client_for(ann)
    assert c.get(reverse("community:index")).url == url("home", one) and c.get(url("post", one, there.uid)).status_code == 302
    for name, address in every_address(space, here, me(ann, space)):
        assert c.get(address).status_code in (404, 405) and c.post(address, {"confirm": "1"}).status_code == 404, name
    assert me(ann, space).left_at is None


def test_nobody_takes_the_name_of_who_runs_it(program, person):
    one, ann, boss = Space.objects.create(kind="test-program", ref="1"), person("Ann"), person("Boss")
    program.allowed, program.staff, program.taken_names = {(ann.pk, "1")}, {(boss.pk, "1")}, lambda space: ["Sam  Example"]
    with pytest.raises(s.Refused):
        s.join(ann, one, "sam example", adult=True, agreed=True)
    assert s.join(boss, one, "Sam Example", adult=True, agreed=True).name == "Sam Example"


def test_a_moderator_never_handles_a_report_about_themselves(person, space, client_for, settings):
    settings.P12_ADMIN_EMAIL = "owner@example.test"
    settings.ADMINS = [("Owner", "owner@example.test")]
    ann, boss, other = person("Ann"), person("Boss", moderator=True), person("Other", moderator=True)
    p = start(boss, space)
    s.report(ann, space, p.uid, "abuse", "It was the moderator")
    r, c = Report.objects.get(), client_for(boss)
    assert r.upward and me(ann, space).adult_at and "It was the moderator" not in c.get(url("reports", space)).content.decode()
    c.post(url("dismiss", space), {"report": r.pk})
    assert Report.objects.get().closed_at is None
    assert "It was the moderator" in client_for(other).get(url("reports", space)).content.decode()
    client_for(other).post(url("dismiss", space), {"report": r.pk})
    assert Report.objects.get().closed_at


def test_taking_down_ones_own_post_never_settles_the_report(person, space, client_for):
    ann, boss, other = person("Ann"), person("Boss", moderator=True), person("Other", moderator=True)
    p, q = start(boss, space, text="First words"), start(boss, space, text="Second words")
    reply(ann, p)
    for x in (p, q):
        s.report(ann, space, x.uid, "abuse")
    c, still = client_for(boss), lambda: Report.objects.filter(closed_at__isnull=True).count()
    c.post(url("remove", space, p.uid), {"reason": "Mine"})
    assert Post.objects.get(pk=p.pk).removed_at and still() == 2
    c.post(url("restore", space, p.uid))
    assert Post.objects.get(pk=p.pk).removed_at  # only somebody else puts it back
    c.post(url("delete", space, q.uid))
    s.leave(boss, space)
    assert still() == 2 and {r.text.split()[-2] for r in Report.objects.all()} == {"First", "Second"}
    client_for(other).post(url("dismiss", space), {"report": list(Report.objects.values_list("pk", flat=True))})
    assert still() == 0


def test_a_moderator_finds_no_trace_of_a_report_about_themselves(person, space, client_for):
    ann, boss, other = person("Ann"), person("Boss", moderator=True), person("Other", moderator=True)
    p, c = start(boss, space), client_for(boss)
    pages = lambda: [re.sub(r"csrfmiddlewaretoken.*?>|name=.form_key.*?>", "", c.get(url(n, space, *a)).content.decode()) for n, a in  # noqa: E731
                     (("member", [me(boss, space).uid]), ("reports", []), ("home", []), ("notices", []), ("topic", [p.topic.uid]))]
    before = pages()
    s.report(ann, space, p.uid, "abuse")
    assert pages() == before
    s.dismiss(other, space, [Report.objects.get().pk])
    assert pages() == before
    assert "1 reported post" in client_for(other).get(url("member", space, me(boss, space).uid)).content.decode()


def test_moderators_decide_nothing_about_each_other(person, space, client_for):
    boss, other = person("Boss", moderator=True), person("Other")
    s.restrict(boss, space, me(other, space).uid, "read", "7", "Before the role")
    call_command("community", "add", other.email)
    other = User.objects.get(pk=other.pk)
    for who, about in ((boss, other), (other, other), (other, boss)):
        for data in ({"what": "limit", "kind": "out", "days": "7", "reason": "x"}, {"what": "lift"}, {"what": "name"}):
            client_for(who).post(url("member", space, me(about, space).uid), data)
        for act in (lambda: s.lift(who, space, me(about, space).uid), lambda: s.reset_name(who, space, me(about, space).uid)):  # noqa: B023
            with pytest.raises(s.Refused):
                act()
    assert Restriction.objects.get().lifted_at is None and me(other, space).name == "Other" and me(boss, space).name == "Boss"


def test_nothing_comes_from_a_topic_of_somebody_they_hide(person, space, client_for, monkeypatch):
    monkeypatch.setattr("training.management.commands.send_reminders.QUIET_START", dt.time(23, 59, 59))
    monkeypatch.setattr("training.management.commands.send_reminders.QUIET_END", dt.time(0, 0))
    ann, bob, cid, boss = person("Ann"), person("Bob"), person("Cid"), person("Boss", moderator=True)
    p = start(bob, space, "Topic of Bob")
    mine = reply(ann, p)
    s.settings(ann, space, "Ann", "blue", True)
    s.remove(boss, space, mine.uid, "x")
    s.restore(boss, space, mine.uid)
    reply(cid, p, "Before")
    s.hide(ann, space, p.uid)
    reply(cid, p, "After")
    c, email = client_for(ann), lambda: [m for m in mail.outbox if m.to == [ann.email]]
    call_command("send_reminders")
    assert not email() and s.unseen(me(ann, space)).filter(kind__in=("reply", "restored")).count() == 0
    page = c.get(url("notices", space)).content.decode()
    assert "Topic of Bob" not in page and "Cid" not in page and p.topic.uid not in page
    c.post(url("unhide", space, me(bob, space).uid))
    assert s.unseen(me(ann, space)).filter(kind="reply").count() == 2
    s.remove(boss, space, p.uid, "x")  # and nothing from a removed topic
    call_command("send_reminders")
    assert not email() and "Topic of Bob" not in c.get(url("notices", space)).content.decode()


def test_the_email_about_reports_is_tried_again_and_repeated(person, space, settings, monkeypatch, django_capture_on_commit_callbacks):
    settings.ADMINS = [("Owner", "owner@example.test")]
    ann, bob = person("Ann"), person("Bob")
    p, now = start(bob, space), timezone.now()

    def broken(*args, **kwargs):
        raise OSError("no mail today")
    with monkeypatch.context() as m:
        m.setattr(kinds, "mail_admins", broken)
        with django_capture_on_commit_callbacks(execute=True):
            s.report(ann, space, p.uid, "spam")
        s.tidy(now)
    assert Report.objects.get().alerted_at is None and not mail.outbox
    settings.ADMINS = []  # nobody to tell isn't told either
    s.tidy(now)
    assert Report.objects.get().alerted_at is None
    settings.ADMINS = [("Owner", "owner@example.test")]
    for after, emails_ in ((0, 1), (1, 1), (6, 1), (7, 2), (8, 2), (14, 3)):
        s.tidy(now + dt.timedelta(days=after))
        assert len(mail.outbox) == emails_, after
    Report.objects.update(closed_at=now)
    s.tidy(now + dt.timedelta(days=30))
    assert len(mail.outbox) == 3


def test_what_was_removed_and_limits_that_ended_go_on_time(person, space):
    ann, bob, boss = person("Ann"), person("Bob"), person("Boss", moderator=True)
    topic, other, open_case = start(ann, space, "Removed topic"), start(ann, space, "Stays"), start(ann, space, "Open case")
    reply(bob, topic, "In the removed one")
    gone, kept = reply(bob, other, "Removed reply"), reply(bob, other, "Kept reply")
    s.report(bob, space, open_case.uid, "spam")
    for x in (topic, gone, open_case):
        s.remove(boss, space, x.uid, "x")
    Report.objects.update(closed_at=None)
    s.restrict(boss, space, me(bob, space).uid, "read", "1", "x")
    s.restrict(boss, space, me(ann, space).uid, "read", "", "Still in force")
    now = timezone.now()
    s.tidy(now + dt.timedelta(days=89))
    assert Topic.objects.count() == 3 and Post.objects.filter(pk=gone.pk).exists() and Notice.objects.exists()
    s.tidy(now + dt.timedelta(days=91))
    assert {t.title for t in Topic.objects.all()} == {"Stays", "Open case"} and not Post.objects.filter(pk=gone.pk).exists() and Post.objects.filter(pk=kept.pk).exists()
    assert not Notice.objects.exists() and Restriction.objects.count() == 2
    s.dismiss(boss, space, [Report.objects.get().pk])
    s.tidy(now + dt.timedelta(days=367))
    assert {t.title for t in Topic.objects.all()} == {"Stays"} and Restriction.objects.get().reason == "Still in force" and not Action.objects.exists()


def test_somebody_who_said_that_they_are_under_18(person, space, client_for):
    ann, kid = person("Ann"), person("Kid", joined=False)
    for u, age in ((kid, "Under 18"), (ann, "Under 18")):
        Program.objects.create(user=u, status="draft", answers={"age": age})
    with pytest.raises(s.Refused):
        s.join(kid, space, "Kid", adult=True, agreed=True)
    assert not Member.objects.filter(user=kid).exists() and client_for(ann).get(url("home", space)).status_code == 404
    assert client_for(ann).post(url("leave", space), {"confirm": "1"}).status_code == 302
    Program.objects.filter(user=kid).update(answers={"age": "18-29"})
    assert s.join(kid, space, "Kid", adult=True, agreed=True).adult_at


def test_an_older_page_never_overwrites_a_newer_text(person, space, client_for):
    ann, boss = person("Ann"), person("Boss", moderator=True)
    p, c = start(ann, space, "Title", "First"), client_for(ann)
    seen = re.search(r'name="seen" value="([^"]+)"', c.get(url("edit", space, p.uid)).content.decode())[1]
    c.post(url("edit", space, p.uid), {"title": "Title", "text": "Second", "seen": seen})
    for old in ({"seen": seen}, {}):
        r = c.post(url("edit", space, p.uid), {"title": "Title", "text": "Third", **old})
        assert r.status_code == 400 and "Third" in r.content.decode()  # what they typed isn't lost
    assert Post.objects.get(pk=p.pk).text == "Second"
    s.remove(boss, space, p.uid, "x")
    seen = s.mark_of(Post.objects.get(pk=p.pk))
    assert c.post(url("edit", space, p.uid), {"title": "Title", "text": "Fourth", "seen": seen}).status_code == 404
    own = start(boss, space, text="Mine")
    s.remove(boss, space, own.uid, "x")
    with pytest.raises(s.NoEntry):
        s.edit(boss, space, own.uid, "new", "Changed", "T")


def test_kept_posts_lose_the_name_but_stay_theirs(person, space, client_for):
    ann, bob, boss = person("Ann"), person("Bob"), person("Boss", moderator=True)
    p = start(ann, space, "Kept title", "Kept text")
    gone = reply(ann, p, "Removed text")
    s.remove(boss, space, gone.uid, "x")
    s.settings(ann, space, "Ann", "blue", True, True)
    c = client_for(ann)
    c.post(url("leave", space), {"confirm": "1", "keep": "1"})
    page = client_for(bob).get(url("topic", space, p.topic.uid)).content.decode()
    assert "Kept text" in page and "Former member" in page and "Ann" not in page
    assert not Post.objects.filter(pk=gone.pk).exists()  # what a moderator removed isn't kept
    s.tidy(timezone.now() + dt.timedelta(days=400))
    m = me(ann, space)
    assert not m.name and not m.emails and not m.news and c.get(url("home", space)).status_code == 302  # out until they join again
    assert "Kept text" in c.get(reverse("data:export"), {"include": ["community"]}).content.decode()
    assert url("leave", space) in c.get(reverse("data:home")).content.decode()
    c.post(url("leave", space), {"confirm": "1", "keep": "1"})  # the way to delete them later, whatever an old form says
    assert not Topic.objects.exists() and not Member.objects.filter(user=ann).exists()
    b = start(bob, space, text="Bob's kept text")
    s.leave(bob, space, keep=True)
    delete_user(bob)
    assert not Post.objects.filter(pk=b.pk).exists()


def test_leaving_deletes_unless_they_choose_otherwise(person, space, client_for):
    ann = person("Ann")
    start(ann, space)
    client_for(ann).post(url("leave", space), {"confirm": "1"})
    assert not Post.objects.exists()


def test_announcement_emails_only_for_who_asked(person, space, program, monkeypatch):
    ann, bob, boss = person("Ann"), person("Bob"), person("Boss", moderator=True)
    noon = timezone.now().replace(hour=12, minute=0)
    monkeypatch.setattr("accounts.models.Profile.local_now", lambda self: noon)
    start(boss, space, "Before she asked", category="announcements")
    for u in (ann, boss):
        s.settings(u, space, me(u, space).name, "blue", False, True)
    call_command("send_reminders")
    assert not mail.outbox
    p = start(boss, space, "Secret title", "Secret text", "announcements")
    s.remove(boss, space, start(boss, space, "Taken back", category="announcements").uid, "x")
    reply(bob, start(ann, space))  # she didn't ask for these
    call_command("send_reminders"); call_command("send_reminders")
    assert [x.to for x in mail.outbox] == [[ann.email]]  # not Bob, and not who wrote it
    assert "1 new announcement in" in mail.outbox[0].body and "repl" not in mail.outbox[0].body and "Secret" not in str(mail.outbox[0].message())
    Client().post(reverse("unsubscribe", args=[emails.unsubscribe_token(ann)]))
    assert not me(ann, space).news and p


def test_the_reporter_sees_what_became_of_it(person, space, client_for):
    ann, bob, boss = person("Ann"), person("Bob"), person("Boss", moderator=True)
    p = start(bob, space)
    r = reply(bob, p)
    s.report(ann, space, p.uid, "spam")
    s.report(ann, space, r.uid, "abuse")
    shown = lambda: {x.reason: x.status for x in s.my_reports(me(ann, space))}
    assert shown() == {"spam": "Waiting for a moderator", "abuse": "Waiting for a moderator"}
    s.remove(boss, space, r.uid, "The reason for Bob")
    s.dismiss(boss, space, [Report.objects.get(reason="spam").pk])
    assert shown() == {"spam": "Looked at. It stays", "abuse": "Removed"}
    page = client_for(ann).get(url("settings", space)).content.decode()
    assert "The reason for Bob" not in page and "Boss" not in page
    assert not s.my_reports(me(bob, space))


def test_a_report_can_go_past_who_runs_the_space(person, program, monkeypatch, client_for):
    """And what somebody above them decided isn't theirs to undo."""
    one = Space.objects.create(kind="test-program", ref="1")
    ann, bob, run, top = (person(n, joined=False) for n in ("Ann", "Bob", "Run", "Top"))
    program.allowed = {(u.pk, "1") for u in (ann, bob, run, top)}
    monkeypatch.setattr(type(program), "moderates", lambda self, u, sp: u.pk in (run.pk, top.pk), raising=False)
    monkeypatch.setattr(type(program), "above", lambda self, u, sp: u.pk == top.pk, raising=False)
    monkeypatch.setattr(type(program), "above_name", lambda self, sp: "The office", raising=False)
    for u, n in ((ann, "Ann"), (bob, "Bob")):
        s.join(u, one, n, adult=True, agreed=True)
    p = start(bob, one, "T", "Reported words")
    client_for(ann).post(url("report", one, p.uid), {"reason": "abuse", "detail": "Tell nobody here", "above": "on"})
    here, there = s.enter(run, one), s.enter(top, one)
    assert not s.open_reports(here) and not s.reported_posts(here) and s.times_reported(here, me(bob, one)) == 0
    assert "Tell nobody here" not in client_for(run).get(url("reports", one)).content.decode()
    s.dismiss(run, one, [Report.objects.get().pk])
    s.remove(run, one, p.uid, "Mine to remove")
    assert Report.objects.get().closed_at is None and len(s.open_reports(there)) == 1
    s.restore(run, one, p.uid)
    s.dismiss(top, one, [Report.objects.get().pk])
    assert "dismissed report" not in [a.action for a in s.log_of(here)] and "dismissed report" in [a.action for a in s.log_of(there)]
    s.remove(top, one, p.uid, "x")
    s.restrict(top, one, me(bob, one).uid, "out", "", "x")
    for act in (lambda: s.restore(run, one, p.uid), lambda: s.lift(run, one, me(bob, one).uid), lambda: s.restrict(run, one, me(bob, one).uid, "read", "1", "x")):
        with pytest.raises(s.Refused):
            act()
    s.restore(top, one, p.uid); s.lift(top, one, me(bob, one).uid)
    s.restrict(run, one, me(bob, one).uid, "read", "1", "x"); s.lift(run, one, me(bob, one).uid)
    assert s.enter(bob, one).writes


def test_nothing_from_before_comes_back_with_access(person, program, client_for):
    ann, bob = person("Ann", joined=False), person("Bob", joined=False)
    one = Space.objects.create(kind="test-program", ref="1")
    everybody = {(ann.pk, "1"), (bob.pk, "1")}
    program.allowed = set(everybody)
    for u, n in ((ann, "Ann"), (bob, "Bob")):
        s.join(u, one, n, adult=True, agreed=True)
    p = start(ann, one)
    from community import mail as m
    sent = []
    send = lambda: m.send(lambda *a: True, lambda *a, **k: sent.append(k) or True, lambda t: False)
    for keeps, away, back in ((False, lambda: program.allowed.discard((ann.pk, "1")), lambda: program.allowed.add((ann.pk, "1"))),
                              (True, lambda: Space.objects.update(is_open=False), lambda: Space.objects.update(is_open=True))):
        s.settings(ann, one, "Ann", "blue", True, True)
        reply(bob, p, "Before")
        away()
        s.tidy()
        if (ann.pk, "1") not in program.allowed:
            reply(bob, p, "Meanwhile")
        back()
        send(); s.tidy()
        a = me(ann, one)
        assert not sent and not s.unseen(a).exists() and a.emails == a.news == keeps and a.name == "Ann"  # a space that closed changes nobody's choice
    reply(bob, p, "After")
    send()
    assert [k["count"] for k in sent] == [1]


def test_a_write_asks_the_database_whether_the_space_is_open(person, space):
    ann = person("Ann")
    p = start(ann, space)
    Space.objects.update(is_open=False)
    assert space.is_open  # the page still has the old answer
    for act in (lambda: start(ann, space), lambda: reply(ann, p), lambda: s.edit(ann, space, p.uid, "new", "x", "x"), lambda: s.settings(ann, space, "Ann B", "blue"),
                lambda: s.join(person("Cid", joined=False), space, "Cid", adult=True, agreed=True)):
        with pytest.raises(s.NoEntry):
            act()


def test_somebody_with_a_case_sees_only_that(person, program, client_for, monkeypatch):
    one = Space.objects.create(kind="test-program", ref="1")
    ann, bob, cid, top = (person(n, joined=False) for n in ("Ann", "Bob", "Cid", "Top"))
    program.allowed = {(u.pk, "1") for u in (ann, bob, cid)}
    program.staff = {(top.pk, "1")}
    for u, n in ((ann, "Ann"), (bob, "Bob"), (cid, "Cid")):
        s.join(u, one, n, adult=True, agreed=True)
    case, other = start(bob, one, "The case"), start(cid, one, "Private to them")
    elsewhere = reply(bob, other, "Bob elsewhere")
    s.report(ann, one, case.uid, "abuse"); s.report(ann, one, other.uid, "spam"); s.report(ann, one, elsewhere.uid, "spam")
    r = Report.objects.get(post=case)
    monkeypatch.setattr(type(program), "case", lambda self, u, sp, acting=False: ({case.topic_id}, {r.pk}), raising=False)
    monkeypatch.setattr(type(program), "announces", lambda self, u, sp: False, raising=False)
    c = client_for(top)
    pages = [c.get(url("home", one)), c.get(url("home", one), {"q": "Private"}), c.get(url("reports", one)), c.get(url("topic", one, case.topic.uid)), c.get(url("member", one, me(bob, one).uid))]
    assert {x.status_code for x in pages} == {200} and not [x for x in pages if "Private to them" in x.content.decode() or "Bob elsewhere" in x.content.decode()]
    assert "The case" in pages[2].content.decode()
    for above in (False, True):  # set by whoever runs it, or by somebody above them for another report: no limit says which case it belongs to
        Restriction.objects.create(member=me(bob, one), kind="out", reason="An earlier one", above=above, lifted_at=timezone.now())
        now = Restriction.objects.create(member=me(bob, one), kind="read", reason="About something else", above=above)
        page = c.get(url("member", one, me(bob, one).uid)).content.decode()
        assert "1 reported post" in page and "End it now" in page
        assert "About something else" not in page and "An earlier one" not in page and "Earlier limits" not in page
        with monkeypatch.context() as whole:
            whole.setattr(type(program), "case", lambda self, u, sp, acting=False: None, raising=False)
            page = c.get(url("member", one, me(bob, one).uid)).content.decode()
            assert "About something else" in page and "An earlier one" in page
        now.delete()
    here = s.enter(top, one)
    assert (s.reported_posts(here), s.times_reported(here, me(bob, one))) == (1, 1)  # not even the number says that there is more
    for name, uid in (("topic", other.topic.uid), ("post", elsewhere.uid), ("member", me(cid, one).uid)):
        assert c.get(url(name, one, uid)).status_code == 404
    assert c.post(url("remove", one, elsewhere.uid), {"reason": "x"}).status_code == c.post(url("mark", one, other.topic.uid), {"what": "pinned", "on": "1"}).status_code == 404
    s.dismiss(top, one, list(Report.objects.values_list("pk", flat=True)))
    assert set(Report.objects.filter(closed_at__isnull=True).values_list("post", flat=True)) == {other.pk, elsewhere.pk}
    assert c.post(url("join", one), {"name": "Top", "adult": "1", "agree": "1"}).status_code == 404  # looking isn't joining


def test_a_warning_tells_the_member_and_limits_nothing(person, space, client_for):
    ann, boss = person("Ann"), person("Boss", moderator=True)
    c = client_for(boss)
    c.post(url("member", space, me(ann, space).uid), {"what": "limit", "kind": "warn", "days": "7", "reason": ""})
    assert not Notice.objects.exists()  # no reason
    c.post(url("member", space, me(ann, space).uid), {"what": "limit", "kind": "warn", "days": "7", "reason": "Please be kind"})
    page = client_for(ann).get(url("notices", space)).content.decode()
    assert "Please be kind" in page and "Boss" not in page and not Restriction.objects.exists() and s.enter(ann, space).writes
    assert Action.objects.get().action == "warned member"


def test_shut_out_and_let_in_again_within_minutes_brings_nothing_back(person, space):
    ann, bob, boss = person("Ann"), person("Bob"), person("Boss", moderator=True)
    s.settings(ann, space, "Ann", "blue", True, True)
    reply(bob, start(ann, space))
    assert s.unseen(me(ann, space)).count() == 1
    s.restrict(boss, space, me(ann, space).uid, "out", "1", "Insults")
    s.lift(boss, space, me(ann, space).uid)  # before the next tidy
    m = me(ann, space)
    assert (m.emails, m.news) == (False, False) and not s.unseen(m).filter(kind="reply").exists()


def test_only_somebody_who_joined_hears_why_it_is_closed_to_them(program, person, client_for, monkeypatch):
    one = Space.objects.create(kind="test-program", ref="1")
    ann, bob = person("Ann", joined=False), person("Bob", joined=False)
    program.allowed = {(ann.pk, "1")}
    s.join(ann, one, "Ann", adult=True, agreed=True)
    p = start(ann, one, "Only here", "Private to them")
    monkeypatch.setattr(type(program), "closed", lambda self, u, sp: ("It ended", ["Ask whoever runs it."]), raising=False)
    program.allowed = set()
    for name, address in every_address(one, p, me(ann, one)):
        if name not in ("leave", "ask"):  # these have tests of their own
            assert client_for(bob).get(address).status_code in (404, 405), name
            page = client_for(ann).get(address)
            assert page.status_code in (403, 405) and "Private to them" not in page.content.decode() and "Only here" not in page.content.decode(), name
            assert client_for(ann).post(address).status_code in (404, 405), name
    s.leave(ann, one)
    assert client_for(ann).get(url("home", one)).status_code == 404


def test_whoever_runs_a_space_can_hand_a_report_to_those_above(program, person, client_for, monkeypatch, django_capture_on_commit_callbacks):
    one = Space.objects.create(kind="test-program", ref="1")
    ann, bob, runs, top = (person(n, joined=False) for n in ("Ann", "Bob", "Runs", "Top"))
    program.allowed, program.staff = {(u.pk, "1") for u in (ann, bob)}, {(runs.pk, "1"), (top.pk, "1")}
    told = []
    monkeypatch.setattr(type(program), "above", lambda self, u, sp: u.pk == top.pk, raising=False)
    monkeypatch.setattr(type(program), "above_name", lambda self, sp: "The team", raising=False)
    monkeypatch.setattr(type(program), "reported", lambda self, sp, upward, again: told.append(upward) or True, raising=False)
    for u, n in ((ann, "Ann"), (bob, "Bob")):
        s.join(u, one, n, adult=True, agreed=True)
    p, other = start(bob, one), start(bob, one, "Another")
    with django_capture_on_commit_callbacks(execute=True):
        s.report(ann, one, p.uid, "abuse"); s.report(ann, one, other.uid, "spam")
    r = Report.objects.get(post=p)
    assert client_for(ann).post(url("pass_up", one), {"report": r.pk}).status_code == client_for(top).post(url("pass_up", one), {"report": r.pk}).status_code == 404
    with django_capture_on_commit_callbacks(execute=True):
        client_for(runs).post(url("pass_up", one), {"report": r.pk})
    assert told == [False, True] and list(Report.objects.filter(upward=True)) == [r]
    assert s.reported_posts(s.enter(runs, one)) == 1 and s.reported_posts(s.enter(top, one)) == 2
    s.dismiss(runs, one, [r.pk])
    assert Report.objects.get(pk=r.pk).closed_at is None  # no longer theirs to close


def test_added_rules_come_after_the_apps_own_as_plain_text(program, person, client_for, monkeypatch):
    one = Space.objects.create(kind="test-program", ref="1")
    ann = person("Ann", joined=False)
    program.allowed = {(ann.pk, "1")}
    monkeypatch.setattr(type(program), "rules", lambda self, sp: ("Runs", "<script>x</script> No spoilers."), raising=False)
    for page in ("join", "guidelines"):
        text = client_for(ann).get(url(page, one)).content.decode()
        assert "&lt;script&gt;x" in text and "<script>x" not in text and text.index("medical advice") < text.index("No spoilers")


def test_the_reminders_dont_ask_about_everybody_when_nothing_is_new(person, space, django_assert_max_num_queries):
    """They run every 15 minutes. 20 members with emails on cost no more questions than one."""
    from community import mail as community_mail
    for n in range(20):
        s.settings(person(f"M{n}"), space, f"M{n}", "blue", True, True)
    quiet = lambda t: False  # noqa: E731
    with django_assert_max_num_queries(16):
        assert community_mail.send(None, None, quiet) == 0
        s.tidy()
    assert Member.objects.filter(emails=True, news=True).count() == 20


def test_a_kind_that_watches_itself_is_still_asked_about_each_member_once_a_day(program, person, monkeypatch):
    one = Space.objects.create(kind="test-program", ref="1")
    people = [person(n, joined=False) for n in ("Ann", "Bob", "Cid")]
    program.allowed = {(u.pk, "1") for u in people}
    for u in people:
        s.join(u, one, u.display_name + u.email[0], adult=True, agreed=True)
        s.settings(u, one, me(u, one).name, "blue", True)
    monkeypatch.setattr(type(program), "watched", True)
    program.allowed, now = set(), timezone.now()
    on = lambda: Member.objects.filter(space=one, emails=True).count()  # noqa: E731
    for n in range(96):
        s.tidy(now + dt.timedelta(minutes=15 * n))
    assert on() == 0
    Member.objects.update(emails=True)
    Space.objects.filter(pk=one.pk).update(is_open=False)
    s.tidy(now)  # closed: all of them at once
    assert on() == 0


def test_dates_are_the_readers_own(person, space, client_for):
    ann, boss = person("Ann"), person("Boss", moderator=True)
    type(ann.profile).objects.filter(user=ann).update(timezone="Pacific/Auckland")
    type(ann.profile).objects.filter(user=boss).update(timezone="America/New_York")
    until = dt.datetime(2099, 3, 10, 20, 30, tzinfo=dt.UTC)
    Restriction.objects.create(member=me(ann, space), kind="read", reason="Insults", until=until)
    assert "until 11 March" in client_for(ann).get(url("home", space)).content.decode()
    page = client_for(User.objects.get(pk=boss.pk)).get(url("member", space, me(ann, space).uid)).content.decode()
    assert "until 10 Mar 2099, 16:30" in page and "UTC" not in page


def test_a_closed_space_looks_like_none_at_all_to_everybody_who_didnt_join(program, person, client_for, monkeypatch):
    """Same status and same page as an address that never existed, whatever they are otherwise."""
    one = Space.objects.create(kind="test-program", ref="1")
    ann, invited, left, elsewhere, boss = (person(n, joined=False) for n in ("Ann", "Invited", "Left", "Elsewhere", "Boss"))
    two = Space.objects.create(kind="test-program", ref="2")
    call_command("community", "add", boss.email)
    program.allowed = {(u.pk, "1") for u in (ann, invited, left)} | {(elsewhere.pk, "2")}
    for u, sp, n in ((ann, one, "Ann"), (left, one, "Lefty"), (elsewhere, two, "Else")):
        s.join(u, sp, n, adult=True, agreed=True)
    p = start(ann, one, "Only here", "Private to them")
    s.leave(left, one)
    monkeypatch.setattr(type(program), "closed", lambda self, u, sp: ("It ended", ["Ask whoever runs it."]), raising=False)
    program.allowed = {(elsewhere.pk, "2")}
    Space.objects.filter(pk=one.pk).update(is_open=False)
    body = lambda r: re.sub(r"csrfmiddlewaretoken.*?>|nonce=.*?>", "", r.content.decode()).replace(one.uid, "x").replace("nowhere", "x")  # noqa: E731
    for who in (invited, left, elsewhere, User.objects.get(pk=boss.pk)):
        c = client_for(who)
        for name, address in every_address(one, p, me(ann, one)):
            if name != "leave":
                real, none = c.get(address), c.get(address.replace(one.uid, "nowhere"))
                assert real.status_code in (404, 405) and (real.status_code, body(real)) == (none.status_code, body(none)), (who.email, name)
    r = Client().get(url("home", one))
    assert r.status_code == 302 and reverse("login") in r["Location"] and Client().get("/app/community/nowhere/").status_code == 302
    assert client_for(ann).get(url("home", one)).status_code == 403


def test_only_reports_of_the_own_queue_can_be_handed_on(program, person, client_for, monkeypatch, django_capture_on_commit_callbacks):
    """Mixed with those of another space, outside of one's case, closed, about oneself and handed on before: only the right one goes."""
    one, two = (Space.objects.create(kind="test-program", ref=x) for x in "12")
    ann, bob, runs, helper, top = (person(n, joined=False) for n in ("Ann", "Bob", "Runs", "Helper", "Top"))
    program.allowed = {(u.pk, x) for u in (ann, bob, runs) for x in "12"}
    program.staff = {(runs.pk, "1"), (helper.pk, "1"), (top.pk, "1"), (top.pk, "2")}
    case = {}
    monkeypatch.setattr(type(program), "above", lambda self, u, sp: u.pk == top.pk, raising=False)
    monkeypatch.setattr(type(program), "above_name", lambda self, sp: "The team", raising=False)
    monkeypatch.setattr(type(program), "case", lambda self, u, sp, acting=False: case.get(u.pk), raising=False)
    for u, n in ((ann, "Ann"), (bob, "Bob"), (runs, "Runs")):
        for sp in (one, two):
            s.join(u, sp, n, adult=True, agreed=True)

    def reported(sp, by, title):
        p = start(by, sp, title)
        s.report(ann, sp, p.uid, "abuse")
        return Report.objects.get(post=p)
    mine, outside, closed, again = (reported(one, bob, t) for t in ("Mine", "Outside", "Closed", "Again"))
    foreign, own = reported(two, bob, "Foreign"), reported(one, runs, "About me")
    s.dismiss(runs, one, [closed.pk]); s.pass_up(runs, one, [again.pk])
    every = [r.pk for r in (mine, outside, closed, again, foreign, own)]
    kept = lambda: {r.pk: (r.upward, r.closed_at, r.outcome) for r in Report.objects.exclude(pk=mine.pk)}  # noqa: E731
    before, logged = kept(), Action.objects.count()
    assert client_for(runs).post(url("pass_up", two), {"report": every}).status_code == 404  # not theirs
    case[helper.pk] = ({mine.post.topic_id}, {mine.pk})
    assert client_for(helper).post(url("pass_up", one), {"report": every}).status_code == 302
    assert Report.objects.get(pk=mine.pk).upward and kept() == before and Action.objects.count() == logged + 1
    here = s.enter(helper, one)
    assert s.reported_posts(here) == 0 and not s.open_reports(here) and [a.topic_id for a in s.log_of(here)] == [mine.post.topic_id]
    whole = s.enter(runs, one)
    assert s.reported_posts(whole) == 1 and {a.topic.title for a in s.log_of(whole) if a.action == "passed on report"} == {"Mine", "Again"}
    assert {r.pk for x in s.open_reports(s.enter(top, one)) for r in x["reports"]} == {mine.pk, outside.pk, again.pk, own.pk}
    page = client_for(helper).get(url("reports", one)).content.decode()
    assert not [t for t in ("Outside", "Closed", "Again", "Foreign", "About me") if t in page.split("<main")[1].split("</main")[0]]


@pytest.fixture
def run_by_rita(program, person, monkeypatch):
    """(space, {name: user}) of a space that Rita runs, with Top above her."""
    one = Space.objects.create(kind="test-program", ref="1")
    who = {n: person(n, joined=False) for n in ("Ann", "Bob", "Rita", "Top", "Out")}
    program.allowed, program.staff = {(who[n].pk, "1") for n in ("Ann", "Bob", "Rita")}, {(who["Rita"].pk, "1"), (who["Top"].pk, "1")}
    for name, value in {"above": lambda self, u, sp: u.pk == who["Top"].pk, "above_name": lambda self, sp: "The team", "runner": lambda self, sp: "Rita", "names_reporters": False}.items():
        monkeypatch.setattr(type(program), name, value, raising=False)
    for n in ("Ann", "Bob", "Rita"):
        s.join(who[n], one, n, adult=True, agreed=True)
    return one, who


def test_whoever_runs_a_space_never_learns_who_reported(run_by_rita, client_for):
    one, who = run_by_rita
    p = start(who["Bob"], one)
    s.report(who["Ann"], one, p.uid, "abuse", "He does this a lot")
    pages = {n: client_for(who[n]).get(url("reports", one)).content.decode() for n in ("Rita", "Top")}
    assert "He does this a lot" in pages["Rita"] and "Ann" not in pages["Rita"] and "Ann" in pages["Top"]


def test_who_may_only_look_decides_nothing(run_by_rita, client_for, program, monkeypatch):
    """Asked with every decision, so a permission that ended meanwhile doesn't count, and one for another case neither."""
    one, who = run_by_rita
    case, other = start(who["Bob"], one, "The case"), start(who["Bob"], one, "Another")
    s.report(who["Ann"], one, case.uid, "abuse", above=True); s.report(who["Ann"], one, other.uid, "abuse", above=True)
    s.restrict(who["Top"], one, me(who["Bob"], one).uid, "read", "7", "Insults")
    may = {"act": False}
    monkeypatch.setattr(type(program), "acts", lambda self, u, sp: u.pk != who["Top"].pk or may["act"], raising=False)
    monkeypatch.setattr(type(program), "case", lambda self, u, sp, acting=False: ({case.topic_id}, {case.reports.get().pk}) if acting else None, raising=False)
    c, bob = client_for(who["Top"]), me(who["Bob"], one)
    acts = lambda p: [(url("remove", one, p.uid), {"reason": "x"}), (url("mark", one, p.topic.uid), {"what": "pinned", "on": "1"}), (url("dismiss", one), {"report": p.reports.get().pk})]  # noqa: E731
    about = [(url("member", one, bob.uid), {"what": w, "kind": "out", "days": "", "reason": "x"}) for w in ("limit", "lift", "name")]
    state = lambda: [list(m.objects.order_by("pk").values()) for m in (Post, Topic, Report, Restriction, Member, Action)]  # noqa: E731
    before = state()
    assert "The case" in c.get(url("reports", one)).content.decode() and c.get(url("member", one, bob.uid)).status_code == 200
    for address, data in acts(case) + about:
        assert c.post(address, data).status_code == 404
    may["act"] = True
    for address, data in acts(other):
        assert c.post(address, data).status_code in (302, 404)
    assert state() == before
    assert c.post(*acts(case)[0]).status_code == 302 and Post.objects.get(pk=case.pk).removed_above


def test_asking_those_above_works_without_access_and_nobody_else_can(run_by_rita, client_for, program, monkeypatch):
    one, who = run_by_rita
    asked = []
    monkeypatch.setattr(type(program), "asked", lambda self, sp, member, about, text: asked.append((member and member.name, about and about.kind, text)) or True, raising=False)
    p = start(who["Bob"], one)
    s.remove(who["Rita"], one, p.uid, "Off topic")
    n = Notice.objects.get(member=me(who["Bob"], one), kind="removed")
    logged = Action.objects.count()
    assert client_for(who["Ann"]).get(url("ask", one) + f"?about={n.pk}").status_code == 404 == client_for(who["Ann"]).post(url("ask", one) + f"?about={n.pk}", {"text": "x"}).status_code  # not hers
    assert client_for(who["Out"]).get(url("ask", one)).status_code == client_for(who["Top"]).post(url("ask", one), {"text": "x"}).status_code == 404
    assert client_for(who["Bob"]).post(url("ask", one) + f"?about={n.pk}", {"text": "It was a joke"}).status_code == 302
    s.restrict(who["Rita"], one, me(who["Bob"], one).uid, "out", "", "Enough")
    client_for(who["Bob"]).post(url("ask", one), {"text": "Please look"})
    program.allowed.discard((who["Ann"].pk, "1"))
    client_for(who["Ann"]).post(url("ask", one), {"text": "From outside"})
    client_for(who["Rita"]).post(url("ask", one), {"text": "I need help"})
    assert asked == [("Bob", "removed", "It was a joke"), ("Bob", None, "Please look"), ("Ann", None, "From outside"), (None, None, "I need help")]
    assert Action.objects.count() == logged + 1  # only the limit: the log doesn't say that anybody asked
    s.answer(one, me(who["Bob"], one).uid, "We looked. It stays.")
    assert "We looked. It stays." in client_for(who["Bob"]).get(url("home", one)).content.decode()  # also while they are out


def test_an_announcement_can_go_without_the_email(person, space, monkeypatch):
    ann, boss = person("Ann"), person("Boss", moderator=True)
    s.settings(ann, space, "Ann", "blue", news=True)
    quiet = s.start(boss, space, kinds.ANNOUNCEMENTS, "Quiet", "Text", uuid.uuid4(), mail=False)
    assert quiet.topic.pinned and not s.news(me(ann, space)).exists()
    s.start(boss, space, kinds.ANNOUNCEMENTS, "Loud", "Text", uuid.uuid4())
    assert [t.title for t in s.news(me(ann, space))] == ["Loud"] and s.want_news(space) == (1, 1)


def test_whoever_runs_a_space_reads_only_what_came_of_a_decision_from_above(run_by_rita, client_for):
    """Never why, who reported, whom it was about, or that there was a limit, also after it ended, also from a line without its mark."""
    one, who = run_by_rita
    run, top, bob = who["Rita"], who["Top"], me(who["Bob"], one)
    Member.objects.filter(user=who["Ann"]).update(name="Zelda")
    secret = ("SECRET-REASON", "SECRET-DETAIL", "Zelda", me(who["Ann"], one).uid)
    gone, back, about_rita = start(who["Bob"], one, "Taken away"), start(who["Bob"], one, "Given back"), start(run, one, "By Rita")
    s.restrict(run, one, bob.uid, "read", "7", "Ritas own reason")
    s.lift(run, one, bob.uid)
    for p in (gone, back, about_rita):
        s.report(who["Ann"], one, p.uid, "abuse", "SECRET-DETAIL", above=True)
    s.remove(top, one, gone.uid, "SECRET-REASON 1"), s.remove(top, one, back.uid, "SECRET-REASON 2"), s.restore(top, one, back.uid)
    s.remove(top, one, about_rita.uid, "SECRET-REASON 3")
    s.restrict(top, one, bob.uid, "warn", "7", "SECRET-REASON 4"), s.restrict(top, one, bob.uid, "read", "7", "SECRET-REASON 5")
    c = client_for(run)

    def pages():
        found = {n: c.get(url(*a)) for n, a in {"member": ("member", one, bob.uid), "log": ("reports", one), "topic": ("topic", one, gone.topic.uid), "own": ("topic", one, about_rita.topic.uid), "notices": ("notices", one), "home": ("home", one)}.items()}
        assert {r.status_code for r in found.values()} == {200}
        found = {n: r.content.decode() for n, r in found.items()}
        assert not [(n, x) for n, text in found.items() for x in secret if x in text]
        return found
    seen = pages()
    limit, past = s.limits_of(s.enter(run, one), bob)
    assert limit.above and limit.reason == "" and [x.reason for x in past] == ["Ritas own reason"] and "Ritas own reason" in seen["member"]
    lines = lambda: [(a.action, a.detail, a.member, a.who) for a in s.log_of(s.enter(run, one)) if a.who == "The team"]  # noqa: E731
    outcomes = [("removed topic", "", None, "The team"), ("restored topic", "", None, "The team"), ("removed topic", "", None, "The team"), ("removed topic", "", None, "The team")]
    assert lines() == outcomes and url("restore", one, gone.uid) not in seen["topic"]
    assert "?about=" not in seen["notices"]  # that way is for members

    s.lift(top, one, bob.uid), s.reset_name(top, one, bob.uid)
    pages()
    limit, past = s.limits_of(s.enter(run, one), bob)
    assert limit is None and [x.reason for x in past] == ["Ritas own reason"] and lines() == outcomes
    Action.objects.filter(by=top).update(above=False)  # as before lines were marked
    pages()
    assert lines() == outcomes
    Action.objects.filter(by=top).update(by=None)  # the account is gone
    pages()
    assert lines() == outcomes

    text = client_for(who["Bob"]).get(url("notices", one)).content.decode()  # whom it's about reads why
    assert "SECRET-REASON 1" in text and "SECRET-REASON 5" in text and "SECRET-DETAIL" not in text
    text = client_for(top).get(url("member", one, bob.uid)).content.decode()
    assert "SECRET-REASON 5" in text and "Ritas own reason" in text
    assert "SECRET-REASON 5" in " ".join(a.detail for a in s.log_of(s.enter(top, one)))
