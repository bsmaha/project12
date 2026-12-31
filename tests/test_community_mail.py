"""Answering the community by email (docs/COMMUNITY.md). Synthetic members only, and Resend is a stand-in."""
# ruff: noqa: F811 - the fixtures are those of test_community.py
import base64
import datetime as dt
import hashlib
import hmac
import json
import re
import time
import uuid

import pytest
from django.core import mail
from django.core.management import call_command
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts import emails, terms
from accounts.models import User
from accounts.views import delete_user
from community import by_mail, inbound, services as s
from community.models import Block, Member, Post, Received, ReplyAddress
from tests.test_community import fresh_limits, me, person as unasked, program, reply, space, start, url  # noqa: F401

pytestmark = pytest.mark.django_db
SECRET = base64.b64encode(b"s" * 24).decode()


@pytest.fixture
def person(unasked, space):
    """Most here have said yes to their posts in emails."""
    def make(name, **kw):
        u = unasked(name, **kw)
        Member.objects.filter(user=u).update(sharing=s.SHARING, shared_at=timezone.now())
        return u
    return make


@pytest.fixture(autouse=True)
def on(settings, monkeypatch):
    settings.P12_REPLY_DOMAIN, settings.P12_REPLY_API_KEY, settings.P12_REPLY_WEBHOOK_SECRET = "reply.example.test", "re_test", "whsec_" + SECRET
    settings.DEFAULT_FROM_EMAIL = "Project12 <noreply@example.test>"
    noon = timezone.now().replace(hour=12, minute=0)
    monkeypatch.setattr("accounts.models.Profile.local_now", lambda self: noon)


class Resend:
    """What it would answer for each email, and how often it was asked."""

    def __init__(self):
        self.emails, self.asked, self.status, self.meanwhile = {}, [], 200, None

    def get(self, address, **kw):
        assert kw["allow_redirects"] is False and kw["headers"]["Authorization"] == "Bearer re_test"
        number = address.removeprefix(inbound.API)
        self.asked.append(number)
        if self.meanwhile:  # something happens while we wait for the answer
            self.meanwhile()
        body, status = json.dumps(self.emails[number]).encode(), self.status

        class R:
            status_code = status
            __enter__ = lambda r: r  # noqa: E731
            __exit__ = lambda *a: None  # noqa: E731
            iter_content = lambda r, n: iter([body])  # noqa: E731
        return R()


@pytest.fixture
def resend(monkeypatch):
    r = Resend()
    monkeypatch.setattr(inbound.requests, "get", r.get)
    return r


def post(data, secret=SECRET, at=None, body=None):
    body = body or json.dumps({"type": "email.received", "data": data}).encode()
    at = str(int(at or time.time()))
    sign = base64.b64encode(hmac.new(base64.b64decode(secret), f"msg_1.{at}.".encode() + body, hashlib.sha256).digest()).decode()
    return Client(enforce_csrf_checks=True).post(reverse("community_mail"), body, content_type="application/json",
                                                 headers={"svix-id": "msg_1", "svix-timestamp": at, "svix-signature": f"v1,AAAA v1,{sign}"})


def answer(resend, to, sender, text="Thanks, that helps.", number=None, dmarc="pass", headers=None, **more):
    number = number or str(uuid.uuid4())
    resend.emails[number] = {"id": number, "from": sender, "text": text, "authentication": {"spf": "pass", "dkim": "pass", "dmarc": dmarc},
                             "headers": {"from": sender, "message-id": f"<{number}@mail.example>", **(headers or {})}, **more}
    return post({"email_id": number, "from": sender, "to": [to]})


@pytest.fixture
def asked(person, space, program):
    """Ann asked for the text, Bob replied in her topic, and she has the email."""
    ann, bob = person("Ann"), person("Bob")
    s.settings(ann, space, "Ann", "blue", True, texts=True)
    p = start(ann, space, "Grip topic")
    reply(bob, p, "Bob's <b>advice</b>")
    call_command("send_reminders")
    assert len(mail.outbox) == 1
    return ann, bob, p, mail.outbox[0].reply_to[0]


