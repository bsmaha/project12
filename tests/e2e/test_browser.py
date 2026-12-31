import re

import pytest
from django.core import mail

from conftest import due, make_user
from training import planner
from training.models import ScheduledSession, SetResult

pytestmark = pytest.mark.django_db(transaction=True)


def trainee(email="a@example.com"):
    u = make_user(email, strength_days="mon,wed,fri")
    from training import catalog as c
    from training.models import Exercise, ExerciseAlternative
    if not Exercise.objects.exists():
        c.load_catalog(Exercise, ExerciseAlternative)
    today = u.profile.today()
    import datetime as dt
    planner.start_plan(u, today - dt.timedelta(days=today.weekday()))
    s = due(ScheduledSession.objects.filter(user=u, kind="strength").order_by("date").first())
    return u, s


def no_overflow(page):
    return page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1")


def test_signup_to_finished_session(new_page):
    page = new_page()
    page.goto("/account/signup/")
    page.fill("[name=display_name]", "Sam")
    page.fill("[name=email]", "sam@example.com")
    page.fill("[name=password1]", "correct horse battery")
    page.click("button:has-text('Create account')")
    assert "accept the Terms of Use" in page.inner_text("main")  # the box is required, server-side too
    page.fill("[name=password1]", "correct horse battery")
    page.check("[name=accept_terms]")
    page.click("button:has-text('Create account')")
    page.wait_for_url(re.compile(r"verify/sent"))
    link = re.search(r"/account/verify/\S+/", mail.outbox[-1].body).group(0)
    page.goto(link)
    page.click("text=Set up my plan")
    for i in range(6):
        if i == 4:
            page.click("text=Low bar or railing")
            page.click("text=Light resistance band")
        page.click("button[name=next]")
    page.click("button:has-text('Start my plan')")
    page.wait_for_url(re.compile(r"/app/$"))
    assert page.locator(".p12-card").count()
    assert not page.errors


def test_daily_workflow_log_rest_stop_recap_history(new_page):
    u, s = trainee()
    page = new_page(u)
    page.goto("/app/")
    page.click("button:has-text('Start workout')")
    page.click("[data-p12-primary]")  # one tap: target done
    assert "rest" in page.inner_text(".p12-timer__label").lower()
    page.click("[data-p12-primary]")  # start set 2
    page.click("[data-step='-1']")
    page.click("[data-p12-primary]")  # partial
    statuses = page.locator(".p12-set__status").all_inner_texts()
    assert statuses[0].startswith("Done") and statuses[1].startswith("Partial")
    page.click("[data-p12-open=p12-stop]")
    page.click("button[value=time]")
    page.wait_for_url(re.compile(r"recap"))
    page.locator("input[name=difficulty][value=hard]").check()
    page.click("button[name=finish]")
    page.wait_for_url(re.compile(r"/app/$"))
    s.refresh_from_db()
    assert s.status == "partial" and s.difficulty == "hard"
    page.goto("/app/history/")
    assert "Partial" in page.inner_text("main")
    assert not page.errors


def test_interrupted_session_resumes_where_it_stopped(new_page):
    u, s = trainee()
    page = new_page(u)
    page.goto("/app/")
    page.click("button:has-text('Start workout')")
    url = page.url
    page.click("[data-p12-primary]")
    page.wait_for_selector(".p12-timer__label:text-matches('rest', 'i')")  # set saved first
    page.reload()  # refresh mid-rest: the server-side timer survives
    assert "rest" in page.inner_text(".p12-timer__label").lower()
    page.context.close()
    page2 = new_page(u)  # a new browser, later
    page2.goto("/app/")
    assert "in progress" in page2.inner_text(".p12-card").lower()
    page2.click("button:has-text('Resume')")
    assert page2.url == url
    assert page2.locator(".p12-set__status").first.inner_text().startswith("Done")


