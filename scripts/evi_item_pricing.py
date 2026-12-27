"""PoE 2 native item text and explicit, read-only market lookups."""

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
import re
from statistics import median
import subprocess
import time
from urllib.parse import quote, urlencode

from evi_loot_policy import QUEST_ITEM_KINDS, WAYSTONE_TIER, exchange_rankable, waystone_quote
from evi_market_http import MarketRateLimited, request_json
from market_currency_settings import STATE_DIR, atomic_write


TRADE_ROOT = "https://www.pathofexile.com"
STATS_CACHE = STATE_DIR / "trade2-stats.json"
ITEMS_CACHE = STATE_DIR / "trade2-items.json"
MAX_ITEM_TEXT = 32768
NUMBER = re.compile(r"[+-]?[0-9]+(?:\.[0-9]+)?")
ROLL_RANGE = re.compile(r"(?<=\d)\([+-]?\d+(?:\.\d+)?\s*[-–—]\s*[+-]?\d+(?:\.\d+)?\)")
MARKER = re.compile(r"\s*\((implicit|fractured|crafted|desecrated|enchant|rune|sanctum)\)$", re.I)
GAME_LINK = re.compile(r"\[[^\]|]+\|([^\]]+)\]")
CUT = re.compile(r"^Uncut (Skill|Spirit|Support) Gem$", re.I)
WAYSTONE = re.compile(r"^Waystone \(Tier (\d+)\)$", re.I)
UNIDENTIFIED_TIER = re.compile(r"Unidentified(?: Item)? \(Tier (\d+)\)", re.I)
TRADE_RARITIES = {"Normal", "Magic", "Rare", "Unique"}
NONMARKET_CLASSES = QUEST_ITEM_KINDS | {"gold"}
TradeRateLimited = MarketRateLimited


@dataclass(frozen=True)
class Item:
    item_class: str
    rarity: str
    name: str
    base: str
    count: int = 1
    level: int = 0
    item_level: int = 0
    quality: int = 0
    sockets: int | None = None
    waystone_tier: int = 0
    unidentified_tier: int = 0
    unidentified: bool = False
    corrupted: bool = False
    mods: tuple = ()
    mirrored: bool = False
    bound: bool = False
    affixes: tuple = ()
    on_ground: bool = False
    visible_tooltip_only: bool = False

    @property
    def is_gem(self):
        return "gem" in self.item_class.casefold() or bool(CUT.fullmatch(self.base))


@dataclass(frozen=True)
class Quote:
    headline: str
    detail: str
    source: str
    asks: tuple = ()
    value: Decimal | None = None


def parse_item(text):
    if not isinstance(text, str) or len(text) > MAX_ITEM_TEXT:
        return None
    lines = [line.strip() for line in text.lstrip("\ufeff").splitlines() if line.strip()]
    if len(lines) < 3 or not lines[0].startswith("Item Class: ") or not lines[1].startswith("Rarity: "):
        return None
    headers = []
    index = 2
    while index < len(lines) and lines[index] != "--------" and len(headers) < 2:
        headers.append(lines[index])
        index += 1
    if not headers:
        return None
    data = lines[index:]
    rarity = lines[1].removeprefix("Rarity: ")
    name, base = headers[0], headers[-1]
    props = dict(line.split(": ", 1) for line in data if ": " in line)
    def prop_int(*keys):
        for key in keys:
            match = re.match(r"\+?([0-9,]+)", props.get(key, ""))
            if match:
                return int(match[1].replace(",", ""))
        return 0
    listed_level = re.fullmatch(r"(Uncut (?:Skill|Spirit|Support) Gem) \(Level (\d+)\)",
                               base, re.I)
    if listed_level:
        name = base = listed_level[1]
    unknown_tier = next((match for line in data if (match := UNIDENTIFIED_TIER.fullmatch(line))), None)
    is_gem = "gem" in lines[0].casefold() or bool(CUT.fullmatch(base))
    excluded = {"Unidentified", "Corrupted", "Mirrored", "Split"}
    affixes = tuple(match[1].casefold() for line in data
                    if (match := re.match(r"^\{\s*(Prefix|Suffix) Modifier\b", line, re.I)))
    return Item(
        lines[0].removeprefix("Item Class: "), rarity, name, base,
        count=max(1, prop_int("Stack Size")),
        level=(int(listed_level[2]) if listed_level else prop_int("Gem Level", "Level")) if is_gem else 0,
        item_level=prop_int("Item Level"), quality=prop_int("Quality"),
        sockets=(len(props["Sockets"].replace("-", " ").split()) if "Sockets" in props else
                 prop_int("Support Gem Sockets", "Support Sockets") or None),
        waystone_tier=prop_int("Waystone Tier", "Map Tier") or
        (int(waystone[1]) if (waystone := WAYSTONE.fullmatch(base)) else 0),
        unidentified_tier=prop_int("Unidentified Tier") or (int(unknown_tier[1]) if unknown_tier else 0),
        unidentified="Unidentified" in data or unknown_tier is not None or bool(prop_int("Unidentified Tier")),
        corrupted="Corrupted" in data,
        mods=tuple(ROLL_RANGE.sub("", line) for line in data if ":" not in line and line != "--------"
                   and line not in excluded and not line.startswith("{")),
        mirrored="Mirrored" in data,
        bound=any(line in ("Account Bound", "Untradeable", "Untradable") for line in data),
        affixes=affixes,
    )