def answers(p):
    return list(Post.objects.filter(topic=p.topic, first=False).order_by("pk").values_list("author__name", "text"))[1:]


def test_from_the_reply_to_the_answer(asked, resend, space, client_for):
    ann, bob, p, to = asked
    m = mail.outbox[0]
    html = m.alternatives[0][0]
    assert m.to == [ann.email] and "Bob's <b>advice</b>" in m.body and "Grip topic" in m.body and "<b>advice" not in html
    assert "Grip" not in m.subject and bob.email not in str(m.message()) and m.extra_headers["Auto-Submitted"] == "auto-generated"
    key = to.split("@")[0].removeprefix("reply-")
    assert key not in str(list(ReplyAddress.objects.values()))
    call_command("send_reminders")
    assert len(mail.outbox) == 1  # each reply goes out once, and isn't counted in the daily number either
    quoted = f"Thanks, that helps.\n\nOn Wed, 31 Dec 2026 at 10:00, Project12\n<noreply@example.test> wrote:\n\n> {by_mail.MARK}\n> Bob's advice"
    assert answer(resend, to.upper(), f"Ann <{ann.email.upper()}>", quoted).status_code == 200
    assert answers(p) == [("Ann", "Thanks, that helps.")]
    assert s.unseen(me(bob, space)).count() == 1
    assert len(mail.outbox) == 1
    page = lambda u: client_for(u).get(url("topic", space, p.topic.uid)).content.decode()  # noqa: E731
    assert "By email" in page(ann) and "By email" not in page(bob)


def test_forged_and_foreign_senders_post_nothing(asked, resend, person):
    ann, bob, p, to = asked
    for sender, more in ((bob.email, {}), (ann.email, {"dmarc": "fail"}), (ann.email, {"dmarc": "unknown"}), (ann.email, {"dmarc": None}), (ann.email, {"authentication": None}),
                         (f"{ann.email} <{bob.email}>", {}), (f"{ann.email}, {bob.email}", {}), (ann.email, {"headers": {"from": bob.email}}),
                         (ann.email, {"headers": {"from": [ann.email, bob.email]}}), (ann.email, {"dmarc": "fail", "headers": {"authentication-results": "mx; dmarc=pass"}})):
        assert answer(resend, to, sender, **more).status_code == 200
    assert not answers(p) and len(mail.outbox) == 1 and not Received.objects.exists()  # and nobody is told


@pytest.mark.parametrize("found,posted", [
    ({"dmarc": "gray", "dkim": "pass", "spf": "pass"}, True),  # Gmail and Outlook, whose policy is p=none
    ({"dmarc": "gray", "dkim": "pass", "spf": "gray"}, True),
    ({"dmarc": "gray", "dkim": "gray", "spf": "pass"}, False),  # another domain sent or signed it
    ({"dmarc": "gray", "dkim": "fail", "spf": "pass"}, False),
    ({"dmarc": "gray", "spf": "pass"}, False),
    ({"dmarc": "fail", "dkim": "pass", "spf": "pass"}, False),
    ({"dmarc": "unknown", "dkim": "pass", "spf": "pass"}, False),
    ({"dmarc": "processing_failed", "dkim": "pass", "spf": "pass"}, False),
    ({"dkim": "pass", "spf": "pass"}, False),
])
def test_the_senders_own_domain_must_vouch_for_it(asked, resend, found, posted):
    ann, bob, p, to = asked
    answer(resend, to, ann.email, authentication=found)
    assert bool(answers(p)) == posted and len(mail.outbox) == 1


def change(user, **values):
    """As a page or Admin does it: another instance of the row, saved."""
    row = User.objects.get(pk=user.pk)
    for k, v in values.items():
        setattr(row, k, v)
    row.save()


