"""The pages of a community (docs/COMMUNITY.md). Every one names its space in the address and asks services.enter who is there. Somebody who
can't be there gets a 404, whatever the address was."""
import functools
import uuid
from urllib.parse import urlencode

from django.contrib import messages
from django.core.exceptions import ObjectDoesNotExist
from django.core.paginator import Paginator
from django.db.models import Count
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from training.views import app_view

from . import by_mail, kinds, services
from .models import Block, Follow, Member, Reaction, Report, Restriction, Space

TOPICS, REPLIES = 20, 30
P = "project12/app/community/"


def _space(request, uid):
    s = kinds.everyone() if uid == kinds.EVERYONE else get_object_or_404(Space, uid=uid)
    if not kinds.is_here(request, s):
        raise Http404
    return s


def _words(space):
    """What every page may say about the space it's in."""
    kind = kinds.of(space)
    kicker, heading = kind.heading(space)
    runner = kind.runner(space)
    return {"space": space, "title": kind.title(space), "kicker": kicker, "heading": heading, "short": kind.short(space), "runner": runner, "team": runner or "A moderator",
            "above_name": kind.above_name(space), "reads": kind.reads(space), "advice": kind.advice, "by_mail": by_mail.is_on(), "stays": kind.stays(space)}


def community_view(view):
    @functools.wraps(view)
    @never_cache
    @app_view(onboarded=False)
    def wrapper(request, space, *args, **kwargs):
        s = _space(request, space)
        try:
            return view(request, s, *args, **kwargs)
        except services.NotJoined:
            return redirect("community:join", s.uid)
        except services.ShutOut as e:
            return render(request, P + "shut_out.html", {**_words(s), "limit": e.restriction, "answers": services.answers(request.user, s)}, status=403)
        except (services.NoEntry, ObjectDoesNotExist) as e:  # not theirs, or gone meanwhile
            if request.method == "GET" and (closed := services.closed_to(request.user, s)):
                return render(request, P + "closed.html", {**_words(s), "why": closed[0], "texts": closed[1], "answers": services.answers(request.user, s)}, status=403)
            raise Http404 from e
    return wrapper


def posting(view):
    return require_POST(community_view(view))


def _page(request, here, name, status=200, **ctx):
    return render(request, P + name, {**_words(here.space), "here": here, "me": here.member, "strip": here.kind.strip(here.user, here.space),
                                      "asks_to_share": services.asks_to_share(here.member), "share": request.POST.get("share", ""),
                                      "unseen": services.unseen(here.member).count() if here.member else 0,
                                      "open_reports": services.reported_posts(here) if here.moderator else 0,
                                      **ctx}, status=status)


def _key(value):
    try:
        return uuid.UUID(value or "")
    except ValueError:
        return uuid.uuid4()


def _to_post(p):
    return redirect("community:post", p.topic.space.uid, p.uid)


@never_cache
@app_view(onboarded=False)
def index(request):
    found = services.spaces(request.user, request)
    if not found:
        raise Http404
    if len(found) == 1:
        return redirect("community:home", found[0].uid)
    return render(request, P + "index.html", {"spaces": [{"uid": s.uid, "title": kinds.of(s).title(s)} for s in found]})


@community_view
def join(request, space):
    try:
        if services.enter(request.user, space).member:
            return redirect("community:home", space.uid)
    except services.NotJoined:
        pass
    old, error = Member.objects.filter(space=space, user=request.user).first(), ""
    note = kinds.of(space).note(space)
    if old and old.left_at and old.posts.exists():
        note = f"{note} The posts you left here will show your new name. To avoid that, delete them first under Your data.".strip()
    if request.method == "POST":
        try:
            services.join(request.user, space, request.POST.get("name", ""), request.POST.get("look", ""), "adult" in request.POST, "agree" in request.POST)
            return redirect("community:home", space.uid)
        except services.Refused as e:
            error = str(e)
    return render(request, P + "join.html", {
        **_words(space), "note": note, "points": kinds.of(space).points(space), "rules": kinds.of(space).rules(space), "error": error, "looks": Member.LOOKS, "again": bool(old and old.name),
        "name": request.POST.get("name", old.name if old else "")[:80], "look": request.POST.get("look", old.look if old else "blue")}, status=400 if error else 200)


@community_view
def guidelines(request, space):
    """Also for somebody who hasn't joined yet."""
    try:
        services.enter(request.user, space)
    except services.NotJoined:
        pass
    return render(request, P + "guidelines.html", {**_words(space), "run_by": kinds.of(space).run_by(space), "rules": kinds.of(space).rules(space)})