def test_two_accounts_are_isolated_in_the_browser(new_page):
    a, sa = trainee("a@example.com")
    b, _sb = trainee("b@example.com")
    pa, pb = new_page(a), new_page(b)
    pa.goto("/app/")
    pa.click("button:has-text('Start workout')")
    attempt_url = pa.url
    resp = pb.goto(attempt_url)
    assert resp.status == 404
    pb.goto("/app/")
    assert pb.evaluate("document.body.dataset.p12User") != pa.evaluate("document.body.dataset.p12User")
    # A's offline queue key is A's alone; signing out with an unsaved entry asks, then clears it
    pa.evaluate("localStorage.setItem('p12:pending:' + document.body.dataset.p12User, JSON.stringify([{url:'/x', fields:{client_id:'z'}, at:0}]))")
    pa.goto("/app/profile/")
    pa.click("form[action*=logout] button")
    assert pa.evaluate("Object.keys(localStorage).filter(k => k.startsWith('p12:pending:')).length") == 0


def test_offline_conflict_is_listed_not_saved_and_never_moves(new_page):
    u, s = trainee()
    first = SetResult.objects.filter(attempt__session=s).order_by("attempt__order", "number").first()
    phone = new_page(u)
    phone.goto("/app/")
    phone.click("button:has-text('Start workout')")
    tablet = new_page(u)  # a second device on the same account logs set 1 first
    tablet.goto(phone.url)
    tablet.click("[data-p12-primary]")
    phone.context.set_offline(True)
    phone.click("[data-step='-1']")
    phone.click("[data-p12-primary]")  # queued for set 1 on the phone
    assert "waiting" in phone.inner_text("#p12-save")
    assert phone.locator("[data-p12-row='2'] .p12-set__status").inner_text() == "Now"  # moved on to set 2
    phone.context.set_offline(False)
    phone.locator("#p12-save", has_text="not saved").wait_for()  # (CSP blocks wait_for_function's eval: good)
    assert "NOT saved" in phone.inner_text("[data-p12-recover-list]")
    first.refresh_from_db()
    assert first.actual == first.target  # the tablet's value stands
    assert not SetResult.objects.filter(attempt=first.attempt, is_extra=True).exists()
    assert SetResult.objects.filter(attempt=first.attempt, status="pending").count() == first.attempt.sets.count() - 1


def test_pain_stop_pauses_and_today_shows_paused(new_page):
    u, s = trainee()
    page = new_page(u)
    page.goto("/app/")
    page.click("button:has-text('Start workout')")
    page.click("[data-p12-open=p12-stop]")
    page.click("button[value=pain]")
    page.wait_for_url(re.compile(r"recap"))
    assert "paused" in page.inner_text("main").lower()
    page.goto("/app/")
    assert page.locator("form[action*='resume']").count() == 1
    assert page.locator("button:has-text('Start workout')").count() == 0


@pytest.mark.parametrize("path", ["/", "/program/", "/exercises/", "/equipment/", "/app/", "/app/plan/", "/app/progress/",
                                  "/app/history/", "/app/profile/", "/app/data/", "/account/login/", "/account/signup/", "/terms/"])
def test_narrow_phone_has_no_horizontal_scroll(new_page, path):
    from conftest import NARROW
    u, s = trainee()
    page = new_page(u if path.startswith("/app") else None, **NARROW)
    page.goto(path)
    assert no_overflow(page), path
    assert not page.errors


def test_narrow_phone_workout_and_recap(new_page):
    from conftest import NARROW
    u, s = trainee()
    page = new_page(u, **NARROW)
    page.goto("/app/")
    page.click("button:has-text('Start workout')")
    assert no_overflow(page)
    box = page.locator("[data-p12-primary]").bounding_box()
    assert box and box["x"] >= 0 and box["x"] + box["width"] <= 320
    page.click("[data-p12-open=p12-stop]")
    page.click("button[value=time]")
    page.wait_for_url(re.compile(r"recap"))
    assert no_overflow(page)