def new_and_back(ann):
    old = ann.email
    change(ann, email="new@example.test")
    change(ann, email=old)


MEANWHILE = {
    "another address": lambda ann, space: change(ann, email="new@example.test"),
    "another address and back": lambda ann, space: new_and_back(ann),
    "confirmed anew without a signal": lambda ann, space: User.objects.filter(pk=ann.pk).update(email_verified_at=timezone.now()),
    "not confirmed any more": lambda ann, space: User.objects.filter(pk=ann.pk).update(email_verified_at=None),
    "account closed": lambda ann, space: User.objects.filter(pk=ann.pk).update(is_active=False),
    "address too old": lambda ann, space: ReplyAddress.objects.update(created_at=timezone.now() - dt.timedelta(days=30, minutes=1)),
    "turned off": lambda ann, space: s.settings(ann, space, "Ann", "blue", True),
    "left": lambda ann, space: s.leave(ann, space),
    "shut out": lambda ann, space: me(ann, space).restrictions.create(kind="out", reason="x"),
    "space closed": lambda ann, space: type(space).objects.filter(pk=space.pk).update(is_open=False),
    "new guidelines": lambda ann, space: Member.objects.update(guidelines="old"),
    "account deleted": lambda ann, space: delete_user(ann),
}


@pytest.mark.parametrize("what", MEANWHILE)
def test_what_changes_while_the_email_is_fetched_counts(asked, resend, space, what):
    ann, bob, p, to = asked
    address, resend.meanwhile = ann.email, lambda: MEANWHILE[what](ann, space)
    before = Post.objects.filter(topic=p.topic, first=False).count()
    assert answer(resend, to, address).status_code == 200 and len(resend.asked) == 1
    assert Post.objects.filter(topic=p.topic, first=False).count() == before and len(mail.outbox) == 1 and not Received.objects.exists()


def test_the_new_address_doesnt_open_what_went_to_the_old_one(asked, resend):
    ann, bob, p, to = asked
    change(ann, email="new@example.test")
    answer(resend, to, "new@example.test")
    assert not answers(p) and not ReplyAddress.objects.exists()


# ---- the author's yes ----------------------------------------------------------------------------------------------------------

def test_only_what_was_written_after_the_authors_yes_goes_out(person, space, program, client_for):
    ann, bob, cid = person("Ann"), person("Bob"), person("Cid")
    Member.objects.update(sharing="", shared_at=None)
    s.settings(ann, space, "Ann", "blue", True, texts=True)
    p = s.start(cid, space, "questions", "Old title", "Old text", uuid.uuid4())
    s.follow(ann, space, p.topic.uid, True)
    old = s.reply(bob, space, p.topic.uid, "Old words", uuid.uuid4())
    page, b = url("topic", space, p.topic.uid), client_for(bob)
    assert 'name="share"' in b.get(page).content.decode() and not me(bob, space).sharing
    call_command("send_reminders")
    assert len(mail.outbox) == 1 and "1 new reply" in mail.outbox[0].body and "Old" not in str(mail.outbox[0].message()) and not ReplyAddress.objects.exists()
    b.post(url("reply", space, p.topic.uid), {"text": "New words", "form_key": uuid.uuid4(), "share": "yes"})
    assert me(bob, space).sharing == s.SHARING and me(bob, space).shared_at and 'name="share"' not in b.get(page).content.decode()
    s.edit(bob, space, old.uid, "new", "Old words, changed")
    assert not Post.objects.get(pk=old.pk).mailable  # neither the yes nor an edit makes it eligible
    call_command("send_reminders")
    assert len(mail.outbox) == 2 and "New words" in mail.outbox[1].body and "Old" not in str(mail.outbox[1].message()) and "a topic you follow" in mail.outbox[1].body


