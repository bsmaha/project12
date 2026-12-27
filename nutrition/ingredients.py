"""Reading ingredient lines ("400 g chickpeas", "1/2 tsp salt, fine") and adding them up for the shopping list.

Amounts are exact fractions. Only units with a fixed, universal ratio are converted (g to kg, ml to l, tsp to tbsp, oz to
lb). Everything else, such as cups, cans or a line without an amount, only adds to the same unit, never by a guess."""
import re
from dataclasses import dataclass
from fractions import Fraction

# unit as written -> (group it adds up in, how many of the group's base unit it is)
UNITS = {}
for _group, _ratio, _names in [
    ("g", 1, "g gram grams gr"), ("g", 1000, "kg kilo kilos kilogram kilograms"),
    ("ml", 1, "ml millilitre millilitres milliliter milliliters"), ("ml", 10, "cl"), ("ml", 100, "dl"),
    ("ml", 1000, "l litre litres liter liters"),
    ("tsp", 1, "tsp teaspoon teaspoons"), ("tsp", 3, "tbsp tablespoon tablespoons"),
    ("oz", 1, "oz ounce ounces"), ("oz", 16, "lb lbs pound pounds"),
    ("cup", 1, "cup cups"), ("can", 1, "can cans tin tins"), ("jar", 1, "jar jars"), ("bottle", 1, "bottle bottles"),
    ("pack", 1, "pack packs packet packets package packages"), ("clove", 1, "clove cloves"), ("slice", 1, "slice slices"),
    ("bunch", 1, "bunch bunches"), ("handful", 1, "handful handfuls"), ("pinch", 1, "pinch pinches"),
    ("piece", 1, "piece pieces pc pcs"),
]:
    for _name in _names.split():
        UNITS[_name] = (_group, _ratio)
PLURAL = {"bunch": "bunches", "pinch": "pinches"}
COUNT = ""  # "2 eggs": an amount without a unit
NO_AMOUNT = "none"  # "salt": nothing to add up

VULGAR = {"½": "1/2", "⅓": "1/3", "⅔": "2/3", "¼": "1/4", "¾": "3/4", "⅛": "1/8", "⅜": "3/8", "⅝": "5/8", "⅞": "7/8", "⅕": "1/5"}
AMOUNT = re.compile(r"(?P<whole>\d{1,6})\s+(?P<n1>\d{1,3})\s*/\s*(?P<d1>\d{1,3})(?![\d/])"
                    r"|(?P<n2>\d{1,3})\s*/\s*(?P<d2>\d{1,3})(?![\d/])"
                    r"|(?P<dec>\d{1,6}(?:[.,]\d{1,3})?)(?![\d.,/])", re.ASCII)


@dataclass(frozen=True)
class Line:
    name: str
    amount: Fraction | None  # in the group's base unit
    group: str

    @property
    def key(self):
        return name_key(self.name)


def _amount(text):
    """(amount, rest of the line), or (None, text) when it doesn't start with one plain amount. A range like "2-3" isn't one."""
    m = AMOUNT.match(text)
    if not m or re.match(r"\s*[-–—%]|\s+to\s+\d", text[m.end():]):
        return None, text
    try:
        if m["dec"]:
            value = Fraction(m["dec"].replace(",", "."))
        elif m["n2"]:
            value = Fraction(int(m["n2"]), int(m["d2"]))
        else:
            value = int(m["whole"]) + Fraction(int(m["n1"]), int(m["d1"]))
    except ZeroDivisionError:
        return None, text
    return (value, text[m.end():]) if value > 0 else (None, text)


def parse_line(text):
    """One line as a Line, or None when it is empty. What comes after a comma is preparation and isn't shopped for."""
    text = " ".join(text.split()).lstrip("-*•· ")
    for sign, plain in VULGAR.items():
        text = text.replace(sign, f" {plain}")
    text = text.strip()
    if not text:
        return None
    value, rest = _amount(text)
    if value is None:
        return Line(_name(text), None, NO_AMOUNT)
    rest = rest.strip()
    word, _, after = rest.partition(" ")
    unit = UNITS.get(word.lower().rstrip("."))
    after = re.sub(r"^of\s+", "", after.strip(), flags=re.I)
    if unit and _name(after):
        return Line(_name(after), value * unit[1], unit[0])
    if not _name(rest):
        return Line(_name(text), None, NO_AMOUNT)
    return Line(_name(rest), value, COUNT)


def parse(text):
    return [line for line in map(parse_line, text.splitlines()) if line and line.name]


def _name(text):
    return re.sub(r"\s*\([^)]*\)", "", text).split(",")[0].strip(" .;:")[:80]


def _singular(word):
    if len(word) > 3:
        if word.endswith("ies"):
            return word[:-3] + "y"
        if word.endswith("oes"):
            return word[:-2]
        if word.endswith("s") and not word.endswith("ss"):
            return word[:-1]
    return word


