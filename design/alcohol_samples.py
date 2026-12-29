"""Synthetic contexts for the alcohol journal screens (#78). Used by the design render check and screenshots.

Everything is invented demo data (member "Sam", April 2027). Totals come from alcohol.estimates, so the numbers on the
pictures are the ones the app would show for these entries.
"""
import calendar
import datetime as dt
from decimal import Decimal
from types import SimpleNamespace as NS

from alcohol.estimates import Totals, grams, tenths, GRAMS_PER_DRINK

TODAY = dt.date(2027, 4, 9)  # a Friday
KINDS = [("wine", "Wine"), ("beer", "Beer or cider"), ("spirits", "Spirits"), ("mixed", "Mixed drink"), ("other", "Other")]
UNITS = [("ml", "ml"), ("fl_oz", "US fl oz")]
TAGS = [("social", "Social"), ("dinner", "Dinner"), ("relaxing", "Relaxing"), ("celebration", "Celebration"), ("stress", "Stress"), ("habit", "Habit")]
LABEL = dict(KINDS)
TAG = dict(TAGS)


def _drink(kind, amount, abv, unit="ml", kcal=None):
    return NS(kind=kind, amount=None if amount is None else Decimal(amount), unit=unit, abv=None if abv is None else Decimal(abv), energy_kcal=kcal)


def _row(pk, start, end, kind, name, amount, abv, notes="", tags=(), in_meal=False, unit="ml", next_day=False, kcal=None):
    d = _drink(kind, amount, abv, unit, kcal)
    g = grams(d)
    return NS(pk=pk, url=f"/x/alcohol/drink/{pk}/", time=start + (f"–{end}" if end else ""), kind_label=LABEL[kind], name=name,
              amount=None if amount is None else f"{amount} {dict(UNITS)[unit]}", strength=None if abv is None else f"{abv}%",
              drinks=None if g is None else tenths(g / GRAMS_PER_DRINK), notes=notes, tags=[TAG[t] for t in tags], in_meal=in_meal,
              next_day=next_day, _d=d, _meal=in_meal)


def _totals(rows, energy=False):
    t = Totals()
    for r in rows:
        t.add(r._d, in_meal=r._meal)
    return t.shown(energy)


EPISODES = [
    _row(1, "17:40", "19:00", "wine", "Rioja", "250", "13.5", "Dinner with friends at Marta's", ("social", "dinner")),
    _row(2, "22:10", None, "spirits", "Whisky", "50", "40", "", ("relaxing",)),
]
EPISODES_MORE = EPISODES + [_row(3, "23:30", "00:40", "beer", "", None, "4.5", "", (), next_day=True)]
EPISODES_ENERGY = [
    _row(1, "17:40", "19:00", "wine", "Rioja", "250", "13.5", "Dinner with friends at Marta's", ("social", "dinner"), in_meal=True),
    _row(2, "22:10", None, "spirits", "Whisky", "50", "40", "", ("relaxing",)),
    _row(3, "23:30", "00:40", "mixed", "Gin and tonic", "250", "6", "", (), next_day=True, kcal=160),
]
FAVORITES = [NS(pk=1, label="Red wine, 175 ml", url="/x/alcohol/add/?fav=1", detail="Wine · 175 ml · 13.5%"),
             NS(pk=2, label="Beer, 330 ml", url="/x/alcohol/add/?fav=2", detail="Beer or cider · 330 ml · 5%"),
             NS(pk=3, label="Whisky, 25 ml", url="/x/alcohol/add/?fav=3", detail="Spirits · 25 ml · 40%")]


def _day(date, state, rows=(), declared=None, energy=False):
    label = ("Today, " if date == TODAY else "") + date.strftime("%a %-d %b")
    return NS(date=date, label=label, is_today=date == TODAY, is_future=date > TODAY, state=state, mark="3f9a" if rows else "", declared_at=declared,
              totals=_totals(rows, energy))


class F:
    """Just enough of a bound field for the templates."""
    def __init__(self, value=None, choices=None, errors=(), queryset=None):
        self.value, self.errors = (lambda v=value: v), list(errors)
        self.field = NS(choices=choices or [], queryset=queryset or [])


def _form(errors=None, **values):
    errors = errors or {}
    v = dict(kind="", name="", amount=None, unit="ml", abv=None, date=TODAY, start_time=None, finish_time=None, finish_date=None,
             notes="", tags=[], energy_kcal=None, meal=None, form_key="0b6e…", revision=None) | values
    meals = [NS(pk=7, label="Dinner, Fri 9 Apr: Lentil stew"), NS(pk=8, label="Lunch, Fri 9 Apr: Soup and bread")]
    fields = {k: F(val, errors=errors.get(k, ())) for k, val in v.items()}
    fields["kind"].field.choices, fields["unit"].field.choices, fields["tags"].field.choices = KINDS, UNITS, TAGS
    fields["meal"].field.queryset = meals
    form = NS(**fields, errors=errors)
    if v["revision"] is None:
        form.revision = None
    else:
        form.form_key = None
    return form