@pytest.mark.parametrize("answer", ["no", "", "nonsense"])
def test_without_a_yes_it_is_posted_and_only_counted(person, space, program, client_for, answer):
    ann, bob = person("Ann"), person("Bob")
    s.settings(ann, space, "Ann", "blue", True, texts=True)
    p = start(ann, space)
    Member.objects.filter(user=bob).update(sharing="")
    client_for(bob).post(url("reply", space, p.topic.uid), {"text": "Only here", "form_key": uuid.uuid4(), "share": answer})
    assert Post.objects.get(topic=p.topic, first=False).text == "Only here" and s.asks_to_share(me(bob, space)) == (answer != "no")
    call_command("send_reminders")
    assert len(mail.outbox) == 1 and "Only here" not in str(mail.outbox[0].message()) and "1 new reply" in mail.outbox[0].body


def test_a_count_and_a_text_can_go_the_same_day(person, space, program):
    ann, bob, cid = person("Ann"), person("Bob"), person("Cid")
    s.settings(ann, space, "Ann", "blue", True, texts=True)
    p = start(ann, space)
    Member.objects.filter(user=cid).update(sharing="no")
    reply(bob, p, "May go out")
    reply(cid, p, "May not")
    call_command("send_reminders")
    bodies = [m.body for m in mail.outbox]
    assert len(bodies) == 2 and sum("May go out" in b for b in bodies) == 1 and not any("May not" in b for b in bodies) and sum("1 new reply" in b for b in bodies) == 1


def test_the_yes_can_be_taken_back_for_good(person, space, program, client_for):
    ann, bob = person("Ann"), person("Bob")
    s.settings(ann, space, "Ann", "blue", True, texts=True)
    r = reply(bob, start(ann, space), "Waiting words")
    form = {"name": "Bob", "look": "blue"}
    client_for(bob).post(url("settings", space), form)
    assert me(bob, space).sharing == "no" and not Post.objects.get(pk=r.pk).mailable
    client_for(bob).post(url("settings", space), form | {"share": "on"})
    assert me(bob, space).sharing == s.SHARING and not Post.objects.get(pk=r.pk).mailable
    call_command("send_reminders")
    assert "Waiting" not in "".join(str(m.message()) for m in mail.outbox)


def test_saving_other_settings_isnt_an_answer(person, space, client_for):
    bob = person("Bob")
    Member.objects.update(sharing="")
    client_for(bob).post(url("settings", space), {"name": "Robert", "look": "blue"})
    assert me(bob, space).name == "Robert" and s.asks_to_share(me(bob, space))


# ---- right before it goes out --------------------------------------------------------------------------------------------------

BEFORE_IT_GOES = {
    "turned off": lambda ann, bob, r, space: s.settings(ann, space, "Ann", "blue", True),
    "shut out": lambda ann, bob, r, space: me(ann, space).restrictions.create(kind="out", reason="x"),
    "not confirmed": lambda ann, bob, r, space: User.objects.filter(pk=ann.pk).update(email_verified_at=None),
    "account closed": lambda ann, bob, r, space: User.objects.filter(pk=ann.pk).update(is_active=False),
    "reply deleted": lambda ann, bob, r, space: s.delete(bob, space, r.uid),
    "reply removed": lambda ann, bob, r, space: Post.objects.filter(pk=r.pk).update(removed_at=timezone.now()),
    "topic removed": lambda ann, bob, r, space: type(r.topic).objects.filter(pk=r.topic_id).update(removed_at=timezone.now()),
    "author hidden": lambda ann, bob, r, space: s.hide(ann, space, r.uid),
    "yes taken back": lambda ann, bob, r, space: s.settings(bob, space, "Bob", "blue", share=False),
    "author left": lambda ann, bob, r, space: s.leave(bob, space, keep=True),
    "already read": lambda ann, bob, r, space: s.see(me(ann, space)),
    "space closed": lambda ann, bob, r, space: type(space).objects.filter(pk=space.pk).update(is_open=False),
}