def test_stage_card_and_previewed_schedule_change_on_a_phone(new_page):
    from conftest import NARROW
    u, s = trainee()
    page = new_page(u, **NARROW)
    page.goto("/app/plan/")
    card = page.locator("section[aria-labelledby=p12-stage]")
    assert card.count() == 1 and "Stage 1" in page.inner_text("main")
    assert no_overflow(page)
    page.goto("/app/profile/schedule/")
    page.locator("label.p12-chip:has(input[value=wed])").click()
    page.locator("form button[type=submit], form button:not([type])").last.click()
    page.wait_for_url(re.compile(r"/review/"))
    assert "Nothing is saved until you apply it" in page.inner_text("main") and no_overflow(page)
    u.profile.refresh_from_db()
    assert u.profile.strength_days == "mon,wed,fri"
    page.click("button[value=apply]")
    page.wait_for_url(re.compile(r"/app/plan/$"))
    u.profile.refresh_from_db()
    assert u.profile.strength_days == "mon,fri"
    assert not page.errors


def test_mobile_onboarding_not_sure_two_days_shows_why(new_page):
    from conftest import NARROW
    from accounts.models import User
    u = make_user("ob@example.com")
    from training import catalog as c
    from training.models import Exercise, ExerciseAlternative
    if not Exercise.objects.exists():
        c.load_catalog(Exercise, ExerciseAlternative)
    page = new_page(u, **NARROW)
    page.goto("/app/start/")
    page.locator("label.p12-option:has(input[name=pullups_unknown])").click()
    page.locator("label.p12-option:has(input[name=experience][value=regular])").click()
    page.click("button[name=next]")  # goal
    page.click("button[name=next]")  # minutes
    page.click("button[name=next]")  # days: Mon, Wed, Fri preselected -> keep Tue and Fri only
    for code in ("mon", "wed", "tue"):
        page.locator(f"label.p12-chip:has(input[value={code}])").click()
    assert no_overflow(page)
    page.click("button[name=next]")
    page.click("text=Low bar or railing")
    page.click("button[name=next]")  # equipment
    page.click("button[name=next]")  # safety
    body = page.inner_text("main")
    assert "Why this plan" in body and "weren't sure" in body and no_overflow(page)
    page.click("button:has-text('Start my plan')")
    page.wait_for_url(re.compile(r"/app/$"))
    p = User.objects.get(pk=u.pk).profile
    assert p.pullups_known is False and p.experience == "regular" and p.strength_day_list == ["tue", "fri"]
    assert not page.errors


def test_workout_video_sends_youtube_a_referrer_and_keeps_the_written_steps(new_page):
    from training import videos
    u, _ = trainee()
    videos.publish_picks()
    page = new_page(u)
    seen = []
    page.route("https://www.youtube-nocookie.com/**", lambda r: (seen.append(r.request.all_headers().get("referer")),
                                                                 r.fulfill(body="<p>player</p>", content_type="text/html")))
    page.goto("/app/")
    page.click("button:has-text('Start workout')")
    assert not seen  # nothing loads before the tap
    page.click("[data-p12-video-play]")
    page.wait_for_selector("iframe.p12-video__frame")
    page.frame_locator("iframe.p12-video__frame").get_by_text("player").wait_for()
    assert seen and seen[0]  # without one YouTube shows "error 153" instead of the video
    page.click("summary:has-text('How to do it')")
    assert page.locator(".p12-video__fallback p").first.is_visible()
    assert no_overflow(page) and not page.errors


def test_go_back_to_a_skipped_set(new_page):
    u, s = trainee()
    page = new_page(u)
    page.goto("/app/")
    page.click("button:has-text('Start workout')")
    page.click("button[value=skipped]")
    page.click("[formaction$='/reopen/']")
    page.wait_for_selector("[data-p12-row='1'].is-current")
    page.click("button[value=skipped]")
    page.click("[formaction$='/done/']")
    page.wait_for_selector("[data-p12-row='1'].is-completed")
    page.press("#p12-actual", "Enter")  # Enter in the counter logs the current set
    page.wait_for_selector("[data-p12-row='2'].is-completed")
    assert not page.errors