def _calendar(year, month, states):
    weeks = []
    for w in calendar.Calendar().monthdatescalendar(year, month):
        row = []
        for d in w:
            st, n = states.get(d, ("not_recorded", 0))
            row.append(NS(num=d.day, state=st, n=n, today=d == TODAY, outside=d.month != month, future=d > TODAY, url=f"/x/alcohol/day/{d}/"))
        weeks.append(row)
    return weeks


def _states():
    s = {}
    pattern = {0: ("alcohol_free", 0), 1: ("alcohol_free", 0), 2: ("recorded", 1), 3: ("alcohol_free", 0), 4: ("recorded", 2), 5: ("recorded", 3), 6: None}
    for i in range(1, 32):
        try:
            d = dt.date(2027, 3, i)
        except ValueError:
            break
        p = pattern[d.weekday()]
        if p and not (12 <= i <= 16):
            s[d] = p
    for i in range(1, 10):
        d = dt.date(2027, 4, i)
        p = pattern[d.weekday()]
        if p:
            s[d] = p
    s[TODAY] = ("recorded", 2)
    return s


def _month_rows():
    rows = []
    for wine, spirit, beer in [(3, 1, 2), (2, 2, 1), (4, 0, 3), (2, 1, 2)]:
        rows += [_drink("wine", "175", "13.5")] * wine + [_drink("spirits", "25", "40")] * spirit + [_drink("beer", "330", "5")] * beer
    rows += [_drink("beer", None, "5"), _drink("other", "200", None)]
    t = Totals()
    for r in rows:
        t.add(r)
    return t.shown()


def _trend():
    vals = [9.1, 7.4, 11.2, 6.8, 8.3, None, 10.5, 7.9, 6.1, 9.6, 8.8, 4.2]
    unknown = [0, 1, 0, 0, 0, 0, 2, 0, 0, 1, 0, 0]
    top = 12
    start = TODAY - dt.timedelta(days=TODAY.weekday() + 7 * 11)
    rows = [NS(label=(start + dt.timedelta(weeks=i)).strftime("%-d %b"), value=v, pct=0 if v is None else round(v / top * 100), unknown=u)
            for i, (v, u) in enumerate(zip(vals, unknown, strict=True))]
    return NS(rows=rows)