@pytest.mark.parametrize("what", BEFORE_IT_GOES)
def test_everything_is_asked_again_right_before_it_goes(person, space, program, monkeypatch, what):
    from training.management.commands import send_reminders as command
    ann, bob = person("Ann"), person("Bob")
    s.settings(ann, space, "Ann", "blue", True, texts=True)
    r = reply(bob, start(ann, space), "Secret words")
    claim = command.claim

    def late(user, kind, key):
        """It was found and is about to go. Now something changes."""
        if kind == by_mail.KIND:
            BEFORE_IT_GOES[what](ann, bob, r, space)
        return claim(user, kind, key)
    monkeypatch.setattr(command, "claim", late)
    call_command("send_reminders")
    assert "Secret" not in "".join(str(m.message()) for m in mail.outbox) and not ReplyAddress.objects.exists()


def test_a_try_that_failed_doesnt_keep_the_words(person, space, program, monkeypatch):
    ann, bob = person("Ann"), person("Bob")
    s.settings(ann, space, "Ann", "blue", True, texts=True)
    r = reply(bob, start(ann, space), "First words")

    def down(*args, **kw):
        raise OSError
    with monkeypatch.context() as m:
        m.setattr(emails, "send_optional", down)
        call_command("send_reminders")
    assert not mail.outbox and not ReplyAddress.objects.exists()
    s.edit(bob, space, r.uid, "new", "Second words")
    call_command("send_reminders")
    assert len(mail.outbox) == 1 and "Second words" in mail.outbox[0].body and "First" not in mail.outbox[0].body


def test_only_resend_can_call_it(asked, resend, settings):
    ann, bob, p, to = asked
    data = {"email_id": "12345678", "to": [to]}
    assert post(data, secret=base64.b64encode(b"x" * 24).decode()).status_code == 401
    assert post(data, at=time.time() - 301).status_code == 401 and post(data, at=time.time() + 301).status_code == 401
    assert Client().post(reverse("community_mail"), json.dumps({"type": "email.received", "data": data}), content_type="application/json").status_code == 401
    assert Client().get(reverse("community_mail")).status_code == 405
    for body in (b"[]", b"{", b'{"type":"email.received"}', b'{"type":"email.received","data":[]}', b'{"type":"email.sent","data":{}}'):
        assert post(None, body=body).status_code == 200
    assert post({"email_id": "../../emails", "to": [to]}).status_code == 200
    settings.P12_REPLY_WEBHOOK_SECRET = ""
    assert post(data, secret="").status_code == 404
    settings.P12_REPLY_WEBHOOK_SECRET = "whsec_short"
    assert post(data).status_code == 401
    assert not resend.asked and not answers(p)


def test_an_unknown_or_old_address_is_never_looked_at(asked, resend):
    ann, bob, p, to = asked
    for wrong in ("reply-" + "0" * 40 + "@reply.example.test", to.replace("reply.example.test", "evil.test"), "x" + to, "hello@reply.example.test"):
        answer(resend, wrong, ann.email)
    ReplyAddress.objects.update(created_at=timezone.now() - dt.timedelta(days=31))
    answer(resend, to, ann.email)
    assert not resend.asked and not answers(p)
    call_command("send_reminders")
    assert not ReplyAddress.objects.exists()


def test_the_same_email_counts_once_also_after_the_answer_was_deleted(asked, resend, space):
    ann, bob, p, to = asked
    answer(resend, to, ann.email, number="aaaa-1111")
    s.delete(ann, space, Post.objects.filter(author=me(ann, space), first=False).get().uid)
    answer(resend, to, ann.email, number="aaaa-1111")
    answer(resend, to, ann.email, number="bbbb-2222", headers={"message-id": "<aaaa-1111@mail.example>"})
    assert not answers(p)


def test_it_comes_again_when_resend_cannot_be_asked(asked, resend):
    ann, bob, p, to = asked
    resend.status = 500
    assert answer(resend, to, ann.email, number="aaaa-1111").status_code == 503
    resend.status = 200
    assert answer(resend, to, ann.email, number="aaaa-1111").status_code == 200 and len(answers(p)) == 1


