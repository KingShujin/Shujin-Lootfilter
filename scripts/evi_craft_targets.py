"""Market reference targets for visible crafting bases and craft value tiers."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
import logging
import subprocess

from evi_item_pricing import Item, STATS_CACHE, comparable_query, compare, stats_choices, trade_catalog

MIN_SELLERS = 5
TARGET_AGE = timedelta(hours=3)


@dataclass(frozen=True)
class Target:
    base: str
    kind: str
    level: int
    goal: str
    note: str
    stats: tuple = ()
    defenses: tuple = ()


TARGETS = (
    Target("Tasalian Greaves", "Boots", 82, "35% movement speed and 20% chaos resistance",
           "Keep or establish the movement-speed prefix. Price the remaining suffixes before spending.",
           ("35% increased Movement Speed", "+20% to Chaos Resistance")),
    Target("Sirenscale Gloves", "Gloves", 82, "180+ energy shield",
           "Check flat and percent Energy Shield prefixes. Price socket count and suffixes separately.",
           defenses=(("es", 180),)),
    Target("Dueling Wand", "Wands", 82, "+4 spell levels and 25% cast speed",
           "Prioritize spell levels. Price cast speed and spell damage with the intended build in mind.",
           ("+4 to Level of all Spell Skills", "25% increased Cast Speed")),
)


def amount(value):
    try:
        number = Decimal(str(value))
        if number.is_finite() and number > 0:
            return number
    except InvalidOperation:
        pass
    return None


def target_quote(target, snapshot, now):
    row = snapshot.get("craft_targets", {}).get(target.base, {})
    try:
        age = now - datetime.fromisoformat(row["updated"])
        if timedelta(0) <= age < TARGET_AGE and row["sellers"] >= MIN_SELLERS:
            return amount(row["ask"])
    except (KeyError, TypeError, ValueError):
        pass
    return None


def refresh_targets(snapshot, prior, now, compare_market=compare):
    """Sample one finished-item cohort per refresh. Never promote stale or thin results."""
    same_league = prior.get("league") == snapshot["league"]
    old = prior.get("craft_targets", {}) if same_league else {}
    rows = {target.base: old[target.base] for target in TARGETS if target_quote(
        target, {"craft_targets": old}, now
    ) is not None}
    cursor = prior.get("craft_target_cursor", 0) if same_league else 0
    target = TARGETS[cursor % len(TARGETS)]
    try:
        item = Item(target.kind, "Rare", target.base, target.base, item_level=target.level)
        definitions = trade_catalog(STATS_CACHE, "stats") if target.stats else []
        found = stats_choices(Item(target.kind, "Rare", target.base, target.base, mods=target.stats),
                              definitions, tolerance=Decimal(1))
        if len(found) != len(target.stats):
            raise ValueError(f"Trade could not match all stats for the {target.base} target")
        query = comparable_query(item, target.base, [stat for _, stat in found])
        if target.defenses:
            query["query"]["filters"].setdefault("equipment_filters", {"filters": {}})["filters"].update(
                {stat: {"min": minimum} for stat, minimum in target.defenses}
            )
        quote = compare_market(snapshot["league"], query, snapshot)
    except (OSError, ValueError, KeyError, ArithmeticError, subprocess.SubprocessError) as error:
        logging.warning("Craft target %s unavailable: %s", target.base, error)
    else:
        rows.pop(target.base, None)
        if len(quote.asks) >= MIN_SELLERS:
            rows[target.base] = {"ask": str(quote.asks[len(quote.asks) // 4]),
                                 "sellers": len(quote.asks), "updated": now.isoformat()}
        logging.info("Craft target %s: %d distinct sellers", target.base, len(quote.asks))
    return rows, (cursor + 1) % len(TARGETS)
