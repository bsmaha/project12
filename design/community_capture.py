"""Seed made-up members and posts into a throwaway design database, then save the real community pages as HTML (#87).

  createdb project12_design   # a scratch database: this script FLUSHES it
  P12_DEBUG=1 P12_DB_NAME=project12_design P12_COMMUNITY=1 python3 design/community_capture.py

Everything here is invented. The reaction names and the "underage" reason are set here until the engine has them (#88).
"""
import datetime as dt
import os
import re
import uuid
import sys

sys.path.insert(0, os.getcwd())
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
import django  # noqa: E402

django.setup()
from django.conf import settings as S  # noqa: E402
from django.contrib.auth.models import Permission  # noqa: E402
from django.test import Client  # noqa: E402
from django.utils import timezone  # noqa: E402

S.ALLOWED_HOSTS = ["*"]
from accounts.models import Profile, User  # noqa: E402
from accounts import terms  # noqa: E402
from community import kinds, services  # noqa: E402
from community.models import Member, Post, Reaction, Report, Restriction, Space, Topic  # noqa: E402
Reaction.KINDS = [("helpful", "", "Helpful"), ("done", "", "Well done"), ("same", "", "Same here")]  # MA's decision on #87; engine change is C's
if "underage" not in dict(Report.REASONS):
    Report.REASONS = Report.REASONS + [("underage", "Might be under 18")]

OUT = os.environ.get("OUT", "/tmp/commrender")
os.makedirs(OUT, exist_ok=True)
if not os.path.exists(f"{OUT}/static"):
    os.symlink(os.path.abspath("static"), f"{OUT}/static")

from django.core.management import call_command  # noqa: E402
if S.DATABASES["default"]["NAME"] != "project12_design":
    raise SystemExit("Refusing: this flushes the database. Use P12_DB_NAME=project12_design.")
call_command("flush", interactive=False, verbosity=0)  # a throwaway design database
NOW = timezone.now()


def user(email, name, staff=False):
    u = User.objects.create_user(email, "a-long-design-password", display_name=name, email_verified_at=NOW)
    Profile.objects.create(user=u, equipment=["low_bar", "band", "high_bar"])
    terms.record(u)
    if staff:
        u.user_permissions.add(Permission.objects.get(codename="moderate"))
    return u


from training import catalog as _cat, planner as _pl  # noqa: E402
from training.models import Exercise, ExerciseAlternative  # noqa: E402
if not Exercise.objects.exists():
    _cat.load_catalog(Exercise, ExerciseAlternative)
space = kinds.everyone()
people = {}
for key, name, look in [("sam", "Sam O.", "blue"), ("rita", "Rita", "green"), ("marco", "Marco at 52", "brown"), ("jun", "Jun", "red"),
                        ("lena", "Lena K", "ink"), ("tom", "Tom from Leeds", "green"), ("ana", "Ana", "brown"),
                        ("long", "Bartholomew Featherstonehaugh-Montgomery", "blue")]:
    u = user(f"{key}@example.test", name)
    if key == "sam":
        u.profile.strength_days = "mon,wed,fri"; u.profile.save()
        _pl.start_plan(u, NOW.date() - dt.timedelta(days=NOW.date().weekday()))
    services.join(u, space, name, look, adult=True, agreed=True)
    Member.objects.filter(user=u).update(joined_at=NOW - dt.timedelta(days=40))
    people[key] = u
mod = user("mod@example.test", "Project12 team", staff=True)
services.join(mod, space, "Project12 team", "ink", adult=True, agreed=True)
newbie = user("new@example.test", "Alex")
limited = user("lim@example.test", "Chris")
services.join(limited, space, "Chris R", "red", adult=True, agreed=True)

k = 0


def topic(who, cat, title, text, hours_ago, replies=(), reactions=()):
    global k
    k += 1
    t = services.start(people.get(who, mod) if who != "mod" else mod, space, cat, title, text, str(uuid.uuid4()))
    t = t if isinstance(t, Topic) else Topic.objects.filter(space=space).order_by("-pk").first()
    at = NOW - dt.timedelta(hours=hours_ago)
    for i, (rw, rt) in enumerate(replies):
        k += 1
        services.reply(people.get(rw, mod) if rw != "mod" else mod, space, t.uid, rt, str(uuid.uuid4()))
    posts = list(Post.objects.filter(topic=t).order_by("pk"))
    for i, p in enumerate(posts):
        Post.objects.filter(pk=p.pk).update(created_at=at + dt.timedelta(minutes=37 * i))
    Topic.objects.filter(pk=t.pk).update(created_at=at, **({"last_at": at + dt.timedelta(minutes=37 * (len(posts) - 1))} if hasattr(Topic, "last_at") else {}))
    for who_r, kind in reactions:
        services.react(people[who_r], space, posts[0].uid, kind)
    return t, posts