def chaos(value):
    return f"{Decimal(value):.4g}c"


def catalog_quotes(item, snapshot):
    entries = snapshot.get("item_catalog", ())
    identity = item.base.casefold()
    base_matches = [row for row in entries if row["base"].casefold() == identity]
    if item.rarity == "Unique":
        if item.unidentified:
            return [row for row in base_matches if row.get("corrupted") is item.corrupted]
        return [row for row in base_matches if row["name"].casefold() == item.name.casefold()
                and row.get("corrupted") is item.corrupted]
    if "tablet" in item.item_class.casefold() and not item.unidentified:
        return [row for row in base_matches if row["category"] == "PrecursorTablets"
                and row.get("variant") == item.rarity and row.get("corrupted") is item.corrupted]
    return []


def quote_item(item, snapshot):
    updated = snapshot.get("updated")
    source = snapshot.get("league", "League not set")
    if updated:
        time_text = datetime.fromisoformat(updated).astimezone().strftime("%H:%M")
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(updated)).total_seconds() / 60
        source += f" · {time_text}" + (" · cached" if age >= 45 else "")
    if item.item_class.casefold() in NONMARKET_CLASSES or item.base.casefold() == "gold":
        return Quote("No trade price", "This item is not eligible for a market quote.", source)
    if item.waystone_tier == WAYSTONE_TIER and item.rarity == "Normal" and not item.corrupted:
        if match := waystone_quote(snapshot, datetime.now(timezone.utc)):
            price, sellers = match
            return Quote(f"{chaos(price)} low ask", f"{sellers} distinct normal Waystone sellers",
                         "Official PoE 2 Trade · " + source, value=price)

    if snapshot and (item.rarity not in TRADE_RARITIES or item.is_gem):
        catalog = snapshot.get("item_prices")
        if catalog is None:
            catalog = [[name, 0, price] for name, price in snapshot.get("raw_prices", {}).items()]
        for name, level, price in catalog:
            if name.casefold() != item.base.casefold():
                continue
            if level != (item.level if CUT.fullmatch(item.base) else 0):
                continue
            if item.corrupted and item.is_gem:
                continue
            unit = Decimal(price)
            headline = (f"{chaos(unit * item.count)} for {item.count:,} · {chaos(unit)} each"
                        if item.count > 1 else f"{chaos(unit)} per unit")
            volume = (snapshot.get("gem_volumes", {}).get(f"{name}:{level}") if level
                      else snapshot.get("volumes", {}).get(name))
            credible = exchange_rankable(name, volume, snapshot.get("minimum_exchange_volume", "1"))
            thin = volume is not None and not credible
            note = "Low exchange volume" if thin else "Exchange estimate"
            return Quote(headline, note, "poe.ninja · " + source,
                         value=unit * item.count if credible else None)

    matches = catalog_quotes(item, snapshot)
    loot_ask = snapshot.get("catalog_loot_quotes", {}).get(item.rarity, {}).get(item.base)
    if item.corrupted or any(mod.casefold().endswith(" (enchant)") for mod in item.mods):
        loot_ask = None
    if matches:
        values = [Decimal(row["price"]) for row in matches]
        bounds = chaos(min(values)) if min(values) == max(values) else f"{chaos(min(values))}–{chaos(max(values))}"
        if item.unidentified:
            unique_count = len({row["name"] for row in matches})
            entry = snapshot.get("unique_details", {}).get(item.base, {})
            if entry.get("action") == "Show" and entry.get("low"):
                loot_ask = entry["low"]
            value = Decimal(loot_ask) if loot_ask is not None else None
            return Quote(bounds + " base range", f"{unique_count} reported unique names · identity hidden",
                         "poe.ninja asking prices · " + source, value=value)
        total = sum(row["listings"] for row in matches)
        note = f"{total:,} listings · named item estimate; exact rolls can differ"
        if loot_ask is not None and item.rarity == "Normal":
            return Quote(bounds + " estimate", f"{total:,} listings · normal tablet",
                         "poe.ninja asking prices · " + source, value=Decimal(loot_ask))
        if total < 10:
            note = "Thin listing sample · compare the exact item before selling"
        return Quote(bounds + " estimate", note, "poe.ninja asking prices · " + source,
                     value=min(values) if total >= 10 else None)

    if item.unidentified:
        return Quote("Unidentified base only", "Compare the same base and item level, or identify to price its rolls.", source)
    if item.rarity == "Rare" or item.mods:
        return Quote("Comparable listings needed", "Compare the revealed mods and rolls before pricing this item.", source)
    return Quote("No catalog quote", "Search comparable listings for this base and item type.", source)


