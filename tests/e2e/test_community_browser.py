"""The community on a phone, a narrow phone and a desktop (#87). Synthetic members only.
Set P12_SHOTS to a folder to keep pictures of the pages."""
import os

import pytest
from django.core.management import call_command
from django.utils import timezone

from conftest import NARROW, PHONE, make_user

DESKTOP = {"viewport": {"width": 1280, "height": 900}, "is_mobile": False, "has_touch": False}


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("name,view", [("phone", PHONE), ("narrow", NARROW), ("desktop", DESKTOP)])
def test_join_ask_answer_report_and_decide(new_page, live_server, settings, catalog, name, view):
    from community.models import Post
    settings.P12_COMMUNITY = True
    users = [make_user(email=f"{n}@example.test", onboarded_at=timezone.now()) for n in ("ann", "bob", "boss")]
    call_command("community", "add", "boss@example.test")
    ann, bob, boss = [new_page(u, **view) for u in users]
    for page in (ann, bob, boss):
        page.set_default_timeout(10_000)

    def look(page, what):
        assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth"), f"{what} is wider than the screen"
        small = page.evaluate("""[...document.querySelectorAll('main button, main .p12-btn, main summary, .p12-com-top a')].filter(e => e.offsetParent && e.getBoundingClientRect().height + (e.closest('.p12-com-react') ? 8 : 0) < 43.5).map(e => e.textContent.trim())""")
        assert not small, (what, small)
        if folder := os.environ.get("P12_SHOTS"):
            page.screenshot(path=f"{folder}/{name}-{what}.png", full_page=True)

    def join(page, who):
        page.goto("/app/community/everyone/join/")
        look(page, "1-join")
        page.fill("[name=name]", who)
        page.click("label:has([name=adult])")
        page.click("label:has([name=agree])")
        page.click(".p12-actionbar button")
        page.wait_for_url("**/everyone/")

    join(ann, "Ann of the longest hill")
    look(ann, "2-empty")
    last = ann.locator(".p12-com-cats a").last  # the row scrolls sideways on a phone
    ann.locator(".p12-com-cats a").first.focus()
    while not last.evaluate("e => e === document.activeElement"):
        ann.keyboard.press("Tab")
        assert ann.evaluate("document.activeElement.closest('.p12-com-cats') !== null"), "the keyboard skips a category"
    ann.wait_for_function("""() => { const e = document.activeElement, b = e.getBoundingClientRect();
        return b.left >= 0 && b.left < innerWidth - 60 && getComputedStyle(e).boxShadow !== 'none' }""", timeout=3000)  # in view, with its ring
    look(ann, "2-keyboard")
    ann.goto("/app/community/everyone/new/")
    ann.click("label:has([value=questions])")
    ann.fill("[name=title]", "My grip gives out before my back does")
    ann.fill("[name=text]", "On the third set I can't hold the bar.\n\nDoes that get better with time?" + " aVeryLongWordWithoutASpace" * 6)
    look(ann, "3-new")
    ann.click(".p12-actionbar button")
    ann.wait_for_selector(".p12-com-post.is-first")

    join(bob, "Bob")
    bob.click(".p12-com-topics a")
    bob.click("button[value=helpful]")
    bob.wait_for_selector("button[value=helpful][aria-pressed=true]")
    bob.fill("#reply textarea", "It did for me. Dead hangs at the end of each session helped.")
    bob.click("#reply button")
    bob.wait_for_selector(".p12-com-post:not(.is-first)")

    ann.goto("/app/community/everyone/notices/")
    look(ann, "4-notices")
    ann.click(".p12-com-notices a")
    look(ann, "5-topic")
    ann.locator(".p12-com-post:not(.is-first) .p12-com-menu > summary").click()
    look(ann, "6-more")
    assert ann.evaluate("""[...document.querySelectorAll('.p12-com-menu[open] > div > a, .p12-com-menu[open] > div > form > button')].every(e => {
        const b = e.getBoundingClientRect(); return e.contains(document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2)) })"""), "something covers the menu"
    ann.locator("a[href*='/report/']").click()
    ann.click("label:has([value=other])")
    look(ann, "7-report")
    ann.click(".p12-actionbar button")
    ann.goto("/app/community/everyone/settings/")
    look(ann, "8-settings")

    join(boss, "Boss")
    look(boss, "9-list")
    boss.goto("/app/community/everyone/reports/")
    look(boss, "a-reports")
    boss.locator(".p12-com-caseacts a[href*='/member/']").click()
    look(boss, "b-member")
    boss.goto("/app/community/everyone/reports/")
    boss.click(".p12-com-removebox > summary")
    boss.fill("[name=reason]", "Only a test")
    boss.locator("form[action*='/remove/'] button").click()
    boss.wait_for_load_state()
    assert Post.objects.get(first=False).removed_at and not ann.errors + bob.errors + boss.errors
    bob.goto("/app/community/everyone/leave/")
    look(bob, "c-leave")
    bob.click(".p12-actionbar button")
    bob.wait_for_url("**/app/profile/")
    assert Post.objects.count() == 1
