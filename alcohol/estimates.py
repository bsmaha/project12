"""Estimates from what the member entered, in decimals. An amount or strength they left out makes the drink unknown, never zero.

- Pure alcohol in grams = millilitres x ABV / 100 x 0.789, the density of ethanol in g/ml at 20 °C.
- A US standard drink has 14 g of pure alcohol (NIAAA, https://www.niaaa.nih.gov/alcohols-effects-health/what-standard-drink).
  Other countries use other sizes, so it is always called a US standard drink.
- Energy of the alcohol alone = 7 kcal per gram (Regulation (EU) No 1169/2011, Annex XIV). Sugar and mixers aren't in it."""
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

ML = {"ml": Decimal(1), "fl_oz": Decimal("29.5735295625")}
DENSITY = Decimal("0.789")
GRAMS_PER_DRINK = Decimal(14)
KCAL_PER_GRAM = Decimal(7)


def volume_ml(d):
    return None if d.amount is None else d.amount * ML[d.unit]


def grams(d):
    """Pure alcohol, unrounded. A strength of 0 is known to be none, whatever the amount."""
    if d.abv == 0:
        return Decimal(0)
    ml = volume_ml(d)
    return None if ml is None or d.abv is None else ml * d.abv / 100 * DENSITY


def tenths(value):
    """For showing. Totals are added up before rounding."""
    return None if value is None else value.quantize(Decimal("0.1"), ROUND_HALF_UP)


def whole(value):
    return None if value is None else int(value.quantize(Decimal(1), ROUND_HALF_UP))


@dataclass
class Totals:
    """Sums of what is known, with how many episodes each sum leaves out."""

    episodes: int = 0
    ml: Decimal = field(default_factory=Decimal)
    amount_unknown: int = 0
    grams: Decimal = field(default_factory=Decimal)
    alcohol_unknown: int = 0
    # Energy, each episode in exactly one of these. Added up only where nutrition is on (services.with_energy).
    kcal_entered: int = 0  # whole drinks, typed in by the member
    kcal_alcohol: Decimal = field(default_factory=Decimal)  # an estimate of the alcohol alone
    in_meals: int = 0  # already counted in a meal
    energy_unknown: int = 0

    def add(self, e, in_meal=False):
        ml, g = volume_ml(e), grams(e)
        self.episodes += 1
        self.ml += ml or 0
        self.amount_unknown += ml is None
        self.grams += g or 0
        self.alcohol_unknown += g is None
        if in_meal:
            self.in_meals += 1
        elif e.energy_kcal is not None:
            self.kcal_entered += e.energy_kcal
        elif g is not None:
            self.kcal_alcohol += g * KCAL_PER_GRAM
        else:
            self.energy_unknown += 1

    @property
    def drinks(self):
        """US standard drinks."""
        return self.grams / GRAMS_PER_DRINK

    def shown(self, energy=False):
        """Rounded, for a page or an answer. A sum of which nothing is known is None and not 0."""
        known = self.episodes > self.alcohol_unknown or not self.episodes
        out = {"episodes": self.episodes,
               "volume_ml": whole(self.ml) if self.episodes > self.amount_unknown or not self.episodes else None, "amount_unknown": self.amount_unknown,
               "alcohol_g": tenths(self.grams) if known else None, "standard_drinks": tenths(self.drinks) if known else None,
               "alcohol_unknown": self.alcohol_unknown}
        if energy:
            counted = self.episodes - self.in_meals - self.energy_unknown
            out |= {"kcal_entered": self.kcal_entered, "kcal_alcohol_only": whole(self.kcal_alcohol),
                    "kcal": self.kcal_entered + whole(self.kcal_alcohol) if counted or not self.episodes else None,
                    "in_meals": self.in_meals, "energy_unknown": self.energy_unknown}
        return out