@community_view
def home(request, space):
    here = services.enter(request.user, space)
    labels = dict(here.kind.categories)
    category = request.GET.get("in", "") if request.GET.get("in") in labels else ""
    q = " ".join(request.GET.get("q", "").replace("\0", "").split())[:80]
    page = Paginator(services.topics(here, category, q), TOPICS).get_page(request.GET.get("page"))
    for t in page:
        t.label = labels.get(t.category, "")
    others = [s for s in services.spaces(request.user, request) if s.pk != space.pk]
    return _page(request, here, "home.html", many=bool(others), others=[{"uid": s.uid, "title": kinds.of(s).heading(s)[1]} for s in others], page=page, categories=here.kind.categories, category=category, q=q,
                 keep=urlencode({"q": q, "in": category}) + "&" if q or category else "")


def _where(here, p):
    """The page of a topic that a post is on."""
    before = services.posts(here, p.topic).filter(first=False, created_at__lt=p.created_at).count()
    return 1 if p.first else before // REPLIES + 1


@community_view
def post(request, space, uid):
    """The way to one post, wherever it is in its topic."""
    here = services.enter(request.user, space)
    p = services.post(here, uid)
    n = _where(here, p)
    return redirect(reverse("community:topic", args=[space.uid, p.topic.uid]) + (f"?page={n}" if n > 1 else "") + f"#p-{p.uid}")


def _shown(here, rows):
    """What the template needs beside each post."""
    counts, mine = {}, set()
    for r in Reaction.objects.filter(post__in=[p.pk for p in rows]).values("post", "kind").annotate(n=Count("pk")):
        counts[r["post"], r["kind"]] = r["n"]
    if here.member:
        mine = set(Reaction.objects.filter(post__in=[p.pk for p in rows], member=here.member).values_list("post", "kind"))
    for p in rows:
        p.badge = here.kind.badge(p.author, here.space) if p.author else ""
        p.mine = bool(here.member and p.author_id == here.member.pk)
        p.can_react = here.writes and p.author_id is not None and not p.mine and not p.removed_at
        p.reactions_shown = [{"code": c, "label": label, "n": counts.get((p.pk, c), 0), "on": (p.pk, c) in mine} for c, label in Reaction.KINDS
                             if p.can_react or counts.get((p.pk, c))]
    return rows


@community_view
def topic(request, space, uid):
    return _topic(request, services.enter(request.user, space), uid)


def _topic(request, here, uid, error="", text="", key=None):
    t = services.topic(here, uid)
    rows = services.posts(here, t)
    page = Paginator(rows.filter(first=False), REPLIES).get_page(request.GET.get("page"))
    shown = _shown(here, [rows.get(first=True), *page])
    if here.member and request.method == "GET":
        services.see(here.member, kind="reply", post__in=[p.pk for p in shown])
    return _page(request, here, "topic.html", topic=t, first=shown[0], replies=shown[1:], page=page, label=dict(here.kind.categories).get(t.category, ""),
                 can_reply=here.writes and (not t.locked or here.moderator) and not t.removed_at, following=bool(here.member and Follow.objects.filter(topic=t, member=here.member, on=True).exists()),
                 form_key=key or uuid.uuid4(), error=error, text=text, status=400 if error else 200)


@community_view
def new(request, space):
    here = services.enter(request.user, space)
    if not here.writes:
        return redirect("community:home" if here.member else "community:join", space.uid)
    error, posted = "", request.POST
    key = _key(posted.get("form_key"))
    category = posted.get("category") or request.GET.get("in", "")
    announcing = here.announces and category == kinds.ANNOUNCEMENTS  # a form of its own
    if request.method == "POST":
        try:
            return _to_post(services.start(request.user, space, posted.get("category", ""), posted.get("title", ""), posted.get("text", ""), key, not announcing or "mail" in posted, share=posted.get("share")))
        except services.Refused as e:
            error = str(e)
    choices = [c for c in here.kind.categories if c[0] != kinds.ANNOUNCEMENTS]
    return _page(request, here, "write.html", error=error, choices=choices, category=category, announcing=announcing, form_key=key,
                 told=services.want_news(space) if announcing else None, mail=request.method == "GET" or "mail" in posted,
                 topic_title=posted.get("title", ""), text=posted.get("text", ""), with_title=True, status=400 if error else 200)


@posting
def reply(request, space, uid):
    key, text = _key(request.POST.get("form_key")), request.POST.get("text", "")
    try:
        return _to_post(services.reply(request.user, space, uid, text, key, share=request.POST.get("share")))
    except services.Refused as e:
        return _topic(request, services.enter(request.user, space), uid, str(e), text, key)