@pytest.mark.parametrize("headers", [{"auto-submitted": "auto-replied"}, {"precedence": "bulk"}, {"list-id": "<x>"}, {"return-path": "<>"}, {"x-autoreply": "yes"}])
def test_automatic_answers_are_dropped(asked, resend, headers):
    ann, bob, p, to = asked
    answer(resend, to, ann.email, headers=headers)
    assert not answers(p) and len(mail.outbox) == 1


def ends(what):
    return {
        "turned off": lambda ann, bob, p, space: s.settings(ann, space, "Ann", "blue", True),
        "off and on again": lambda ann, bob, p, space: (s.settings(ann, space, "Ann", "blue"), s.settings(ann, space, "Ann", "blue", True, texts=True)),
        "unsubscribed": lambda ann, bob, p, space: Client().post(reverse("unsubscribe", args=[emails.unsubscribe_token(ann)])),
        "left": lambda ann, bob, p, space: s.leave(ann, space, keep=True),
        "left and joined": lambda ann, bob, p, space: (s.leave(ann, space, keep=True), s.join(ann, space, "Ann", adult=True, agreed=True), s.settings(ann, space, "Ann", "blue", True, texts=True)),
        "shut out": lambda ann, bob, p, space: me(ann, space).restrictions.create(kind="out", reason="x"),
        "account closed": lambda ann, bob, p, space: type(ann).objects.filter(pk=ann.pk).update(is_active=False),
        "account deleted": lambda ann, bob, p, space: delete_user(ann),
        "address changed": lambda ann, bob, p, space: type(ann).objects.filter(pk=ann.pk).update(email="new@example.test"),
        "topic removed": lambda ann, bob, p, space: type(p.topic).objects.filter(pk=p.topic_id).update(removed_at=timezone.now()),
        "topic hidden": lambda ann, bob, p, space: (Post.objects.filter(pk=p.pk).update(author=me(bob, space)), Block.objects.create(member=me(ann, space), other=me(bob, space))),
    }[what]


@pytest.mark.parametrize("what", ["turned off", "off and on again", "unsubscribed", "left", "left and joined", "shut out", "account closed", "account deleted", "address changed", "topic removed", "topic hidden"])
def test_an_old_email_opens_nothing_once_it_ended(asked, resend, space, what):
    ann, bob, p, to = asked
    address = ann.email
    ends(what)(ann, bob, p, space)
    before = Post.objects.count()
    assert answer(resend, to, address).status_code == 200
    assert Post.objects.count() == before and len(mail.outbox) == 1


def test_the_same_rules_as_the_page_and_the_member_reads_why(asked, resend, space):
    ann, bob, p, to = asked
    m = Member.objects.filter(pk=me(ann, space).pk)
    m.update(joined_at=timezone.now())
    answer(resend, to, ann.email, "Look at www.example.com")
    assert "links two days after" in mail.outbox[-1].body and mail.outbox[-1].to == [ann.email]
    answer(resend, to, ann.email, f"Write to {ann.email} instead")
    assert "Your email address is in it" in mail.outbox[-1].body
    type(p.topic).objects.filter(pk=p.topic_id).update(locked=True)
    answer(resend, to, ann.email)
    assert "closed to new replies" in mail.outbox[-1].body and len(mail.outbox) == 4
    me(ann, space).restrictions.create(kind="read", reason="Secret reason")
    answer(resend, to, ann.email)
    assert len(mail.outbox) == 4 and not answers(p)  # three of these a day


def test_a_limit_or_an_empty_answer_says_nothing_more(asked, resend, space):
    ann, bob, p, to = asked
    answer(resend, to, ann.email, None)
    assert "found no text" in mail.outbox[-1].body
    me(ann, space).restrictions.create(kind="read", reason="Secret reason")
    answer(resend, to, ann.email)
    assert "whether you can post there" in mail.outbox[-1].body and "Secret" not in mail.outbox[-1].body and "read" not in mail.outbox[-1].body and not answers(p)


