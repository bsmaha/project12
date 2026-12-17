"""AI Coach in a real browser: connect a key, choose what to share, ask, apply the suggested change. The provider is a
fake transport in the live server's process; nothing leaves the machine. P12_SHOTS=<dir> saves screenshots."""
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
        self.answer, self.calls = answer, 0

    def post_json(self, url, headers, body):
        self.calls += 1
        content = json.dumps(self.answer)
        return 200, json.dumps({"choices": [{"finish_reason": "stop", "message": {"content": content}}]})


def shot(page, name):
    d = os.environ.get("P12_SHOTS")
    if d:
        page.screenshot(path=os.path.join(d, f"{name}.png"), full_page=True)


def test_coach_key_consent_ask_apply(new_page, settings, monkeypatch):
    settings.PROJECT12_COACH_ENABLED = True
    settings.COACH_SECRET = base64.b64encode(b"k" * 32).decode()
    u, _ = trainee()
    target = planner.future_unstarted(u, u.profile.today() + dt.timedelta(days=1)).first()
    fake = Fake({"summary": "Three sessions done; you're on track.", "observations": ["Rows met target both times."],
                 "proposal": {"plan_version": planner.latest_version(u).number, "rationale": "A lighter day before the weekend.",
                              "operations": [{"op": "shorten", "session_id": target.pk, "exercise": None,
                                              "alternative": None, "suggestion_key": None}]}})
    monkeypatch.setattr(provider, "transport", fake)

    page = new_page(u)
    page.goto("/app/profile/")
    page.get_by_role("link", name="AI Coach").click()
    shot(page, "coach-1-empty")
    page.get_by_label("API key").fill("sk-test-" + "x" * 24 + "WXYZ")
    page.get_by_role("button", name="Save key").click()
    page.get_by_label("Your plan and workout results").check()
    page.get_by_role("button", name="Save", exact=True).click()
    shot(page, "coach-2-ready")
    page.get_by_role("button", name="Ask").click()
    assert page.get_by_text("you're on track").is_visible()
    assert page.get_by_text("do the short version").is_visible()
    shot(page, "coach-3-answer")
    target.refresh_from_db()
    assert not target.short and fake.calls == 1
    page.get_by_role("button", name="Apply").click()
    assert page.get_by_text("Applied").is_visible()
    target.refresh_from_db()
    assert target.short and CoachProposal.objects.get(user=u).status == "applied"
    assert no_overflow(page) and not page.errors
    page.set_viewport_size({"width": 1280, "height": 900})
    shot(page, "coach-4-desktop")