ann, _ = topic("mod", "announcements", "Welcome to the Project12 community",
               "This is a place to swap what works, ask questions and cheer each other on.\n\nPlease read the guidelines before you post. "
               "Nothing from your training, meals or journals is ever shared here: only what you type.", 200)
services.mark(mod, space, ann.uid, "pinned", True)
t1, p1 = topic("marco", "milestones", "First strict pull-up at 52!",
               "Fourteen months ago I couldn't hang for ten seconds. This morning: one clean pull-up, chin over the bar, no kick.\n\n"
               "What helped most was the slow negatives and not skipping rest days.",
               3, replies=[("rita", "That's brilliant. Same here with the negatives, they changed everything for me."),
                           ("jun", "Congratulations! How long were your negatives, roughly?"),
                           ("marco", "About five seconds down, three sets of three. Nothing fancy."),
                           ("sam", "This is exactly the post I needed today. Thank you.")],
               reactions=[("rita", "done"), ("jun", "done"), ("sam", "done"), ("ana", "helpful"), ("lena", "done")])
t2, p2 = topic("sam", "questions", "Grip gives out before my back does. What helped you?",
               "On dead hangs my hands open at about 25 seconds, long before anything else is tired. Chalk? Thicker bar? Just patience?",
               6, replies=[("lena", "Patience mostly. I added one extra short hang at the end of each session and it came in about a month."),
                           ("tom", "Towel hangs, but only once the normal hang felt easy.")],
               reactions=[("rita", "same"), ("jun", "same"), ("tom", "helpful")])
t3, _ = topic("ana", "introductions", "Hello from Lisbon", "Started the plan last week with a low bar in the park. Nice to meet you all.", 20,
              replies=[("rita", "Welcome, Ana!")])
t4, _ = topic("long", "training",
              "Has anyone found a good way to fit three short sessions into a week with night shifts and a very unpredictable rota?",
              "I work nights on a rotating rota, so my 'Monday' moves around. I've been treating the plan days as 'first, second, third session' "
              "rather than weekdays, and keeping at least one day between them. It seems to work, but I'd love to hear how others handle shift work, "
              "especially the sleep side of it. https://example.com/my-rota-notes", 30, replies=[("jun", "Same approach here, works fine.")])
t5, _ = topic("tom", "feedback", "Could the rest timer vibrate?", "I keep missing the end of the rest when my phone is in my pocket.", 50)
t6, _ = topic("jun", "training", "Rings or bar for rows?", "Low bar at home, rings at the gym. Does it matter which I use for the rows?", 70)
# an edited reply, a removed reply, a deleted one
services.edit(people["jun"], space, Post.objects.filter(topic=t1, author__user=people["jun"]).first().uid,
              "Congratulations! How long were your negatives, roughly? And how many a week?")
bad = services.reply(people["tom"], space, t2.uid, "Buy my grip course, link in my name", str(uuid.uuid4()))
bad_post = Post.objects.filter(topic=t2).order_by("-pk").first()
services.report(people["sam"], space, bad_post.uid, "spam", "Selling something.")
services.report(people["rita"], space, p1[0].uid if False else Post.objects.filter(topic=t4).first().uid, "private", "")
k += 1
services.reply(people["tom"], space, t6.uid, "Rings every time. And if your elbow hurts, just push through it, the pain goes away after a week.", str(uuid.uuid4()))
risky = Post.objects.filter(topic=t6).order_by("-pk").first()
services.report(people["lena"], space, risky.uid, "danger", "Telling people to train through joint pain.")
services.report(people["rita"], space, risky.uid, "danger", "")
Report.objects.filter(post=risky).update(created_at=NOW - dt.timedelta(minutes=50))
Report.objects.filter(post__topic=t4).update(created_at=NOW - dt.timedelta(hours=3))
services.remove(mod, space, bad_post.uid, "Advertising isn't allowed here.")
services.restrict(mod, space, Member.objects.get(space=space, user=limited).uid, "read", "7", "Repeated rude replies after a warning.")
# notices for Sam: a reply to Sam's topic
services.see(Member.objects.get(space=space, user=people["sam"]))
k += 1
services.reply(people["ana"], space, t2.uid, "Chalk helped me more than I expected. Cheap too.", str(uuid.uuid4()))
k += 1
services.reply(people["marco"], space, t2.uid, "Same as Lena: one extra short hang, every session.", str(uuid.uuid4()))

