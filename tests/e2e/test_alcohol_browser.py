"""The alcohol journal in a real browser (#79): turn on, add, correct, mark a day, look back, favorites, turn off. Synthetic data only."""
import datetime as dt
import os

import pytest

from alcohol.models import AlcoholFreeDay, Episode, Favorite
from tests.e2e.test_measurements_browser import SIZES, fits, member
from wellness import services as wellness

pytestmark = pytest.mark.django_db(transaction=True)
SHOTS = os.environ.get("P12_SHOTS")


def shot(page, name):
    assert fits(page), name
    if SHOTS:
        page.screenshot(path=f"{SHOTS}/{name}.png", full_page=True)


@pytest.mark.parametrize("size", SIZES)
def test_a_member_keeps_the_journal(new_page, size):
    u = member()
    page = new_page(u, **SIZES[size])
    yesterday = (u.profile.today() - dt.timedelta(days=1)).isoformat()
    page.goto("/app/")
    assert page.locator("text=Alcohol").count() == 0
    page.goto("/app/profile/features/")
    page.click("text=Alcohol")
    page.click("button:has-text('Save')")
    page.goto("/app/")
    shot(page, f"{size}-today")
    page.click("a:has-text('Alcohol')")
    page.wait_for_selector("text=Nothing recorded today")
    shot(page, f"{size}-empty")
    page.goto(f"/app/alcohol/day/{yesterday}/")
    page.click("button:has-text('No alcohol this day')")
    page.wait_for_selector("text=You marked this day as no alcohol")
    shot(page, f"{size}-free")

    # Two drinks on that day; the first replaces the mark only after a yes
    page.click("text=Add a drink")
    page.click(".p12-chip:has-text('Wine')")
    page.fill("[name=name]", "Rioja")
    page.fill("[name=amount]", "150")
    page.fill("[name=abv]", "12.5")
    page.fill("[name=start_time]", "17:00")
    page.click("text=Finished (optional)")
    page.fill("[name=finish_time]", "19:00")
    page.fill("[name=notes]", "Dinner with friends")
    page.check("[name=tags][value=social]")
    shot(page, f"{size}-add")
    page.click("button:has-text('Save')")
    page.wait_for_selector("text=is marked as no alcohol")
    assert not Episode.objects.exists() and page.input_value("[name=name]") == "Rioja"
    shot(page, f"{size}-replace")
    page.click("button:has-text('Save and remove the mark')")
    page.wait_for_selector("text=17:00–19:00")
    page.click("text=Add another drink")
    page.click(".p12-chip:has-text('Spirits')")
    page.fill("[name=start_time]", "22:00")
    page.click("button:has-text('Save')")
    page.wait_for_selector("text=2 recorded drinks")
    shot(page, f"{size}-day")

    page.click("a:has-text('Rioja')")
    page.wait_for_selector("h1:has-text('Change drink')")
    shot(page, f"{size}-edit")
    page.fill("[name=amount]", "175")
    assert not page.is_visible("text=Yes, delete it")  # one tap never deletes
    page.click("summary:has-text('Delete this drink')")
    assert page.is_visible("text=Yes, delete it")
    page.click("button:has-text('Save')")
    page.wait_for_selector("text=175 ml")
    page.click("text=Look back")
    page.wait_for_selector("h1:has-text('Look back')")
    apart = page.evaluate("""() => { const b = [...document.querySelectorAll('.p12-alc-bars > div')].map(x => x.getBoundingClientRect()),
        end = document.querySelector('.p12-alc-bars').getBoundingClientRect().right,
        c = [...document.querySelectorAll('.p12-alc-cal tbody tr:nth-child(3) .p12-alc-cell')].map(x => x.getBoundingClientRect());
        return b.at(-1).right <= end + 1 && [b, c].every(l => l.every((r, i) => !i || l[i - 1].right < r.left)) }""")
    assert apart  # neither the bars nor the days touch each other or run past the edge
    shot(page, f"{size}-month")
    page.goto("/app/alcohol/look-back/?by=week")
    shot(page, f"{size}-week")

    page.goto("/app/alcohol/settings/")
    page.click("a[href='/app/alcohol/favorite/']")
    page.click(".p12-chip:has-text('Beer')")
    page.fill("[name=name]", "Lager")
    page.fill("[name=amount]", "330")
    shot(page, f"{size}-favorite")
    page.click("button:has-text('Save')")
    page.wait_for_selector("text=Lager")
    shot(page, f"{size}-settings")
    page.goto(f"/app/alcohol/day/{yesterday}/")
    page.click("a:has-text('Lager')")
    page.wait_for_selector("h1:has-text('Add a drink')")
    assert (page.input_value("[name=name]"), page.input_value("[name=amount]"), page.input_value("[name=date]")) == ("Lager", "330", yesterday)

    page.goto(f"/app/alcohol/day/{yesterday}/")
    page.click("text=Recorded by mistake?")
    page.wait_for_selector("text=This day has 2 recorded drinks")
    shot(page, f"{size}-confirm")
    page.click("button:has-text('mark no alcohol')")
    page.wait_for_selector("text=You marked this day as no alcohol")
    assert not Episode.objects.exists() and AlcoholFreeDay.objects.count() == Favorite.objects.count() == 1
    wellness.set_enabled(u, [])
    page.goto("/app/")
    assert page.locator("a[href^='/app/alcohol/']").count() == 0 and not page.errors