def download_json(url, query=None, limit=2097152):
    return request_json(url, query, limit=limit)


def trade_catalog(path, name):
    if path.is_file() and time.time() - path.stat().st_mtime < 48 * 3600:
        try:
            return json.loads(path.read_text(encoding="utf-8"))["result"]
        except (ValueError, KeyError):
            pass
    try:
        data = download_json(TRADE_ROOT + "/api/trade2/data/" + name)
    except (OSError, ValueError, subprocess.SubprocessError):
        if path.is_file():
            try:
                return json.loads(path.read_text(encoding="utf-8"))["result"]
            except (OSError, ValueError, KeyError):
                pass
        raise
    atomic_write(path, json.dumps(data, ensure_ascii=False))
    return data["result"]


def canonical_base(item, item_catalog):
    candidates = {entry["type"] for group in item_catalog for entry in group.get("entries", ())
                  if entry.get("type") and not entry.get("flags", {}).get("unique")}
    if item.base in candidates:
        return item.base
    if item.rarity == "Magic":
        modifiers = " " + item.base.casefold() + " "
        known = [name for name in candidates if f" {name.casefold()} " in modifiers]
        if known:
            return max(known, key=len)
    return item.base


def stats_choices(item, groups, tolerance=Decimal("0.9")):
    if item.unidentified:
        return []
    index = {}
    for group in groups:
        group_id = group.get("id")
        if group_id not in ("explicit", "implicit", "fractured", "crafted", "desecrated", "enchant", "rune", "sanctum"):
            continue
        for entry in group.get("entries", ()):
            text = entry.get("text")
            if text and "option" not in entry and "\n" not in text:
                text = GAME_LINK.sub(r"\1", text)
                index.setdefault((group_id, text.replace("+#", "#").casefold()), set()).add(entry["id"])
    result = []
    used = set()
    for mod in item.mods:
        marker = MARKER.search(mod)
        group_id = marker[1].lower() if marker else "explicit"
        description = GAME_LINK.sub(r"\1", MARKER.sub("", mod))
        expected = NUMBER.sub("#", description)
        matches = index.get((group_id, expected.casefold()), set())
        if len(matches) != 1:
            continue
        stat_id = next(iter(matches))
        if stat_id in used:
            continue
        used.add(stat_id)
        numbers = [Decimal(n) for n in NUMBER.findall(description)]
        stat = {"id": stat_id}
        if numbers:
            average = sum(numbers) / len(numbers)
            if average > 0:
                    stat["value"] = {"min": float(average * tolerance)}
        result.append((mod, stat))
    return result


