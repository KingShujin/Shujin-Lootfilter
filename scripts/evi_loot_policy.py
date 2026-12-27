"""Category and rarity policy shared by filter, settings, and item tooltips."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from fractions import Fraction
import re

from evi_drop_families import basic_currency_names

CURRENCY = "Currency"
LOOT = "Loot"
GEAR = "Gear"
CATEGORIES = (CURRENCY, LOOT, GEAR)


@dataclass(frozen=True)
class Rarity:
    name: str
    color: str
    text: str
    border: str
    background: str
    sound: int

    @property
    def hex(self):
        return rgb_hex(self.text)


# Market ranks describe value. Quest items have their own color.
RARITIES = (
    Rarity("Common", "White", "255 255 255", "170 182 200", "23 29 40", 0),
    Rarity("Rare", "Blue", "79 171 255", "0 112 221", "10 21 42", 2),
    Rarity("Epic", "Purple", "208 127 255", "163 53 238", "33 13 51", 3),
    Rarity("Legendary", "Orange", "255 158 46", "255 128 0", "46 22 8", 6),
    Rarity("Exceptional", "Red", "255 101 112", "255 38 59", "52 9 18", 6),
)
QUEST_STYLE = Rarity("Quest", "Green", "110 255 75", "30 255 0", "11 40 13", 0)
QUEST_CLASSES = ("Quest Items", "Instance Local Items")
QUEST_ITEM_KINDS = {kind.casefold() for kind in (*QUEST_CLASSES, "Quest Item")}

# PoE's actual item rarity is independent of the market rank.
NATIVE_RARITY_BORDERS = {
    "Normal": "242 245 255",
    "Magic": "48 174 255",
    "Rare": "255 238 30",
    "Unique": "255 133 48",
}

NATIVE_GROUND_BACKGROUNDS = {
    "Normal": "19 26 40",
    "Magic": "8 27 63",
    "Rare": "48 36 5",
    "Unique": "52 21 9",
}


def rgb_hex(color):
    return "#" + "".join(f"{int(channel):02x}" for channel in color.split())


GENERAL_FLOORS = ("0c", "1d", "10d", "50d", "100d")
THRESHOLDS = {
    CURRENCY: ("0c", "5c", "0.5d", "1d", "10d"),
    LOOT: GENERAL_FLOORS,
    GEAR: GENERAL_FLOORS,
}
WAYSTONE_TIER = 15
WAYSTONE_BASE = f"Waystone (Tier {WAYSTONE_TIER})"


VALUE_AGE = timedelta(hours=2)
MAX_FILTER_STACK = 2_147_483_647


def money_threshold(raw):
    """Canonical positive Chaos/Divine amount. A blank unit means Chaos."""
    if not isinstance(raw, str) or len(raw) > 40:
        raise ValueError("Enter a positive value such as 5c or 0.5 div.")
    match = re.fullmatch(r"([0-9]+(?:\.[0-9]{1,8})?|\.[0-9]{1,8})\s*(c|chaos|d|div|divine)?",
                         raw.strip().casefold())
    if not match:
        raise ValueError("Enter a positive value such as 5c or 0.5 div.")
    amount = Decimal(match[1])
    if not 0 < amount <= 100_000_000:
        raise ValueError("Enter a value greater than zero and at most 100 million.")
    unit = "d" if (match[2] or "").startswith("d") else "c"
    return format(amount.normalize(), "f") + unit


def chaos_threshold(threshold, divine):
    if threshold.endswith("d") and not divine:
        return None
    return Decimal(threshold[:-1]) * (divine if threshold.endswith("d") else 1)


def pickup_threshold(raw):
    """Normalize a global pickup floor. An empty value keeps the regular filter policy."""
    if raw == "":
        return ""
    if isinstance(raw, str):
        raw = raw.strip().casefold()
        if not raw:
            return ""
        if match := re.fullmatch(r"(.+?)\s*(?:ex|exalt|exalts|exalted orb)", raw):
            number = match[1].strip()
            if re.fullmatch(r"[0-9.]+", number):
                return money_threshold(number)[:-1] + "ex"
    return money_threshold(raw)


def pickup_floor_chaos(threshold, prices):
    """Resolve the configured floor using the same snapshot as the drop quotes."""
    if threshold.endswith("ex"):
        currency, amount = "Exalted Orb", threshold[:-2]
    elif threshold.endswith("d"):
        currency, amount = "Divine Orb", threshold[:-1]
    else:
        currency, amount = "Chaos Orb", threshold[:-1]
    try:
        rate = Decimal(1) if currency == "Chaos Orb" else Decimal(prices.get(currency, 0))
        if rate.is_finite() and rate > 0:
            return Decimal(amount) * rate
    except (InvalidOperation, TypeError, ValueError):
        pass
    return None


def priced_pickup_rules(rules, prices):
    """Use the all-drop floor for each market pricing path when enabled."""
    threshold = rules.get("pickup_floor")
    if not threshold:
        return rules
    value = pickup_floor_chaos(threshold, prices)
    if value is None:
        raise ValueError("Waiting for the exchange rate for the minimum pickup value.")
    return {**rules, "resale_floor": str(value), "unique_floor": str(value), "minimum_market_rank": 0}


def rarity_thresholds(rules, divine=None):
    """Validate persisted tier edits. Common has no minimum."""
    custom = rules.get("rarity_thresholds", {})
    if not isinstance(custom, dict):
        raise ValueError("Rarity thresholds must be an object.")
    result = {}
    for category, values in custom.items():
        if category not in THRESHOLDS or not isinstance(values, list) or len(values) != 4:
            raise ValueError("Set four rarity thresholds for each edited category.")
        thresholds = [money_threshold(value) for value in values]
        last = {}
        for value in thresholds:
            unit, number = value[-1], Decimal(value[:-1])
            if number <= last.get(unit, Decimal(0)):
                raise ValueError(f"{category} thresholds in the same unit must increase with rarity.")
            last[unit] = number
        if thresholds != list(THRESHOLDS[category][1:]):
            if divine:
                values_in_chaos = [chaos_threshold(threshold, divine) for threshold in thresholds]
                if any(left >= right for left, right in zip(values_in_chaos, values_in_chaos[1:])):
                    raise ValueError(f"{category} thresholds must rise with rarity at the saved Divine rate.")
            result[category] = thresholds
    return result


def tier_floors(category, divine, rules=None):
    custom = (rules or {}).get("rarity_thresholds", {}).get(category)
    thresholds = ("0c", *custom) if custom else THRESHOLDS[category]
    for index in range(len(thresholds) - 1, -1, -1):
        if (value := chaos_threshold(thresholds[index], divine)) is not None:
            yield index, value


def tier_index(category, value, divine, rules=None):
    if value is None:
        return 0
    return next((index for index, floor in tier_floors(category, divine, rules) if value >= floor), 0)


def fresh_value_snapshot(snapshot, now, rules, game):
    if game == "PoE 1" and snapshot.get("league_request", "") != rules.get("poe1_league", ""):
        return False
    try:
        age = now - datetime.fromisoformat(snapshot.get("updated", ""))
        return timedelta(0) <= age < VALUE_AGE
    except (ValueError, TypeError):
        return False


def item_value_gate(key, threshold, snapshot, now, rules, game):
    """Return quantity, unit Chaos value, Divine rate and market category, or None."""
    if not fresh_value_snapshot(snapshot, now, rules, game):
        return None
    try:
        prices = snapshot.get("raw_prices", snapshot.get("prices", {}))
        volumes = snapshot.get("volumes", {})
        if key.startswith("gem:"):
            name, level = key[4:].rsplit(":", 1)
            raw = next((price for base, rank, price in snapshot.get("item_prices", ())
                        if base == name and rank == int(level)), None)
            volume = snapshot.get("gem_volumes", {}).get(f"{name}:{level}")
        else:
            name, raw, volume = key, prices.get(key), volumes.get(key)
        if raw is None or not exchange_rankable(name, volume, rules["volume"]):
            return None
        unit = Decimal(raw)
        divine = Decimal(prices.get("Divine Orb") or 0)
        if not unit.is_finite() or unit <= 0 or not divine.is_finite() or divine < 0:
            return None
        target = chaos_threshold(threshold, divine)
        if target is None:
            return None
        ratio = Fraction(target) / Fraction(unit)
        minimum = max(1, -(-ratio.numerator // ratio.denominator))
        if minimum <= MAX_FILTER_STACK:
            return minimum, unit, divine, CURRENCY if key in basic_currency_names(snapshot) else LOOT
    except (InvalidOperation, ArithmeticError, ValueError, TypeError, KeyError):
        return None
    return None


def exchange_rankable(name, volume, minimum):
    return name in ("Chaos Orb", "Divine Orb") or (
        volume is not None and Decimal(volume) >= max(Decimal(1), Decimal(minimum))
    )


def item_category(item, snapshot):
    # The snapshot resolved actual exchange groups. Native Stackable Currency also
    # contains league materials, so category membership takes precedence.
    base = item.base
    if base in basic_currency_names(snapshot):
        return CURRENCY
    kind = item.item_class.casefold()
    if (base in snapshot.get("loot_names", ()) or item.is_gem or item.waystone_tier
            or any(word in kind for word in ("omen", "waystone", "tablet", "fragment", "logbook",
                                              "rune", "soul core", "relic", "idol", "essence"))):
        return LOOT
    if "currency" in kind or item.rarity == "Currency":
        return CURRENCY
    return GEAR


def waystone_quote(snapshot, now):
    row = snapshot.get("waystone_quote", {})
    try:
        age = now - datetime.fromisoformat(row["updated"])
        value = Decimal(row["ask"])
        if timedelta(0) <= age < timedelta(hours=2) and row["sellers"] >= 5 and value.is_finite() and value > 0:
            return value, row["sellers"]
    except (KeyError, TypeError, ValueError, InvalidOperation):
        pass
    return None