@community_view
def edit(request, space, uid):
    here = services.enter(request.user, space)
    p = services.post(here, uid)
    if here.member is None or p.author_id != here.member.pk or p.removed_at:
        raise Http404
    error, seen = "", request.POST.get("seen", "") if request.method == "POST" else services.mark_of(p)
    if request.method == "POST":
        try:
            return _to_post(services.edit(request.user, space, uid, request.POST.get("seen", ""), request.POST.get("text", ""), request.POST.get("title", "")))
        except services.Refused as e:
            error = str(e)
    return _page(request, here, "write.html", post=p, seen=seen, error=error, topic_title=request.POST.get("title", p.topic.title), with_title=p.first,
                 text=request.POST.get("text", p.text), status=400 if error else 200)


def _said(request, act, *args):
    """Do it; a refusal becomes a message. Returns (done, result)."""
    try:
        return True, act(request.user, *args)
    except services.Refused as e:
        messages.error(request, str(e))
        return False, None


@posting
def delete(request, space, uid):
    left = services.delete(request.user, space, uid)
    messages.info(request, "Deleted.")
    return redirect("community:topic", space.uid, left.uid) if left else redirect("community:home", space.uid)


@posting
def react(request, space, uid):
    _said(request, services.react, space, uid, request.POST.get("kind", ""))
    return redirect("community:post", space.uid, uid)


@posting
def follow(request, space, uid):
    services.follow(request.user, space, uid, request.POST.get("on") == "1")
    return redirect("community:topic", space.uid, uid)


@posting
def hide(request, space, uid):
    ok, other = _said(request, services.hide, space, uid)
    if ok:
        messages.info(request, f"You won't see posts by {other.name or 'this former member'} any more. You can undo this under Settings. Nobody is told.")
    return redirect("community:home", space.uid)


@posting
def unhide(request, space, uid):
    services.unhide(request.user, space, uid)
    return redirect("community:settings", space.uid)


@community_view
def report(request, space, uid):
    here = services.enter(request.user, space)
    p, error = services.post(here, uid), ""
    if here.member is None or p.author_id in (None, here.member.pk) or p.removed_at:
        raise Http404
    if request.method == "POST":
        try:
            services.report(request.user, space, uid, request.POST.get("reason", ""), request.POST.get("detail", ""), bool(request.POST.get("above")))
            messages.info(request, "Thank you. A moderator will look at it. The author isn't told who reported it. You see what became of it under Settings.")
            return redirect("community:post", space.uid, uid)
        except services.Refused as e:
            error = str(e)
    return _page(request, here, "report.html", post=p, reasons=Report.REASONS, reason=request.POST.get("reason", ""), detail=request.POST.get("detail", ""),
                 past=here.kind.moderates(p.author.user, space), above="above" in request.POST, error=error, status=400 if error else 200)


@community_view
def notices(request, space):
    here = services.enter(request.user, space)
    if here.member is None:
        raise services.NotJoined
    rows = services.told(here, services.notices(here.member)[:50])
    response = _page(request, here, "notices.html", rows=rows)
    services.see(here.member, pk__in=[n.pk for n in rows])
    return response


@community_view
def settings(request, space):
    here = services.enter(request.user, space)
    if here.member is None:
        raise services.NotJoined
    m, error, form = here.member, "", {"name": here.member.name, "look": here.member.look, "emails": here.member.emails, "news": here.member.news, "texts": here.member.texts, "share": here.member.sharing == services.SHARING}
    if request.method == "POST":
        form = {"name": request.POST.get("name", m.name), "look": request.POST.get("look", ""), "emails": "emails" in request.POST, "news": "news" in request.POST,
                "texts": by_mail.is_on() and "texts" in request.POST, "share": "share" in request.POST if by_mail.is_on() else None}
        try:
            if form["texts"] and not form["emails"]:
                raise services.Refused("Answer by email needs New replies. Turn that on too.")
            services.settings(request.user, space, **form)
            messages.info(request, "Saved.")
            return redirect("community:settings", space.uid)
        except services.Refused as e:
            error = str(e)
    return _page(request, here, "settings.html", form=form, looks=Member.LOOKS, error=error, status=400 if error else 200,
                 texts_a_day=by_mail.EACH_A_DAY, hidden=[b.other for b in Block.objects.filter(member=m).select_related("other")], reports=services.my_reports(m))