def comparable_query(item, base, stats, exact=False):
    filters = {}
    if item.rarity in TRADE_RARITIES and not item.is_gem:
        filters["rarity"] = {"option": item.rarity.lower()}
    if item.item_level and (item.unidentified or item.rarity in ("Normal", "Magic", "Rare")):
        filters["ilvl"] = {"min": item.item_level}
    if item.quality >= 20:
        filters["quality"] = {"min": item.quality}
    if exact:
        filters["quality"] = {"min": item.quality, "max": item.quality}
    misc = {}
    if item.rarity in TRADE_RARITIES or (exact and item.is_gem):
        misc["corrupted"] = {"option": str(item.corrupted).lower()}
        if not item.is_gem:
            misc["identified"] = {"option": str(not item.unidentified).lower()}
    if item.level and item.is_gem:
        misc["gem_level"] = {"min": item.level, "max": item.level}
    if item.is_gem and item.sockets:
        misc["gem_sockets"] = {"min": item.sockets}
    if exact and item.is_gem:
        if item.sockets is not None:
            misc["gem_sockets"] = {"min": item.sockets, "max": item.sockets}
    if exact and not item.is_gem:
        misc["mirrored"] = {"option": str(item.mirrored).lower()}
    if item.unidentified_tier:
        misc["unidentified_tier"] = {"min": item.unidentified_tier}
    groups = {}
    if filters:
        groups["type_filters"] = {"filters": filters}
    if misc:
        groups["misc_filters"] = {"filters": misc}
    if not item.is_gem and item.sockets:
        groups["equipment_filters"] = {"filters": {"total_augment_sockets": {"min": item.sockets}}}
    if exact and not item.is_gem:
        groups["equipment_filters"] = {"filters": {
            "total_augment_sockets": {"min": item.sockets or 0, "max": item.sockets or 0},
        }}
    if item.waystone_tier:
        groups["map_filters"] = {"filters": {"map_tier": {"min": item.waystone_tier, "max": item.waystone_tier}}}
    query = {"status": {"option": "online"}, "type": base, "filters": groups,
             "stats": [{"type": "and", "filters": stats}] if stats else []}
    if item.rarity == "Unique" and not item.unidentified:
        query["name"] = item.name
    return {"query": query, "sort": {"price": "asc"}}


def trade_url(league, query=None):
    url = TRADE_ROOT + "/trade2/search/poe2/" + quote(league, safe="")
    return url + ("?" + urlencode({"q": json.dumps(query, separators=(",", ":"))}) if query else "")


def ask_prices(rows, snapshot, expected_base=None, explicit_rows=None, item_matches=None):
    rates = snapshot.get("raw_prices", {})
    ids = {"chaos": "Chaos Orb", "exalted": "Exalted Orb", "divine": "Divine Orb",
           "regal": "Regal Orb", "alch": "Orb of Alchemy", **snapshot.get("exchange_ids", {})}
    sellers = {}
    for row in rows:
        if not row:
            continue
        item = row.get("item", {})
        if expected_base and item.get("baseType") != expected_base:
            continue
        if explicit_rows is not None and len(item.get("explicitMods", [])) != explicit_rows:
            continue
        if item_matches is not None and not item_matches(item):
            continue
        listing = row.get("listing", {})
        price = listing.get("price") or {}
        seller = listing.get("account", {}).get("name")
        currency = ids.get(price.get("currency"))
        if not seller or not currency or currency not in rates or not price.get("amount"):
            continue
        converted = Decimal(str(price["amount"])) * Decimal(rates[currency])
        if converted.is_finite() and converted > 0:
            sellers[seller] = min(converted, sellers.get(seller, converted))
    return sorted(sellers.values())


def compare(league, query, snapshot, explicit_rows=None, *, item_matches=None):
    route = TRADE_ROOT + "/api/trade2/search/poe2/" + quote(league, safe="")
    result = download_json(route, query)
    ids = result.get("result", [])[:10]
    if not ids:
        return Quote("No matching listings", "Try fewer selected stats or a lower price-check threshold.", "Official PoE 2 Trade")
    if not all(re.fullmatch(r"[a-f0-9]{64}", item) for item in ids):
        raise ValueError("Unexpected listing identifiers in the trade response.")
    fetch = (TRADE_ROOT + "/api/trade2/fetch/" + ",".join(ids) + "?"
             + urlencode({"realm": "poe2", "query": result["id"]}))
    prices = ask_prices(download_json(fetch).get("result", []), snapshot, query["query"].get("type"),
                        explicit_rows, item_matches)
    if not prices:
        return Quote("Listings found, price unavailable", "No comparable prices could be converted to Chaos.", "Official PoE 2 Trade")
    count = len(prices)
    amount = median(prices)
    headline = f"{chaos(amount)} median ask" if count >= 3 else f"{chaos(amount)} indicative ask"
    detail = ("1 seller · thin sample" if count == 1 else
              f"{chaos(min(prices))}–{chaos(max(prices))} · {count} distinct sellers")
    return Quote(headline, detail, "Official PoE 2 Trade · comparable asking prices", tuple(prices),
                 prices[count // 4] if count >= 5 else None)
