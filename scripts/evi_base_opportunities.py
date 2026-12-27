"""Trade comparisons for exact base properties that the game filter can see."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal
import logging
import subprocess

from evi_craft_targets import MIN_SELLERS, amount
from evi_item_pricing import Item, comparable_query, compare


@dataclass(frozen=True)
class Base:
    name: str
    item_class: str
    item_level: int
    add_socket: bool


BASES = (
    Base("Sirenscale Gloves", "Gloves", 82, True),
    Base("Tasalian Greaves", "Boots", 82, True),
    Base("Soldier Cuirass", "Body Armours", 82, True),
    Base("Dueling Wand", "Wands", 82, False),
)
SOCKET_CURRENCY = "Artificer's Orb"
MAX_AGE = timedelta(hours=3)


@dataclass(frozen=True)
class Opportunity:
    sale_ask: Decimal
    sellers: int
    gain: Decimal | None = None
    target_ask: Decimal | None = None
    expense: Decimal | None = None
    spread_support: Decimal | None = None
    target_sellers: int = 0


def eligible(item, base):
    return (item.base == base.name and item.rarity == "Normal" and item.item_level >= base.item_level
            and not (item.quality or item.sockets or item.unidentified or item.corrupted or item.mirrored
                     or item.bound)
            and all(mod.endswith(" (implicit)") for mod in item.mods))


def matches_listing(item, base, sockets):
    level = item.get("ilvl")
    return (item.get("frameType") == 0 and item.get("identified") is True
            and isinstance(level, int) and level >= base.item_level
            and len(item.get("sockets") or ()) == sockets
            and not any(item.get(key) for key in (
                "corrupted", "mirrored", "split", "fractured", "enchantMods", "explicitMods", "socketedItems",
            )))


def opportunity(base, snapshot, now):
    row = snapshot.get("base_opportunities", {}).get(base.name, {})
    try:
        age = now - datetime.fromisoformat(row["updated"])
        if not timedelta(0) <= age < MAX_AGE:
            return None
        before = sorted(filter(None, map(amount, row["before"])))
        after = sorted(filter(None, map(amount, row.get("after", ()))))
    except (KeyError, TypeError, ValueError):
        return None
    if len(before) < MIN_SELLERS:
        return None
    result = Opportunity(before[len(before) // 4], len(before))
    prices = snapshot.get("raw_prices", {})
    expense, divine = amount(prices.get(SOCKET_CURRENCY)), amount(prices.get("Divine Orb"))
    if not base.add_socket or not expense or not divine or len(after) < MIN_SELLERS:
        return result
    target = after[len(after) // 4]
    # Price cushion uses a low finished ask and a high as-is ask, never best case.
    gain = target - before[-1 - len(before) // 4] - expense
    pairs = len(before) * len(after)
    support = Decimal(sum(finished - current - expense >= divine
                          for finished in after for current in before)) / pairs
    if gain >= divine and support >= Decimal("0.8"):
        return replace(result, gain=gain, target_ask=target, expense=expense,
                       spread_support=support, target_sellers=len(after))
    return result


def refresh_opportunities(snapshot, prior, now, compare_market=compare):
    """Rotate one base per refresh and publish only identifiable seller cohorts."""
    same_league = prior.get("league") == snapshot["league"]
    old = prior.get("base_opportunities", {}) if same_league else {}
    rows = {base.name: old[base.name] for base in BASES
            if opportunity(base, {**snapshot, "base_opportunities": old}, now)}
    cursor = prior.get("base_opportunity_cursor", 0) if same_league else 0
    if not isinstance(cursor, int):
        cursor = 0
    base = BASES[cursor % len(BASES)]
    item = Item(base.item_class, "Normal", base.name, base.name, item_level=base.item_level, sockets=0)

    def sample(sockets):
        query = comparable_query(replace(item, sockets=sockets), base.name, [], exact=True)
        return compare_market(snapshot["league"], query, snapshot, explicit_rows=0,
                              item_matches=lambda entry: matches_listing(entry, base, sockets)).asks

    try:
        before = sample(0)
        rows.pop(base.name, None)
        logging.info("As-is base %s: %d comparable sellers", base.name, len(before))
        if len(before) >= MIN_SELLERS:
            row = {"before": list(map(str, before)), "updated": now.isoformat()}
            rows[base.name] = row
            if base.add_socket and amount(snapshot["raw_prices"].get(SOCKET_CURRENCY)):
                after = sample(1)
                logging.info("Socketed base %s: %d comparable sellers", base.name, len(after))
                if len(after) >= MIN_SELLERS:
                    row["after"] = list(map(str, after))
    except (OSError, ValueError, KeyError, ArithmeticError, subprocess.SubprocessError) as error:
        logging.warning("Base appraisal %s unavailable: %s", base.name, error)
    return rows, (cursor + 1) % len(BASES)