def name_key(name):
    """What makes two ingredients the same: the name without case or a plural s. "Large eggs" and "eggs" stay apart."""
    return " ".join(_singular(w) for w in re.findall(r"[^\W_]+", name.casefold()))[:80]


def number(value):
    text = f"{float(value):.2f}".rstrip("0").rstrip(".")
    return text if text != "0" else "a little"


def show(amount, group):
    """An amount as it is read in a shop: 1500 g as "1.5 kg", 6 tsp as "2 tbsp", 2 cans, 3."""
    if amount is None or group == NO_AMOUNT:
        return ""
    amount = Fraction(amount)
    if group in ("g", "ml") and amount >= 1000:
        return f"{number(amount / 1000)} {'kg' if group == 'g' else 'l'}"
    if group == "tsp" and amount >= 3 and amount % 3 == 0:
        return f"{number(amount / 3)} tbsp"
    if group == "oz" and amount >= 16:
        return f"{number(amount / 16)} lb"
    if group == COUNT or group in ("g", "ml", "tsp", "oz"):
        return f"{number(amount)} {group}".strip()
    return f"{number(amount)} {group if amount <= 1 else PLURAL.get(group, group + 's')}"


# ---- where it is in the shop -----------------------------------------------------------------------------------------

CATEGORIES = [("produce", "Vegetables and fruit"), ("protein", "Meat, fish and tofu"), ("dairy", "Dairy and eggs"),
              ("dry", "Bread, grains and tins"), ("spice", "Herbs, spices and oils"), ("frozen", "Frozen"), ("drinks", "Drinks"),
              ("home", "Household"), ("other", "Other")]
CATEGORY_LABELS = dict(CATEGORIES)
# Only a first guess, which the member can change. The longest match wins, so "coconut milk" isn't dairy.
_GUESS = {
    "produce": "onion, shallot, garlic, tomato, potato, carrot, pepper, courgette, zucchini, aubergine, eggplant, cucumber, lettuce, salad, "
               "spinach, kale, cabbage, broccoli, cauliflower, celery, leek, mushroom, pumpkin, squash, beetroot, radish, ginger, avocado, "
               "apple, banana, orange, lemon, lime, pear, berry, blueberry, strawberry, raspberry, grape, mango, green bean, pea, sweetcorn",
    "protein": "chicken, beef, pork, lamb, turkey, mince, bacon, ham, sausage, fish, salmon, tuna steak, cod, trout, mackerel, prawn, "
               "shrimp, tofu, tempeh, seitan",
    "dairy": "milk, butter, cheese, cheddar, feta, mozzarella, parmesan, yogurt, yoghurt, cream, creme fraiche, kefir, skyr, quark, egg",
    "dry": "bread, roll, wrap, tortilla, pasta, spaghetti, noodle, rice, couscous, bulgur, quinoa, oat, flour, sugar, lentil, chickpea, "
           "bean, stock, chicken stock, beef stock, fish stock, coconut milk, tinned tomato, chopped tomato, passata, tomato paste, "
           "tomato puree, tuna, peanut butter, almond, walnut, cashew, peanut, nut, seed, raisin, honey, jam, cereal, cracker, yeast",
    "spice": "salt, black pepper, white pepper, cayenne pepper, chilli flake, oil, vinegar, soy sauce, mustard, cumin, paprika, turmeric, "
             "curry powder, cinnamon, oregano, thyme, rosemary, basil, parsley, coriander, dill, mint, bay leaf, nutmeg, garlic powder, "
             "onion powder, ground ginger",
    "frozen": "frozen, ice cream",
    "drinks": "water, juice, orange juice, apple juice, lemon juice, tea, coffee, oat milk, almond milk, soy milk",
    "home": "foil, baking paper, kitchen roll, napkin, washing up liquid, bin bag, sponge",
}
GUESS = sorted(((name_key(p), code) for code, words in _GUESS.items() for p in words.split(",")), key=lambda x: -len(x[0]))


def guess_category(key):
    padded = f" {key} "
    if " frozen " in padded:
        return "frozen"
    return next((code for phrase, code in GUESS if f" {phrase} " in padded), "other")


# ---- foods to avoid --------------------------------------------------------------------------------------------------

def mentions(text, avoid):
    """Which of the member's own avoid terms (one per line or comma) appear in the text. Matches inside words too, so it
    errs towards warning. It can't know what a product contains."""
    hay = " ".join(_singular(w) for w in re.findall(r"[^\W_]+", text.casefold()))
    terms = [t.strip() for t in re.split(r"[,;\n]", avoid) if t.strip()]
    return [t for t in dict.fromkeys(terms) if name_key(t) and name_key(t) in hay]
