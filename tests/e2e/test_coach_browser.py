"""AI Coach in a real browser, on Claudia D's screens: Profile → AI connections → key → consent → ask → answer →
review the suggested change → approve. The provider is a fake transport in the live server's process; nothing leaves
the machine. P12_SHOTS=<dir> saves screenshots."""
import base64
import datetime as dt
import json
import os

import pytest

from coach import provider
from coach.models import CoachProposal
from training import planner

from test_browser import no_overflow, trainee

pytestmark = pytest.mark.django_db(transaction=True)


class Fake:
    def __init__(self, answer):
        self.answer, self.asks = answer, 0

    def post_json(self, url, headers, body):
        if len(body["messages"]) > 1:
            self.asks += 1
        content = json.dumps(self.answer)
        return 200, json.dumps({"choices": [{"finish_reason": "stop", "message": {"content": content}}]})


def shot(page, name):
    d = os.environ.get("P12_SHOTS")
    if d:
        page.screenshot(path=os.path.join(d, f"{name}.png"), full_page=True)


def test_coach_key_consent_ask_review_approve(new_page, settings, monkeypatch):
    settings.PROJECT12_COACH_ENABLED = True
    settings.COACH_SECRET = base64.b64encode(b"k" * 32).decode()
    u, _ = trainee()
    target = planner.future_unstarted(u, u.profile.today() + dt.timedelta(days=1)).first()
    fake = Fake({"title": "You're on track", "evidence": [], "went_well": ["Rows met target both times."],
                 "cant_tell": ["How your shoulder feels"], "suggestions": ["Keep the same days."], "safety_concern": False,
                 "proposal": {"plan_version": planner.latest_version(u).number, "rationale": "A lighter day before the weekend.",
                              "operations": [{"op": "shorten", "session_id": target.pk, "exercise": None,
                                              "alternative": None, "suggestion_key": None}]}})
    monkeypatch.setattr(provider, "transport", fake)

    page = new_page(u)
    page.goto("/app/profile/")
    page.get_by_role("link", name="AI connections").click()
    shot(page, "coach-1-hub")
    page.get_by_role("link", name="Set up with your key").click()
    page.get_by_label("API key").fill("sk-test-" + "x" * 24 + "WXYZ")
    page.get_by_role("button", name="Save and test").click()
    shot(page, "coach-2-consent")
    switch = page.get_by_role("switch", name="Share training summary")
    switch.locator("xpath=..").click()  # the visible switch is part of the label, as a person taps it
    assert switch.is_checked()
    page.get_by_role("button", name="Agree and continue").click()
    shot(page, "coach-3-home")
    page.get_by_role("button", name="How am I progressing toward my pull-up goal?").click()  # fills the question
    assert page.locator("#p12-question").input_value() == "How am I progressing toward my pull-up goal?"
    page.get_by_role("button", name="Ask", exact=True).click()
    assert page.get_by_text("You're on track").first.is_visible()
    shot(page, "coach-4-answer")
    target.refresh_from_db()
    assert not target.short and fake.asks == 1
    page.get_by_role("link", name="Suggested plan change").click()
    shot(page, "coach-5-proposal")
    page.get_by_role("button", name="Approve change").click()
    target.refresh_from_db()
    assert target.short and CoachProposal.objects.get(user=u).status == "applied"
    assert no_overflow(page) and not page.errors
    page.set_viewport_size({"width": 1280, "height": 900})
    shot(page, "coach-6-desktop")