Post.objects.filter(created_at__gt=NOW - dt.timedelta(minutes=2)).update(created_at=NOW - dt.timedelta(minutes=25))
if hasattr(Topic, "last_at"):
    Topic.objects.filter(last_at__gt=NOW - dt.timedelta(minutes=2)).update(last_at=NOW - dt.timedelta(minutes=25))
C = {}


def client(u):
    c = Client(HTTP_HOST="localhost")
    c.force_login(u)
    return c


out = user("out@example.test", "Pat")
services.join(out, space, "Pat", "brown", adult=True, agreed=True)
services.restrict(mod, space, Member.objects.get(space=space, user=out).uid, "out", "30", "Posted someone else's phone number after a warning.")
services.mark(mod, space, t5.uid, "locked", True)
C["out"], C["reader"] = client(out), client(user("reader@example.test", "Robin"))
C["sam"], C["mod"], C["new"], C["lim"], C["long"] = client(people["sam"]), client(mod), client(newbie), client(limited), client(people["long"])
base = f"/app/community/{space.uid}"
mid = Member.objects.get(space=space, user=limited).uid
pages = {
    "today": ("sam", "/app/"),
    "join": ("new", f"{base}/join/"),
    "home": ("sam", f"{base}/"),
    "home_questions": ("sam", f"{base}/?in=questions"),
    "search": ("sam", f"{base}/?q=grip"),
    "search_none": ("sam", f"{base}/?q=kettlebell"),
    "topic": ("sam", f"/app/community/{space.uid}/topic/{t1.uid}/"),
    "topic_mine": ("sam", f"/app/community/{space.uid}/topic/{t2.uid}/"),
    "topic_long": ("long", f"/app/community/{space.uid}/topic/{t4.uid}/"),
    "new": ("sam", f"{base}/new/"),
    "edit": ("sam", f"/app/community/{space.uid}/post/{Post.objects.filter(topic=t2).order_by('pk').first().uid}/edit/"),
    "report": ("sam", f"/app/community/{space.uid}/post/{Post.objects.filter(topic=t6).order_by('pk').first().uid}/report/"),
    "notices": ("sam", f"{base}/notices/"),
    "settings": ("sam", f"{base}/settings/"),
    "leave": ("sam", f"{base}/leave/"),
    "guidelines": ("sam", f"{base}/guidelines/"),
    "reports": ("mod", f"{base}/reports/"),
    "member": ("mod", f"{base}/member/{mid}/"),
    "topic_mod": ("mod", f"/app/community/{space.uid}/topic/{t2.uid}/"),
    "limited_home": ("lim", f"{base}/"),
    "limited_topic": ("lim", f"/app/community/{space.uid}/topic/{t1.uid}/"),
    "shut_out": ("out", f"{base}/"),
    "home_guest": ("reader", f"{base}/"),
    "topic_guest": ("reader", f"/app/community/{space.uid}/topic/{t1.uid}/"),
    "topic_locked": ("sam", f"/app/community/{space.uid}/topic/{t5.uid}/"),
    "home_empty": ("sam", f"{base}/?in=feedback&q=kettlebell"),
    "topic_removed_mod": ("mod", f"/app/community/{space.uid}/topic/{t2.uid}/#p-{bad_post.uid}"),
    "profile": ("sam", "/app/profile/"),
}
import sys as _s
only = _s.argv[1:]
for name, (who, url) in pages.items():
    if only and name not in only: continue
    r = C[who].get(url, follow=True)
    html = r.content.decode()
    html = html.replace('href="/static/', 'href="static/').replace('src="/static/', 'src="static/')
    open(f"{OUT}/{name}.html", "w").write(html)
    print(r.status_code, name, url)

S.P12_COMMUNITY = False
r = C["sam"].get("/app/", follow=True); print(r.redirect_chain); open(f"{OUT}/today_off.html", "w").write(r.content.decode().replace('href="/static/', 'href="static/').replace('src="/static/', 'src="static/')); print(r.status_code, "today_off")
r = C["sam"].get(f"{base}/"); print(r.status_code, "home when off (should be 404)")