def contexts():
    """name → context. Names are template paths, with #state for variants."""
    private = NS(ai=None, people=[], ai_url="/x/ai/consent/", notes_with=[])
    shared_ai = NS(ai="summary", people=[], ai_url="/x/ai/consent/", notes_with=[])
    shared_coach = NS(ai="summary", people=[NS(name="Dana Reyes", what="summary_notes", url="/x/my-coach/")], ai_url="/x/ai/consent/", notes_with=["Dana Reyes"])
    day_base = dict(prev_url="/x/alcohol/day/2027-04-08/", next_url=None, favorites=FAVORITES, energy=False, full=False, today=TODAY, privacy=private)
    back = "/x/alcohol/"
    c = {
        "project12/app/alcohol/day.html#not_recorded": dict(day_base, day=_day(TODAY, "not_recorded"), episodes=[]),
        "project12/app/alcohol/day.html#alcohol_free": dict(day_base, day=_day(TODAY, "alcohol_free", declared=dt.datetime(2027, 4, 9, 21, 4)), episodes=[]),
        "project12/app/alcohol/day.html#recorded": dict(day_base, day=_day(TODAY, "recorded", EPISODES_MORE), episodes=EPISODES_MORE, privacy=shared_ai),
        "project12/app/alcohol/day.html#shared_coach": dict(day_base, day=_day(TODAY, "recorded", EPISODES), episodes=EPISODES, privacy=shared_coach),
        "project12/app/alcohol/day.html#energy": dict(day_base, energy=True, day=_day(TODAY - dt.timedelta(days=1), "recorded", EPISODES_ENERGY, energy=True),
                                                     episodes=EPISODES_ENERGY, next_url="/x/alcohol/"),
        "project12/app/alcohol/day.html#past_empty": dict(day_base, day=_day(TODAY - dt.timedelta(days=6), "not_recorded"), episodes=[], next_url="/x/alcohol/day/2027-04-04/"),
        "project12/app/alcohol/episode.html#add": dict(form=_form(start_time=dt.time(22, 10)), episode=None, back=back, day_label="Today", favorites=FAVORITES, energy=False, today=TODAY, problem=None, privacy=private),
        "project12/app/alcohol/episode.html#filled": dict(form=_form(kind="wine", name="Rioja", amount="250", abv="13.5", start_time=dt.time(17, 40), finish_time=dt.time(19, 0),
                                                                   notes="Dinner with friends at Marta's", tags=["social", "dinner"]),
                                                       episode=None, back=back, day_label="Today", favorites=FAVORITES, energy=False, today=TODAY, problem=None, privacy=shared_coach),
        "project12/app/alcohol/episode.html#edit_energy": dict(form=_form(kind="mixed", name="Gin and tonic", amount="250", abv="6", start_time=dt.time(23, 30), finish_time=dt.time(0, 40),
                                                                        energy_kcal=160, revision=3), episode=NS(pk=3), back=back, day_label="Thu 8 Apr", favorites=[], energy=True, today=TODAY, problem=None),
        "project12/app/alcohol/episode.html#errors": dict(form=_form(errors={"kind": ["Choose a type."], "amount": ["Enter more than 0, or leave it empty if you don't know."],
                                                                            "start_time": ["That time hasn't happened yet."]}, amount="0", start_time=dt.time(23, 50)),
                                                       episode=None, back=back, day_label="Today", favorites=FAVORITES, energy=False, today=TODAY, problem=None),
        "project12/app/alcohol/episode.html#replace_free": dict(form=_form(kind="beer", amount="330", abv="5", date=TODAY - dt.timedelta(days=2), start_time=dt.time(19, 15)),
                                                             episode=None, back="/x/alcohol/day/2027-04-07/", day_label="Wed 7 Apr", favorites=[], energy=False, today=TODAY, problem="replace_free"),
        "project12/app/alcohol/episode.html#changed": dict(form=_form(kind="wine", name="Rioja", amount="250", abv="13.5", start_time=dt.time(17, 40), finish_time=dt.time(19, 0), revision=4),
                                                        episode=NS(pk=1), back=back, day_label="Today", favorites=[], energy=False, today=TODAY, problem="changed",
                                                        mine=[NS(label="Amount", value="350 ml"), NS(label="Finished", value="19:45")]),
        "project12/app/alcohol/episode.html#saved": dict(form=_form(kind="wine", name="Rioja", amount="250", abv="13.5", start_time=dt.time(17, 40)), episode=None, back=back,
                                                      day_label="Today", favorites=[], energy=False, today=TODAY, problem="saved"),
        "project12/app/alcohol/confirm_free.html": dict(day=_day(TODAY - dt.timedelta(days=1), "recorded", EPISODES), episodes=EPISODES, back="/x/alcohol/day/2027-04-08/"),
        "project12/app/alcohol/history.html#month": dict(by="month", back=back, kinds=KINDS, kind="", period=NS(date=TODAY, label="March 2027", prev_url="#", next_url="#", week_url="#", month_url="#"),
                                                      weeks=_calendar(2027, 3, _states()), counts=NS(recorded=13, alcohol_free=13, not_recorded=5), totals=_month_rows(), energy=False, trend=_trend()),
        "project12/app/alcohol/history.html#month_now": dict(by="month", back=back, kinds=KINDS, kind="", period=NS(date=TODAY, label="April 2027", prev_url="#", next_url=None, week_url="#", month_url="#"),
                                                          weeks=_calendar(2027, 4, _states()), counts=NS(recorded=4, alcohol_free=3, not_recorded=1), totals=_month_rows(), energy=False, trend=_trend()),
        "project12/app/alcohol/history.html#week": dict(by="week", back=back, kinds=KINDS, kind="wine", period=NS(date=TODAY, label="5–11 Apr 2027", prev_url="#", next_url=None, week_url="#", month_url="#"),
                                                     rows=[NS(label=(dt.date(2027, 4, 5) + dt.timedelta(days=i)).strftime("%a %-d %b"), state=s, n=n, today=i == 4, future=i > 4, url="#",
                                                              totals=NS(standard_drinks=v, episodes=n)) for i, (s, n, v) in enumerate([("alcohol_free", 0, None), ("alcohol_free", 0, None), ("recorded", 1, Decimal("1.9")), ("not_recorded", 0, None), ("recorded", 2, Decimal("1.9")), ("not_recorded", 0, None), ("not_recorded", 0, None)])],
                                                     counts=NS(recorded=2, alcohol_free=2, not_recorded=1), totals=_totals([EPISODES[0], EPISODES[0]]), energy=False, trend=_trend()),
        "project12/app/alcohol/settings.html": dict(back=back, ai_offered=True, reminder=False, unit="ml", favorites=FAVORITES, full=False, counts=NS(episodes=58, free_days=41), ai_on=False),
        "project12/app/alcohol/favorite.html": dict(form=_form(kind="wine", name="Red wine", amount="175", abv="13.5"), favorite=NS(pk=1), energy=True),
    }
    return c