@never_cache
@app_view(onboarded=False)
def ask(request, space):
    """Ask those above whoever runs the space. Not through `enter`: it's also for somebody who was removed or whose access ended."""
    s, about, error = _space(request, space), request.GET.get("about", ""), ""
    about = int(about) if about.isascii() and about.isdigit() and len(about) < 18 else None
    try:
        member = services.asks(request.user, s)
        notice = services.decided(member, about) if about else None
        if request.method == "POST":
            services.ask(request.user, s, request.POST.get("text", ""), about)
            messages.info(request, f"Sent to {kinds.of(s).above_name(s)}." + (" What comes of it shows under Replies to you." if member else ""))
            return redirect("community:home" if member else "community:reports", s.uid)
    except services.NoEntry as e:
        raise Http404 from e
    except services.Refused as e:
        error = str(e)
    return render(request, P + "ask.html", {**_words(s), "me": member, "notice": notice, "text": request.POST.get("text", ""), "error": error, "most": services.ASK_MAX}, status=400 if error else 200)


@never_cache
@app_view(onboarded=False)
def leave(request, space):
    """Works for everybody who wrote here once, whether or not they can still come in."""
    s = _space(request, space)
    m = get_object_or_404(services.memberships(request.user), space=s)
    if request.method == "POST" and "confirm" in request.POST:
        keep = request.POST.get("keep") == "1" and m.left_at is None
        services.leave(request.user, s, keep)
        messages.info(request, "You left the community. Your posts stay there without your name. You can delete them under Your data." if keep
                      else "What you wrote in the community is deleted." if m.left_at else "You left the community, and what you wrote there is deleted.")
        return redirect("profile")
    return render(request, P + "leave.html", {**_words(s), "posts": m.posts.count(), "left": m.left_at})


# ---- moderators ----------------------------------------------------------------------------------------------------------------

def _moderator(request, space):
    here = services.enter(request.user, space)
    if not here.moderator:
        raise Http404
    return here


@posting
def remove(request, space, uid):
    _moderator(request, space)
    ok, t = _said(request, services.remove, space, uid, request.POST.get("reason", ""))
    if request.POST.get("back") == "reports":
        return redirect("community:reports", space.uid)
    return redirect("community:topic", space.uid, t.uid) if ok else redirect("community:post", space.uid, uid)


@posting
def restore(request, space, uid):
    ok, t = _said(request, services.restore, space, uid)
    return redirect("community:topic", space.uid, t.uid) if ok else redirect("community:post", space.uid, uid)


@posting
def mark(request, space, uid):
    services.mark(request.user, space, uid, request.POST.get("what", ""), request.POST.get("on") == "1")
    return redirect("community:topic", space.uid, uid)


@community_view
def reports(request, space):
    here = _moderator(request, space)
    return _page(request, here, "reports.html", rows=services.open_reports(here), actions=services.log_of(here),
                 removed=services.removed_topics(here), passes="" if here.above or not here.acts else here.kind.above_name(space))


@posting
def dismiss(request, space):
    services.dismiss(request.user, space, [int(x) for x in request.POST.getlist("report") if x.isascii() and x.isdigit() and len(x) < 18])
    return redirect("community:reports", space.uid)


@posting
def pass_up(request, space):
    services.pass_up(request.user, space, [int(x) for x in request.POST.getlist("report") if x.isascii() and x.isdigit() and len(x) < 18])
    messages.info(request, f"{kinds.of(space).above_name(space)} looks at it now.")
    return redirect("community:reports", space.uid)


def _limit_name(words, r):
    return words.get(r.kind, (r.get_kind_display(),))[-1]


@community_view
def member(request, space, uid):
    here = _moderator(request, space)
    m = services.member_of(here, uid)
    if request.method == "POST":
        what = request.POST.get("what")
        if what == "limit":
            _said(request, services.restrict, space, uid, request.POST.get("kind", ""), request.POST.get("days", "?"), request.POST.get("reason", ""))
        elif what == "lift":
            _said(request, services.lift, space, uid)
        elif what == "name":
            _said(request, services.reset_name, space, uid)
        return redirect("community:member", space.uid, uid)
    limit, past = services.limits_of(here, m)
    words = here.kind.limit_words
    return _page(request, here, "member.html", member=m, limit=limit, past=[(r, _limit_name(words, r)) for r in past if not limit or r.pk != limit.pk], kinds=[(v, *words.get(v, (label, ""))[:2]) for v, label in (services.WARN, *Restriction.KINDS)],
                 limit_name=limit and _limit_name(words, limit),
                 lengths=services.LENGTHS.items(),
                 reported=services.times_reported(here, m), posts=services.posts_by(here, m), is_moderator=here.kind.moderates(m.user, space))