def test_new_terms_first(asked, resend, monkeypatch):
    ann, bob, p, to = asked
    monkeypatch.setattr(terms, "VERSION", "2099-01-01")
    answer(resend, to, ann.email)
    assert not answers(p) and "new terms" in mail.outbox[-1].body


@pytest.mark.parametrize("text,left", [
    ("Yes.\nIn 2026 again.", "Yes.\nIn 2026 again."),
    ("Yes.\n\nAm 31.12.2026 um 10:00 schrieb Project12 <noreply@example.test>:\n> x", "Yes."),
    ("Yes.\n\nFrom: Project12 <noreply@example.test>\nSent: today\n\nBob's words", "Yes."),
    ("Yes.\n\n-----Original Message-----\nBob's words", "Yes."),
    ("Yes.\n\nSent from my iPhone\n\n> x", "Yes."),
    ("Yes.\n-- \nAnn Example\n+1 555 0100", "Yes."),
    ("Yes.\n\nOn Dec 31, 2026, at 10:00, Project12 wrote:\n\n> x", "Yes."),
    (f"Yes.\n\n{by_mail.MARK}\n\nBob's words", "Yes."),
    ("I did 5 at 10:30\n\n> x", "I did 5 at 10:30"),
    ("> x\nYes.", ""),
])
def test_what_others_wrote_is_never_posted(text, left):
    assert inbound.words(text) == left


def test_not_more_emails_than_allowed_and_the_rest_as_a_number(person, space, program, settings):
    ann, bob = person("Ann"), person("Bob")
    settings.P12_REPLY_EMAILS_A_DAY = 2
    s.settings(ann, space, "Ann", "blue", True, texts=True)
    for n in range(4):
        reply(bob, start(ann, space, f"Topic {n}"), f"Reply {n}")
    for _ in range(4):
        call_command("send_reminders")
    assert len(mail.outbox) == 3 and "2 new replies" in mail.outbox[2].body and "Reply" not in mail.outbox[2].body and not mail.outbox[2].reply_to
    assert [re.search(r"Reply \d", m.body)[0] for m in mail.outbox[:2]] == ["Reply 0", "Reply 1"]


def test_what_was_removed_or_deleted_before_is_not_sent(person, space, program):
    ann, bob, boss = person("Ann"), person("Bob"), person("Boss", moderator=True)
    s.settings(ann, space, "Ann", "blue", True, texts=True)
    p = start(ann, space)
    s.remove(boss, space, reply(bob, p, "Removed").uid, "x")
    s.delete(bob, space, reply(bob, p, "Deleted").uid)
    call_command("send_reminders")
    assert not mail.outbox


def test_nobody_is_offered_it_while_the_server_has_no_address(person, space, client_for, settings, program):
    ann, bob = person("Ann"), person("Bob")
    c = client_for(ann)
    c.post(url("settings", space), {"name": "Ann", "look": "blue", "emails": "on", "texts": "on"})
    assert me(ann, space).texts and 'name="texts" checked' in c.get(url("settings", space)).content.decode()
    c.post(url("settings", space), {"name": "Ann", "look": "blue"})
    assert c.post(url("settings", space), {"name": "Ann", "look": "blue", "texts": "on"}).status_code == 400
    assert not me(ann, space).emails and not me(ann, space).texts
    s.settings(ann, space, "Ann", "blue", True, texts=True)
    settings.P12_REPLY_DOMAIN = ""
    assert post({}).status_code == 404 and 'name="texts"' not in c.get(url("settings", space)).content.decode()
    reply(bob, start(ann, space), "Secret reply")
    call_command("send_reminders")
    assert len(mail.outbox) == 1 and "1 new reply" in mail.outbox[0].body and "Secret" not in mail.outbox[0].body
    c.post(url("settings", space), {"name": "Ann", "look": "blue", "emails": "on", "texts": "on"})
    assert me(ann, space).emails and not me(ann, space).texts
