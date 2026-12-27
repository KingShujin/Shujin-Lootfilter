"""Shared settings, stock calculations, and persistence for Evi Market Adaptive."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
from math import ceil
import hashlib
import json
import msvcrt
import os
import re
from pathlib import Path
import tempfile
import time

from evi_loot_policy import RARITIES, money_threshold, pickup_threshold, rarity_thresholds
from evi_drop_families import basic_currency_names, drop_visibility
from evi_native_filter import item_style, native_library


STATE_DIR = Path(os.environ["LOCALAPPDATA"]) / "EviMarketFilter"
SETTINGS_PATH = STATE_DIR / "currency-settings.json"
SNAPSHOT_PATH = STATE_DIR / "currency-prices.json"
REFRESH_STATUS_PATH = STATE_DIR / "filter-refresh-status.json"
FILTER_NAME = "Evi Market Adaptive.filter"
SHUJIN_FILTER_NAME = "Shujin.filter"
MANAGED_FILTER_NAMES = (FILTER_NAME, SHUJIN_FILTER_NAME)
SOURCE_LABELS = {
    "guild": "Guild stash",
    "personal": "Personal stash",
    "combined": "Guild + personal",
    "market": "Market only",
}
STOCK_MAX_AGE = timedelta(hours=24)
DEFAULT_BANK_RESERVE = 20
DEFAULT_SALE_CEILING = 10
EQUIPMENT_RARITIES = ("Normal", "Magic", "Rare", "Unique")
EQUIPMENT_SLOTS = {
    "weapons": ("Weapons", ("One Hand Axes", "Two Hand Axes", "One Hand Maces", "Two Hand Maces",
                           "One Hand Swords", "Two Hand Swords", "Bows", "Crossbows", "Claws",
                           "Daggers", "Flails", "Quarterstaves", "Spears", "Wands", "Staves",
                           "Sceptres", "Traps", "Talismans")),
    "shields": ("Shields", ("Tower Shields", "Crest Shields", "Bucklers", "Targes")),
    "foci": ("Foci", ("Foci",)),
    "quivers": ("Quivers", ("Quivers",)),
    "helmets": ("Helmets", ("Helmets",)),
    "body_armours": ("Body armour", ("Body Armours",)),
    "gloves": ("Gloves", ("Gloves",)),
    "boots": ("Boots", ("Boots",)),
    "rings": ("Rings", ("Rings",)),
    "amulets": ("Amulets", ("Amulets",)),
    "belts": ("Belts", ("Belts",)),
    "charms": ("Charms", ("Charms",)),
    "life_flasks": ("Life flasks", ("Life Flasks",)),
    "mana_flasks": ("Mana flasks", ("Mana Flasks",)),
    "jewels": ("Jewels", ("Jewels",)),
}
POE1_SLOTS = {
    **{slot: EQUIPMENT_SLOTS[slot] for slot in
       ("weapons", "shields", "quivers", "helmets", "body_armours", "gloves", "boots", "rings",
        "amulets", "belts", "life_flasks", "mana_flasks", "jewels")},
    "weapons": ("Weapons", ("One Hand Axes", "Two Hand Axes", "One Hand Maces", "Two Hand Maces",
                            "One Hand Swords", "Two Hand Swords", "Thrusting One Hand Swords", "Bows", "Claws",
                            "Daggers", "Rune Daggers", "Staves", "Warstaves", "Wands", "Sceptres", "Fishing Rods")),
    "shields": ("Shields", ("Shields",)),
    "utility_flasks": ("Utility flasks", ("Utility Flasks", "Hybrid Flasks")),
    "jewels": ("Jewels", ("Jewels", "Abyss Jewels")),
    "tinctures": ("Tinctures", ("Tinctures",)),
}
EQUIPMENT_SLOT_KEYS = EQUIPMENT_SLOTS.keys() | POE1_SLOTS.keys()
DEFAULT_RULES = {
    "volume": "1", "smoothing": 25, "unique_listings": 10, "resale_floor": "5",
    "unique_floor": "5",

}


def atomic_write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
    try:
        temporary.write_bytes(content.encode("utf-8"))
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def filter_publish_lock(path=None, *, timeout=5):
    path = path or STATE_DIR / "filter-publish.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        deadline = time.monotonic() + timeout
        while True:
            try:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("Another filter update is publishing. Try again.") from None
                time.sleep(0.05)
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def read_settings(path=SETTINGS_PATH):
    if not path.exists():
        return {"profiles": {}}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data.get("profiles"), dict):
        raise ValueError("Currency settings are invalid")
    return data


APPEARANCE_DEFAULTS = {"font_delta": 0, "alert_volume": 100, "icons": True, "beams": True, "native_borders": True}
MARKET_RULE_FIELDS = (
    ("resale_floor", "Resale value per stack (Chaos)", 1, 1_000_000),
    ("volume", "Exchange volume (Chaos per hour)", 1, 1_000_000),
    ("unique_listings", "Listings per unique variant", 5, 10_000),
    ("unique_floor", "Ordinary unique value (Chaos)", 1, 1_000_000),
)


def rarity_visibility(rules):
    raw = rules.get("rarity_visibility", {})
    return {rarity: raw[rarity] for rarity in EQUIPMENT_RARITIES
            if isinstance(raw, dict) and raw.get(rarity) in ("show", "hide")}


def appearance(rules):
    raw = rules.get("appearance", {})
    if not isinstance(raw, dict):
        return APPEARANCE_DEFAULTS.copy()
    result = APPEARANCE_DEFAULTS.copy()
    for key in ("icons", "beams", "native_borders"):
        if type(raw.get(key)) is bool:
            result[key] = raw[key]
    for key, low, high in (("font_delta", -10, 10), ("alert_volume", 0, 100)):
        if type(raw.get(key)) is int and low <= raw[key] <= high:
            result[key] = raw[key]
    return result


def minimum_market_rank(rules):
    rank = rules.get("minimum_market_rank", 0)
    if type(rank) is not int or not 0 <= rank < len(RARITIES):
        raise ValueError("Choose a valid minimum market rarity.")
    return rank


def equipment_visibility(rules):
    """Missing slots use automatic rules. An empty list explicitly hides that slot."""
    raw = rules.get("equipment_visibility", {})
    if not isinstance(raw, dict):
        return {}
    return {
        slot: [rarity for rarity in EQUIPMENT_RARITIES if rarity in selected]
        for slot, selected in raw.items()
        if slot in EQUIPMENT_SLOT_KEYS and isinstance(selected, list)
        and all(rarity in EQUIPMENT_RARITIES for rarity in selected)
    }


ITEM_VISIBILITY_MODES = {
    "show": "Always show", "hide": "Hide", "never": "Hide all stacks",
    "stack": "Minimum stack", "value": "Minimum value",
}


def migrate_drop_rules(rules, snapshot):
    """Move legacy drop controls to the individual rules that own them now."""
    rules = migrate_currency_rules(rules, snapshot)
    families = rules.get("drop_visibility")
    if not isinstance(families, dict) or "gold" not in families:
        return rules
    families = drop_visibility(rules)
    gold = families.pop("gold")
    items = item_visibility(rules)
    if "item_visibility" in rules and items != rules["item_visibility"]:
        raise ValueError("Invalid individual-item conditions.")
    item = items.get("Gold", {})
    if item.get("mode", "auto") == "auto":
        items["Gold"] = {**item, **gold}
    return {**rules, "drop_visibility": families, "item_visibility": items}


def migrate_currency_rules(rules, snapshot):
    """Convert the retired currency policy to individual item rules."""
    if "currency_allowlist" not in rules:
        return rules
    remaining = dict(rules)
    legacy = remaining.pop("currency_allowlist")
    if not isinstance(legacy, list) or len(legacy) > 150 or any(
            not item_filter_identity(name) or ":" in name for name in legacy):
        raise ValueError("Invalid currency names in legacy settings.")
    if "item_visibility" in remaining and item_visibility(remaining) != remaining["item_visibility"]:
        raise ValueError("Invalid individual-item conditions.")
    overrides = item_visibility(remaining)
    names = {name.casefold(): name for name in legacy}
    for name in basic_currency_names(snapshot):
        if item_filter_identity(name):
            names[name.casefold()] = name
    allowed = {name.casefold() for name in legacy}
    for identity in list(overrides):
        if identity.casefold() in names and identity != names[identity.casefold()]:
            overrides[names[identity.casefold()]] = overrides.pop(identity)
    for folded, name in names.items():
        # The old policy won before conditions. Keep any independently saved appearance.
        style = overrides.get(name, {}).get("style")
        overrides[name] = {"mode": "show" if folded in allowed else "never"}
        if style:
            overrides[name]["style"] = style
    remaining["item_visibility"] = overrides
    return remaining


def equipment_bases(rules):
    """Return exact allowed bases by slot, upgrading belt-only settings in memory."""
    if "equipment_bases" in rules:
        raw = rules["equipment_bases"]
    else:
        raw = {"belts": rules.get("belt_bases", [])}
    if not isinstance(raw, dict):
        raise ValueError("Equipment base settings must be an object.")
    selected = {}
    for slot, names in raw.items():
        if slot not in EQUIPMENT_SLOT_KEYS:
            raise ValueError(f"Unknown equipment slot: {slot}")
        if not isinstance(names, list) or len(names) > 100:
            raise ValueError(f"Enter up to 100 exact base types for {slot}.")
        bases = {}
        for name in names:
            if (not isinstance(name, str) or len(name) > 100 or not name.strip() or
                    not name.isprintable() or any(char in name for char in '"\\')):
                raise ValueError(f"Enter valid base types for {slot}, separated by commas.")
            name = name.strip()
            bases.setdefault(name.casefold(), name)
        if bases:
            selected[slot] = list(bases.values())
    return selected


def item_filter_identity(key):
    """Return the exact base and optional qualifier corresponding to a market row."""
    if not isinstance(key, str) or not key or len(key) > 220 or any(
            ord(char) < 32 or char in '"\\' for char in key):
        return None
    gem = re.fullmatch(r"gem:(Uncut (?:Skill|Spirit|Support) Gem):([1-9][0-9]?)", key)
    if gem:
        return gem[1], f"GemLevel {gem[2]}"
    if key == "waystone:15":
        return "Waystone (Tier 15)", "WaystoneTier 15"
    for kind, rarity in (("unique:", "Unique"), ("base:", "Normal")):
        if key.startswith(kind):
            base = key[len(kind):].strip()
            return (base, f"Rarity {rarity}") if base else None
    if key.startswith(("loot:", "gear:")):
        match = re.fullmatch(r"(?:loot|gear):(.+) \((Normal|Magic|Rare|Unique)\)", key)
        return (match[1], f"Rarity {match[2]}") if match else None
    return (key, None) if ":" not in key and key == key.strip() else None


def item_visibility(rules):
    overrides = rules.get("item_visibility", {})
    if not isinstance(overrides, dict):
        return {}
    result = {}
    for key, rule in overrides.items():
        if not item_filter_identity(key) or not isinstance(rule, dict):
            continue
        mode = rule.get("mode")
        if mode not in (*ITEM_VISIBILITY_MODES, "auto"):
            continue
        normalized = {"mode": mode}
        for name, maximum in (("ilvl", 100), ("quality", 100), ("sockets", 6), ("minimum", 100_000_000)):
            if name not in rule:
                continue
            value = rule[name]
            minimum = 0 if key == "Gold" and name == "minimum" else 1
            if type(value) is not int or not minimum <= value <= maximum:
                break
            normalized[name] = value
        else:
            if mode == "stack" and "minimum" not in normalized:
                continue
            if mode == "value":
                try:
                    normalized["value"] = money_threshold(rule.get("value"))
                except ValueError:
                    continue
            if type(rule.get("corrupted")) is bool:
                normalized["corrupted"] = rule["corrupted"]
            try:
                style = item_style(rule.get("style", {}))
            except ValueError:
                continue
            if style:
                normalized["style"] = style
            if mode != "auto" or style:
                result[key] = normalized
    return result


def profile_for(settings, league, snapshot=None):
    profile = settings["profiles"].get(league, {})
    return {"source": profile.get("source", "guild"), "floor": profile.get("floor", "1"),
            "bank_reserve": profile.get("bank_reserve", DEFAULT_BANK_RESERVE),
            "sale_ceiling": profile.get("sale_ceiling", DEFAULT_SALE_CEILING),
            "items": profile.get("items", {}),
            "rules": migrate_drop_rules({**DEFAULT_RULES, **profile.get("rules", {})}, snapshot or {})}


def normalize_filter_rules(rules, snapshot=None):
    if not isinstance(rules, dict):
        raise ValueError("Filter rules must be an object.")
    rules = migrate_drop_rules(rules, snapshot or {})
    parsed = {"smoothing": bounded_integer(str(rules.get("smoothing", DEFAULT_RULES["smoothing"])), 0, 100)}
    for key, _, low, high in MARKET_RULE_FIELDS:
        value = str(rules.get(key, DEFAULT_RULES[key])).strip()
        parsed[key] = (bounded_integer(value, low, high) if key == "unique_listings"
                       else str(bounded_decimal(value, low, high)))
    for key, validate in (
        ("equipment_visibility", equipment_visibility), ("rarity_visibility", rarity_visibility),
        ("item_visibility", item_visibility),
    ):
        if key in rules:
            value = validate(rules)
            raw = rules[key]
            if not isinstance(raw, dict) or len(value) != len(raw):
                raise ValueError(f"Invalid {key.replace('_', ' ')} rules.")
            if key == "item_visibility" and value != raw:
                raise ValueError("Invalid individual-item conditions.")
            if value:
                parsed[key] = value
    if bases := equipment_bases(rules):
        parsed["equipment_bases"] = bases
    if floor := pickup_threshold(rules.get("pickup_floor", "")):
        parsed["pickup_floor"] = floor
    if rank := minimum_market_rank(rules):
        parsed["minimum_market_rank"] = rank
    if tiers := rarity_thresholds(rules):
        parsed["rarity_thresholds"] = tiers
    if drops := drop_visibility(rules):
        parsed["drop_visibility"] = drops
    style = appearance(rules)
    if "appearance" in rules and (not isinstance(rules["appearance"], dict)
            or any(style.get(key) != val for key, val in rules["appearance"].items())):
        raise ValueError("Invalid filter appearance settings.")
    if style != APPEARANCE_DEFAULTS:
        parsed["appearance"] = style
    league = rules.get("poe1_league", "")
    if not isinstance(league, str) or len(league) > 100 or (league and not league.isprintable()):
        raise ValueError("Enter a valid PoE 1 economy league name.")
    if league.strip():
        parsed["poe1_league"] = league.strip()
    library, selected, mode = native_library(rules)
    if library:
        parsed.update(native_filters=library, native_active=selected, native_mode=mode)
    return {**DEFAULT_RULES, **parsed}


def revision(profile):
    encoded = json.dumps(profile, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:16]


def bounded_decimal(text, minimum, maximum):
    value = Decimal(text)
    if not value.is_finite() or not Decimal(minimum) <= value <= Decimal(maximum):
        raise ValueError(f"Enter a value from {minimum} to {maximum}")
    return value


def bounded_integer(text, minimum=0, maximum=100_000_000):
    if not str(text).isascii() or not str(text).isdecimal():
        raise ValueError("Enter a whole number")
    value = int(text)
    if not minimum <= value <= maximum:
        raise ValueError(f"Enter a whole number from {minimum} to {maximum}")
    return value


def lot_for(chaos_value, unit_price):
    return ceil(Fraction(chaos_value) / Fraction(unit_price))


def pickup_policy(profile, name, market_price, now, *, core_currency=False):
    """Return unit price, normal pickup minimum, actual pickup minimum, and usable stock."""
    item = profile["items"].get(name, {})
    rate = item.get("units_per_chaos")
    price = Fraction(1) / Fraction(Decimal(rate)) if rate else Fraction(market_price)
    floor = Decimal(profile["floor"])
    manual_minimum = item.get("min_stack", 1)
    market_lot = lot_for(floor, price)
    standalone = max(manual_minimum, market_lot)
    if core_currency and lot_for(Decimal(1), price) > profile["sale_ceiling"]:
        standalone = None

    source = profile["source"]
    if source == "market":
        return price, standalone, standalone, None

    sources = ("guild", "personal") if source == "combined" else (source,)
    stock = 0
    for key in sources:
        count = item.get(key)
        checked = item.get(f"{key}_checked")
        if count is None or not checked or not timedelta(0) <= now - datetime.fromisoformat(
            checked
        ) <= STOCK_MAX_AGE:
            return price, standalone, standalone, None
        stock += count

    reserve = item.get("reserve", profile["bank_reserve"] if core_currency else 0)
    if core_currency and stock < reserve:
        return price, standalone, manual_minimum, stock
    if standalone is None or not item.get("finish_lot"):
        return price, standalone, standalone, stock
    surplus = max(0, stock - reserve)
    remaining = market_lot - surplus % market_lot
    return price, standalone, max(manual_minimum, remaining), stock


def utc_now():
    return datetime.now(timezone.utc).replace(microsecond=0)
