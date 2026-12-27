"""Refresh the local PoE 2 Evi Market Adaptive filter. Run every 30 minutes.

Select the filter in Options > Game and use the reload button to apply updates.
The log is in %LOCALAPPDATA%\EviMarketFilter. Use --league after a league change.
"""

import argparse
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import urlencode

import evi_shared_filter as shared
from evi_filter_reload import request_filter_reload
from evi_market_http import MarketRateLimited, bulk_samples, paused_until, received_at, request_json
from evi_loot_policy import priced_pickup_rules
from evi_drop_families import basic_currency_names, drop_selectors, drop_visibility, families, family_catalog
from evi_base_opportunities import BASES, opportunity, refresh_opportunities
from evi_craft_targets import MIN_SELLERS, refresh_targets
from evi_item_pricing import Item, comparable_query, compare
from evi_native_filter import (DISPLAY_ACTIONS, OPERATORS, check_required_sounds, decorate_shows, filter_blocks,
                               style_commands, uncomment)
from evi_loot_policy import (CURRENCY, LOOT, GEAR, NATIVE_GROUND_BACKGROUNDS, NATIVE_RARITY_BORDERS, QUEST_CLASSES, QUEST_STYLE, RARITIES, WAYSTONE_BASE, WAYSTONE_TIER,
                             MAX_FILTER_STACK, exchange_rankable, item_value_gate, tier_floors, tier_index, waystone_quote)

from market_currency_settings import (
    EQUIPMENT_RARITIES, EQUIPMENT_SLOTS, FILTER_NAME, SHUJIN_FILTER_NAME, REFRESH_STATUS_PATH, SNAPSHOT_PATH,
    appearance, atomic_write, equipment_bases, equipment_visibility, filter_publish_lock, item_filter_identity, item_visibility, migrate_drop_rules,
    lot_for, minimum_market_rank, profile_for, rarity_visibility,
    read_settings, revision, utc_now,
)


CATEGORIES = (
    "Currency", "Fragments", "Essences", "Runes", "SoulCores", "Delirium",
    "Abyss", "Ritual", "Breach", "Expedition", "Idols",
    "LineageSupportGems", "UncutGems",
)
DEFAULT_LEAGUE = "Conquerors of Wraeclast"
UNCUT_GEM = re.compile(r"(Uncut (?:Skill|Spirit|Support) Gem) \(Level ([0-9]+)\)")
POLICY = "# Evi Market Adaptive | Currency, Loot and Gear v16"
MAX_QUOTE_AGE = timedelta(hours=2)
UNIQUE_CATEGORIES = (
    "UniqueArmours", "UniqueWeapons", "UniqueAccessories", "UniqueJewels",
    "UniqueFlasks", "UniqueCharms",
)
TOOLTIP_STASH_CATEGORIES = ("UniqueSanctumRelics", "UniqueTablets", "PrecursorTablets")
OPTIONAL_EXCHANGE_CATEGORIES = ("Verisium", "Forgemarks")
LARGE_SOCKET_CLASSES = (
    "Body Armours", "Bows", "Crossbows", "Quarterstaves", "Staves",
    "Talismans", "Two Hand Maces", "Two Hand Swords",
)
def label_style(tier, size, *, override_native=False):
    style = (f"SetFontSize {size}", f"SetTextColor {tier.text} 255")
    if override_native:
        style += (f"SetBorderColor {tier.border} 255", f"SetBackgroundColor {tier.background} 255")
    return style


def tier_style(category, rank):
    tier = RARITIES[rank]
    volume = (0, 75, 115, 190, 260)[rank]
    icon = {CURRENCY: "Circle", LOOT: "Diamond", GEAR: "Square"}[category]
    style = (*label_style(tier, min(45, 32 + rank * 4), override_native=category == CURRENCY),
             f"PlayAlertSound {tier.sound} {volume}" if tier.sound else "PlayAlertSound None")
    if rank:
        style += (f"MinimapIcon {0 if rank >= 3 else 1} {tier.color} {icon}",)
    if rank >= 3:
        style += (f"PlayEffect {tier.color}",)
    return style


def quoted(values):
    return " ".join(f'"{value}"' for value in values)


def block(action, *rules):
    return action + "\n" + "".join(f"    {rule}\n" for rule in rules) + "\n"


PROTECTED_MARKER = "# Evi protected value"


def valued_block(category, rank, *conditions, craft=False):
    """Only price-proven blocks receive priority over manual hide rules."""
    marker = (PROTECTED_MARKER,) if rank >= 1 or craft else ()
    return block("Show", *conditions, *tier_style(category, rank), *marker)


def split_protected_prices(body):
    protected, ordinary = [], []
    for action, rule in filter_blocks(body):
        destination = protected if action == "Show" and any(
            line.strip() == PROTECTED_MARKER for line in rule.splitlines()
        ) else ordinary
        destination.append(rule)
    return "".join(protected), "".join(ordinary)


def identities(category, name):
    if not isinstance(name, str) or not name.strip() or any(c in name for c in '"\r\n'):
        raise ValueError(f"Invalid filter item in {category}")
    if category == "UncutGems":
        match = UNCUT_GEM.fullmatch(name)
        if not match:
            raise ValueError(f"Unrecognized uncut gem variant: {name}")
        return match[1], int(match[2])
    return name, 0


def fetch_overview(league, route, category, game="poe2"):
    query = urlencode({"league": league, "type": category})
    endpoint = f"https://poe.ninja/{game}/api/economy/{route}/overview?{query}"
    return request_json(endpoint, limit=2**20)


def fetch_prices(league):
    prices = {}
    volumes = {}
    loot_names = set()
    exchange_ids = {}
    exchange_categories = {}
    for category in CATEGORIES + OPTIONAL_EXCHANGE_CATEGORIES:
        try:
            data = fetch_overview(league, "exchange/current", category)
        except MarketRateLimited:
            raise
        except (OSError, ValueError, subprocess.SubprocessError):
            if category not in OPTIONAL_EXCHANGE_CATEGORIES:
                raise
            logging.warning("Optional %s prices unavailable", category)
            continue
        if not data["lines"] and category in OPTIONAL_EXCHANGE_CATEGORIES:
            continue
        if data["core"]["primary"] != "divine":
            raise ValueError(f"Unexpected reference currency for {category}")
        chaos_per_divine = Decimal(data["core"]["rates"]["chaos"])
        if not chaos_per_divine.is_finite() or chaos_per_divine <= 0:
            raise ValueError(f"Invalid Chaos conversion for {category}")
        names = {item["id"]: identities(category, item["name"]) for item in data["items"]}
        if category == "Currency":
            divine_price = chaos_per_divine
            currencies = {name for name, _ in names.values()}
        else:
            loot_names.update(name for name, _ in names.values())
        if not names or len(data["lines"]) < len(names) * 0.9:
            raise ValueError(f"Incomplete {category} prices for {league}")
        for line in data["lines"]:
            key = names[line["id"]]
            exchange_categories.setdefault(key[0], category)
            price = Decimal(line["primaryValue"]) * chaos_per_divine
            if not price.is_finite() or price <= 0:
                raise ValueError(f"Invalid price for {key[0]}")
            # If multiple exchange records map to the same filter identity, use the lower price.
            prices[key] = min(price, prices.get(key, price))
            if category == "Currency":
                exchange_ids[line["id"]] = key[0]
            volume = Decimal(line.get("volumePrimaryValue") or 0) * chaos_per_divine
            if volume.is_finite() and volume >= 0:
                volumes[key] = max(volume, volumes.get(key, Decimal(0)))

    if len(prices) < 300 or ("Chaos Orb", 0) not in prices:
        raise ValueError("Incomplete market snapshot")
    # Use the currency reference rate for both the Divine Orb and the Divine-value tiers.
    prices["Chaos Orb", 0] = Decimal(1)
    prices["Divine Orb", 0] = divine_price
    return prices, currencies, volumes, loot_names - currencies, exchange_ids, exchange_categories


def resale_lot(price, ruleset, *, currency=False, volume=0):
    if currency and not ruleset.get("pickup_floor"):
        return 1
    if not currency and volume < max(Decimal(1), Decimal(ruleset["volume"])):
        return None
    return lot_for(Decimal(ruleset["resale_floor"]), price)


def valued_stack_ranks(category, price, minimum, divine, rules):
    used = set()
    for _, floor in tier_floors(category, divine, rules):
        count = max(minimum, lot_for(floor, price))
        if count <= MAX_FILTER_STACK and count not in used:
            used.add(count)
            yield count, tier_index(category, price * count, divine, rules)


def market_rules(prices, ruleset, currencies, volumes):
    """Only emit priced Show rules. The native currency fallback is unconditional."""
    divine = prices["Divine Orb", 0]
    groups = defaultdict(list)
    minimum_rank = minimum_market_rank(ruleset)
    for (name, level), price in sorted(prices.items()):
        category = CURRENCY if name in currencies else LOOT
        minimum = resale_lot(price, ruleset, currency=category == CURRENCY,
                             volume=volumes.get((name, level), 0))
        if minimum is None:
            continue
        if not exchange_rankable(name, volumes.get((name, level)), ruleset["volume"]):
            if not minimum_rank and not ruleset.get("pickup_floor"):
                groups[category, 0, level, minimum].append(name)
            continue
        for count, rank in valued_stack_ranks(category, price, minimum, divine, ruleset):
            if rank >= minimum_rank:
                groups[category, rank, level, count].append(name)

    output = []
    for (category, rank, level, count), names in sorted(groups.items(),
                                                       key=lambda row: (row[0][0], -row[0][1], -row[0][3], row[0][2])):
        conditions = ["Rarity <= Rare"]
        if level:
            conditions.append(f"GemLevel {level}")
        if count > 1:
            conditions.append(f"StackSize >= {count}")
        for index in range(0, len(names), 20):
            output.append(valued_block(category, rank, "BaseType == " + quoted(names[index:index + 20]), *conditions))
    return "".join(output)




def refresh_waystone(market, prior, now):
    item = Item("Waystones", "Normal", WAYSTONE_BASE, WAYSTONE_BASE, waystone_tier=WAYSTONE_TIER)
    query = comparable_query(item, item.base, [])
    try:
        asks = compare(market["league"], query, market).asks
    except (OSError, ValueError, KeyError, ArithmeticError, subprocess.SubprocessError) as error:
        logging.warning("Waystone quote unavailable: %s", error)
        if prior.get("league") == market["league"] and waystone_quote(prior, now):
            return prior["waystone_quote"]
        return {}
    logging.info("Normal Tier %s Waystones: %d distinct sellers", WAYSTONE_TIER, len(asks))
    if len(asks) >= MIN_SELLERS:
        return {"ask": str(asks[len(asks) // 4]), "sellers": len(asks), "updated": now.isoformat()}
    return {}


def waystone_rules(market, now, divine, rules=None):
    common = ('Class == "Waystones"',)
    output = []
    minimum_rank = minimum_market_rank(rules or {})
    if quote := waystone_quote(market, now):
        rank = tier_index(LOOT, quote[0], divine, rules)
        if rank >= minimum_rank and (not rules or not rules.get("pickup_floor")
                                     or quote[0] >= Decimal(rules["resale_floor"])):
            output.append(valued_block(LOOT, rank, *common, f"WaystoneTier == {WAYSTONE_TIER}",
                                       "Rarity Normal", "Corrupted False"))
    if not minimum_rank and (not rules or not rules.get("pickup_floor")):
        output.append(block("Show", *common, f"WaystoneTier >= {WAYSTONE_TIER}", *tier_style(LOOT, 0)))
    return "".join(output)


def catalog_loot_prices(catalog, ruleset):
    cohorts = defaultdict(list)
    for entry in catalog:
        category = entry["category"]
        if entry["corrupted"] is not False or category not in TOOLTIP_STASH_CATEGORIES:
            continue
        if category == "PrecursorTablets" and entry["variant"] != "Normal":
            continue
        rarity = "Normal" if category == "PrecursorTablets" else "Unique"
        cohorts[rarity, entry["base"]].append(entry)

    prices = {}
    for (rarity, base), rows in sorted(cohorts.items()):
        minimum = max(MIN_SELLERS, ruleset["unique_listings"]) if rarity == "Unique" else MIN_SELLERS
        if any(row["listings"] < minimum for row in rows):
            continue
        low = min(Decimal(row["price"]) for row in rows)
        if low >= Decimal(ruleset["resale_floor"]):
            prices.setdefault(rarity, {})[base] = str(low)
    return prices


def catalog_loot_rules(prices, divine, rules=None):
    output = []
    minimum_rank = minimum_market_rank(rules or {})
    for rarity, bases in prices.items():
        for base, low in bases.items():
            rank = tier_index(LOOT, Decimal(low), divine, rules)
            if rank >= minimum_rank:
                output.append(valued_block(LOOT, rank, "BaseType == " + quoted((base,)), f"Rarity {rarity}",
                                           "Corrupted False", "AnyEnchantment False"))
    return "".join(output)


def base_rules(market, ruleset, now, divine):
    resale_floor = Decimal(ruleset["resale_floor"])
    rules = []
    for base in BASES:
        appraisal = opportunity(base, market, now)
        if not appraisal:
            continue
        common = ("Rarity Normal", f'BaseType == "{base.name}"', f"ItemLevel >= {base.item_level}",
                  "Quality == 0", "Sockets == 0", "Corrupted False", "Mirrored False",
                  "FracturedItem False", "AnyEnchantment False")
        value = appraisal.gain if appraisal.gain is not None else appraisal.sale_ask
        rank = tier_index(GEAR, value, divine, ruleset)
        if appraisal.gain is not None and (not ruleset.get("pickup_floor") or value >= resale_floor):
            rules.append(valued_block(GEAR, rank, *common, f"# Socket craft: modeled gain {appraisal.gain:g}c",
                                      craft=True))
        elif appraisal.sale_ask >= resale_floor:
            ask_rank = tier_index(GEAR, appraisal.sale_ask, divine, ruleset)
            if ask_rank < minimum_market_rank(ruleset):
                continue
            rules.append(valued_block(GEAR, ask_rank, *common,
                                      f"# Sell as-is: low ask {appraisal.sale_ask:g}c ({appraisal.sellers} sellers)"))
    return "".join(rules)


@dataclass(frozen=True)
class UniqueQuote:
    low: Decimal | None
    high: Decimal | None
    incomplete: bool
    ordinary_sockets: int = 1
    missing_price: bool = False


def fetch_unique_prices(league, minimum_listings):
    estimates = defaultdict(list)
    ordinary_sockets = {}
    missing_prices = set()
    catalog = []
    for category in UNIQUE_CATEGORIES + TOOLTIP_STASH_CATEGORIES:
        try:
            data = fetch_overview(league, "stash/current/item", category)
        except MarketRateLimited:
            raise
        except (OSError, ValueError, subprocess.SubprocessError):
            if category not in TOOLTIP_STASH_CATEGORIES:
                raise
            logging.warning("Tooltip-only %s prices unavailable", category)
            continue
        if not data["lines"] and category in TOOLTIP_STASH_CATEGORIES:
            continue
        core = data["core"]
        rate = Decimal(core["rates"]["chaos"])
        if core["primary"] != "divine" or not rate.is_finite() or rate <= 0 or not data["lines"]:
            raise ValueError(f"Incomplete unique prices for {category}")
        for entry in data["lines"]:
            base, _ = identities(category, entry["baseType"])
            value = Decimal(entry.get("primaryValue") or 0) * rate
            usable = value.is_finite() and value > 0 and bool(entry.get("name"))
            if usable:
                catalog.append({
                    "name": entry["name"], "base": base, "price": str(value),
                    "corrupted": entry.get("corrupted"), "variant": entry.get("variant"),
                    "listings": entry.get("listingCount") or 0, "category": category,
                })
            if entry.get("corrupted") is not False or category in TOOLTIP_STASH_CATEGORIES:
                continue
            if not usable:
                missing_prices.add(base)
            credible = usable and (entry.get("listingCount") or 0) >= minimum_listings
            estimates[base].append(value if credible else None)
            sockets = 2 if entry.get("category") in LARGE_SOCKET_CLASSES else 1
            ordinary_sockets[base] = max(sockets, ordinary_sockets.get(base, 0))

    quotes = {}
    for base, values in estimates.items():
        credible = [value for value in values if value is not None]
        quotes[base] = UniqueQuote(min(credible, default=None), max(credible, default=None),
                                   len(credible) != len(values), ordinary_sockets[base], base in missing_prices)
    return quotes, catalog


def unique_decision(quote, floor):
    return "Show" if not quote.incomplete and quote.low is not None and quote.low >= floor else "Hide"


def unique_market_rank(quote, rules, divine):
    """Return the market rank when a unique base qualifies for the priced drop rule."""
    floor = max(Decimal(rules["resale_floor"]), Decimal(rules["unique_floor"]))
    if unique_decision(quote, floor) == "Show":
        rank = tier_index(GEAR, quote.low, divine, rules)
        if rank >= minimum_market_rank(rules):
            return rank
    return None


def unique_rules(quotes, ruleset, divine):
    groups = defaultdict(list)
    for base, quote in sorted(quotes.items()):
        rank = unique_market_rank(quote, ruleset, divine)
        if rank is not None:
            groups[rank, quote.ordinary_sockets].append(base)

    output = []
    for (rank, sockets), names in sorted(groups.items()):
        for index in range(0, len(names), 20):
            output.append(valued_block(GEAR, rank, "Rarity Unique",
                                       "BaseType == " + quoted(names[index:index + 20]),
                                       "Corrupted False", "HasVaalUniqueMod False", "AnyEnchantment False",
                                       "Quality <= 20", f"Sockets <= {sockets}"))
    return "".join(output)


def smooth_prices(prices, previous, league, weight, now, volumes, minimum_volume):
    if not weight or previous.get("league") != league:
        return prices
    try:
        age = now - datetime.fromisoformat(previous["updated"])
    except (KeyError, ValueError):
        return prices
    if not timedelta(0) <= age <= timedelta(hours=2):
        return prices
    prior = previous.get("prices", {})
    old_weight = Decimal(weight) / 100
    return {
        (name, level): (price * (1 - old_weight) + Decimal(prior[name]) * old_weight
                        if not level and name in prior and name not in ("Chaos Orb", "Divine Orb")
                        and volumes.get((name, level), 0) >= Decimal(minimum_volume)
                        else price)
        for (name, level), price in prices.items()
    }


def essential_rules():
    common = RARITIES[0]
    gem_style = (*label_style(common, 42), "PlayAlertSound 1 65",
                 "MinimapIcon 1 White Diamond", "PlayEffect White Temp")
    return (
        block("Show", 'BaseType "Uncut Skill Gem" "Uncut Support Gem" "Uncut Spirit Gem"', *gem_style)
        + block("Show", 'Class == "Skill Gems" "Support Gems"', *gem_style)
        + block("Show", 'Class == "Jewels" "Rings" "Amulets" "Belts" "Charms"',
                *label_style(common, 36), "PlayAlertSound None")
        + block("Show", 'Class == "Stackable Currency"', *tier_style(CURRENCY, 0))
    )


def drop_rules(rules, snapshot, game):
    overrides = drop_visibility(rules)
    if not overrides:
        return "", ""
    hides, shows = [], []
    known = family_catalog(snapshot, game)
    for family in families(game):
        if family.key not in overrides:
            continue
        rule = overrides[family.key]
        mode = rule["mode"]
        style = tier_style(CURRENCY if family.key == "currency" else LOOT, 0)
        for selector in drop_selectors(family, known.get(family.key, ()), game):
            if mode == "hide":
                hides.append(block("Hide", selector))
            elif mode == "show":
                shows.append(block("Show", selector, *style))
            else:
                key = family.tier if mode == "tier" else "StackSize"
                minimum = rule["minimum"]
                hides.append(block("Hide", selector, f"{key} < {minimum}"))
                shows.append(block("Show", selector, f"{key} >= {minimum}", *style))
    return "".join(hides), "".join(shows)


def equipment_rules(rules, slots=EQUIPMENT_SLOTS):
    requested, early, late = [], [], []
    bases_by_slot = equipment_bases(rules)
    strict = bool(minimum_market_rank(rules))
    overrides, defaults = equipment_visibility(rules), rarity_visibility(rules)
    for slot, (_, classes) in slots.items():
        condition = "Class == " + quoted(classes)
        if bases := bases_by_slot.get(slot):
            restrictions = [(f"Rarity {rarity}",) for rarity in overrides[slot]] if slot in overrides else [()]
            for rarity in restrictions:
                for start in range(0, len(bases), 20):
                    requested.append(block(
                        "Show", condition, *rarity, "BaseType == " + quoted(bases[start:start + 20]),
                        *label_style(RARITIES[0], 36), "PlayAlertSound None",
                    ))
            if not strict:
                early.append(block("Hide", condition))
            continue
        for rarity in EQUIPMENT_RARITIES:
            choice = ("show" if rarity in overrides[slot] else "hide") if slot in overrides else defaults.get(rarity)
            if choice == "show":
                late.append(block("Show", condition, f"Rarity {rarity}",
                                  *label_style(RARITIES[0], 36), "PlayAlertSound None"))
            elif choice == "hide" and not strict:
                early.append(block("Hide", condition, f"Rarity {rarity}"))
    return "".join(requested), "".join(early), "".join(late)


def gold_rule(rules):
    """Gold has a quantity rule independent of exchange prices."""
    rule = item_visibility(rules).get("Gold", {})
    base = 'BaseType == "Gold"'
    mode = rule.get("mode")
    if mode in ("hide", "never"):
        return block("Hide", base)
    style = apply_item_style(rule, tier_style(CURRENCY, 0))
    if mode == "stack" and rule["minimum"] > 0:
        minimum = rule["minimum"]
        return block("Show", base, f"StackSize >= {minimum}", *style) + block("Hide", base)
    return block("Show", base, *style)


def item_rule_blocks(rules, snapshot, now, game):
    hard_hides, output, automatic_style = [], [], []
    currencies = basic_currency_names(snapshot)
    overrides = item_visibility(rules)
    overrides.pop("Gold", None)
    # A qualified row is more specific than a bare base of the same name.
    for key in sorted(overrides, key=lambda key: (item_filter_identity(key)[1] is None, key)):
        rule = overrides[key]
        base, qualifier = item_filter_identity(key)
        conditions = ('Class == "Waystones"',) if key == "waystone:15" else ("BaseType == " + quoted((base,)),)
        if qualifier:
            conditions += (qualifier,)
        mode = rule["mode"]
        if mode == "auto" or (rules.get("pickup_floor") and mode in ("show", "stack", "value")):
            if style := rule.get("style"):
                automatic_style.append((conditions, style))
            continue
        for key_name, filter_name in (("ilvl", "ItemLevel"), ("quality", "Quality"), ("sockets", "Sockets")):
            if key_name in rule:
                conditions += (f"{filter_name} >= {rule[key_name]}",)
        if "corrupted" in rule:
            conditions += (f"Corrupted {rule['corrupted']}",)
        if mode == "value":
            if quote := item_value_gate(key, rule["value"], snapshot, now, rules, game):
                minimum, price, divine, category = quote
                for count, rank in valued_stack_ranks(category, price, minimum, divine, rules):
                    defaults = tier_style(category, rank)
                    styled = apply_item_style(rule, defaults)
                    output.append(block("Show", *conditions, f"StackSize >= {count}", *styled))
            output.append(block("Hide", *conditions))
        elif mode == "never":
            hard_hides.append(block("Hide", *conditions))
        elif mode == "hide":
            output.append(block("Hide", *conditions))
        else:
            if mode == "stack":
                output.append(block("Hide", *conditions, f'StackSize < {rule["minimum"]}'))
            defaults = (tier_style(CURRENCY, 0) if base in currencies
                        else (*label_style(RARITIES[0], 36), "PlayAlertSound None"))
            output.append(block("Show", *conditions, *apply_item_style(rule, defaults)))
    return "".join(hard_hides), "".join(output), automatic_style


def apply_item_style(rule, defaults):
    changed = style_commands(rule.get("style", {}), {line.split()[0]: line for line in defaults})
    return (*[line for line in defaults if line.split()[0] not in changed],
            *(line for line in changed.values() if line))


def appearance_filter(body, rules):
    style = appearance(rules)
    lines = []
    for line in body.splitlines(keepends=True):
        parts = line.split()
        action = parts[0] if parts else ""
        if (action == "MinimapIcon" and not style["icons"] or
                action == "PlayEffect" and not style["beams"]):
            continue
        if action == "SetFontSize":
            size = max(18, min(45, int(parts[1]) + style["font_delta"]))
            line = f"    SetFontSize {size}\n"
        elif action in ("PlayAlertSound", "PlayAlertSoundPositional", "CustomAlertSound",
                        "CustomAlertSoundOptional") and style["alert_volume"] != 100:
            command = uncomment(line).split(" ", 1)[1]
            custom = action.startswith("Custom")
            if command.strip('"') != "None":
                arguments, _, volume_arg = command.rpartition(" ")
                if not volume_arg.isdigit() or not arguments:
                    arguments, volume_arg = command, "100" if custom else "50"
                volume = int(volume_arg) * style["alert_volume"] // 100
                if volume:
                    line = f"    {action} {arguments} {volume}\n"
                elif action == "CustomAlertSoundOptional":
                    continue
                else:
                    line = '    CustomAlertSound "None"\n' if custom else "    PlayAlertSound None\n"
        lines.append(line)
    return "".join(lines)


def render_filter(league, now, priced_rules="", *, currency_only=False, rules=None,
                  slots=EQUIPMENT_SLOTS, quest_classes=QUEST_CLASSES, defaults=None, snapshot=None, game="PoE 2"):
    snapshot = snapshot or {}
    rules = migrate_drop_rules(rules or {}, snapshot)
    requested_bases, hide_equipment, show_equipment = equipment_rules(rules, slots)
    hide_drops, show_drops = drop_rules(rules, snapshot, game)
    hard_hides, personal, overrides = item_rule_blocks(rules, snapshot, now, game)
    imported = rules.get("native_filters", {}).get(rules.get("native_active"), "")
    hybrid = bool(imported and rules.get("native_mode") == "Market + imported rules")
    floor_only = bool(rules.get("pickup_floor"))
    strict = floor_only or bool(minimum_market_rank(rules))
    if floor_only:
        requested_bases = show_equipment = show_drops = ""
    mode = "Currency, Loot and Gear"
    if currency_only:
        mode = ("Pickup floor awaiting market prices" if floor_only
                else "Currency and essential drops (market data unavailable)")
    base = priced_rules if not imported or hybrid else ""
    if strict:
        base = priced_rules
        fallback = block("Hide")
    elif imported:
        fallback = imported + "\n" + block("Show")
    elif defaults is None:
        fallback = essential_rules() + block("Hide")
    else:
        fallback = defaults
    protected, base = split_protected_prices(base)
    base += show_equipment + show_drops + fallback
    quest_items = block("Show", "Class == " + quoted(quest_classes),
                        *label_style(QUEST_STYLE, 39, override_native=True),
                        "PlayAlertSound None", "MinimapIcon 1 Green Diamond")
    native_borders = "".join(
        block("Show", f"Rarity {rarity}", f"SetBorderColor {color} 255",
              f"SetBackgroundColor {NATIVE_GROUND_BACKGROUNDS[rarity]} 255", "Continue")
        for rarity, color in NATIVE_RARITY_BORDERS.items()
        if not imported and appearance(rules)["native_borders"]
    )
    body = (
        f"{POLICY}\n# League: {league} | {now:%Y-%m-%d %H:%M UTC} | {mode}\n"
        "# Names show market rank. Gear borders show native PoE rarity. Green identifies quest drops.\n\n"
        + quest_items + native_borders + gold_rule(rules) + hard_hides + decorate_shows(protected, overrides)
        + decorate_shows(requested_bases, overrides) + personal
        + decorate_shows(hide_equipment + hide_drops + base, overrides)
    )
    return appearance_filter(body, rules or {})


FILTER_CONDITION = re.compile(
    r"^(\w+)\s+(?:(==|<=|>=|!=|[=<>!])\s+)?(.+)$")


def trace_filter(body, item, base, advanced_text, area_level=None):
    """Explain native rule matches supported by copied data and flag missing properties."""
    rarity = EQUIPMENT_RARITIES.index(item.rarity) if item.rarity in EQUIPMENT_RARITIES else 0
    copied = advanced_text.casefold()
    fields = {
        "Class": item.item_class, "BaseType": base, "Rarity": rarity, "AreaLevel": area_level,
        "ItemLevel": item.item_level or None, "Quality": item.quality, "Sockets": item.sockets or 0,
        "StackSize": item.count, "GemLevel": item.level, "WaystoneTier": item.waystone_tier,
        "MapTier": item.waystone_tier, "LinkedSockets": max(
            (len(group.split("-")) for line in advanced_text.splitlines() if line.startswith("Sockets: ")
             for group in line.removeprefix("Sockets: ").split()), default=None),
        "Corrupted": item.corrupted, "Mirrored": item.mirrored, "Identified": not item.unidentified,
        "UnidentifiedItemTier": item.unidentified_tier,
        "FracturedItem": bool(re.search(r"\bfractured modifier\b|\(fractured\)", copied)),
        "AnyEnchantment": bool(re.search(r"\benchant modifier\b|\(enchant\)", copied)),
        "HasVaalUniqueMod": bool(re.search(r"\bvaal (?:unique )?modifier\b|\(vaal\)", copied)),
    }
    styles = {}
    start = 1
    for action, raw in filter_blocks(body):
        line_number = start
        start += raw.count("\n")
        if action is None:
            continue
        conditions, missing, block_styles = [], [], {}
        keep_scanning = False
        for raw_line in raw.splitlines()[1:]:
            line = uncomment(raw_line)
            if not line:
                continue
            if line == "Continue":
                keep_scanning = True
                continue
            key, _, value = line.partition(" ")
            if key in DISPLAY_ACTIONS:
                block_styles[key] = value
                continue
            conditions.append(line)
            match = FILTER_CONDITION.fullmatch(line)
            if not match or (actual := fields.get(key)) is None:
                missing.append(key)
                continue
            _, op, value = match.groups()
            try:
                if isinstance(actual, str):
                    values = re.findall(r'"([^"]*)"|([^\s"]+)', value)
                    names = [(quoted or bare).casefold() for quoted, bare in values]
                    candidate = actual.casefold()
                    matched = candidate in names if op == "==" else any(name in candidate for name in names)
                    if op in ("!", "!="):
                        matched = not matched
                else:
                    expected = (EQUIPMENT_RARITIES.index(value) if key == "Rarity" else
                                {"True": True, "False": False}[value] if type(actual) is bool else int(value))
                    matched = OPERATORS[op or "="](actual, expected)
            except (ValueError, KeyError):
                missing.append(key)
                continue
            if not matched:
                break
        else:
            if missing:
                return "Unknown", line_number, [f"Needs {', '.join(dict.fromkeys(missing))}"], styles
            styles.update(block_styles)
            if not keep_scanning:
                return action, line_number, conditions, styles
    return "Show", 0, [], styles


def cached_unique_estimates(snapshot, rules):
    """Evaluate saved variant samples against the current listing requirement."""
    groups = defaultdict(list)
    for entry in snapshot.get("item_catalog", ()):
        if entry["category"] in UNIQUE_CATEGORIES and entry["corrupted"] is False:
            eligible = entry["listings"] >= rules["unique_listings"]
            groups[entry["base"]].append(Decimal(entry["price"]) if eligible else None)
    details = snapshot.get("unique_details", {})
    estimates = {}
    for base, values in groups.items():
        good = [value for value in values if value is not None]
        detail = details.get(base, {})
        missing_price = detail.get("missing_price", False)
        estimates[base] = UniqueQuote(min(good, default=None), max(good, default=None),
                                     missing_price or len(good) != len(values),
                                     detail.get("ordinary_sockets", 1), missing_price)
    return estimates


def cached_filter(snapshot, profile, now):
    """Compile the current settings against a same-league saved market sample, without HTTP."""
    league, rules = snapshot["league"], profile["rules"]
    try:
        age = now - datetime.fromisoformat(snapshot["updated"])
        if not timedelta(0) <= age < MAX_QUOTE_AGE:
            raise ValueError("Expired market snapshot")
        exchange = {(name, int(level)): Decimal(value) for name, level, value in snapshot["item_prices"]}
        divine = exchange["Divine Orb", 0]
        if divine <= 0:
            raise ValueError("Unavailable Divine rate")
        rules = priced_pickup_rules(rules, {name: value for (name, level), value in exchange.items() if not level})
        volumes = {(name, 0): Decimal(value) for name, value in snapshot.get("volumes", {}).items()}
        for key, value in snapshot.get("gem_volumes", {}).items():
            name, level = key.rsplit(":", 1)
            volumes[name, int(level)] = Decimal(value)
        catalog = snapshot.get("item_catalog", [])
        estimates = cached_unique_estimates(snapshot, rules)
        priced = "".join((
            catalog_loot_rules(catalog_loot_prices(catalog, rules), divine, rules),
            market_rules(exchange, rules, set(snapshot.get("currencies", ())), volumes),
            unique_rules(estimates, rules, divine),
            base_rules(snapshot, rules, now, divine),
            waystone_rules(snapshot, now, divine, rules),
        ))
        return render_filter(league, now, priced, rules=rules, snapshot=snapshot), True
    except (KeyError, ValueError, TypeError, ArithmeticError):
        return render_filter(league, now, currency_only=True, rules=rules, snapshot=snapshot), False


def native_filter_revision(rules):
    active = rules.get("native_active", "")
    if not active:
        return None
    return revision({"filter": rules.get("native_filters", {}).get(active), "mode": rules.get("native_mode")})


def applied_policy(profile):
    rules = profile["rules"]
    return {
        "settings_revision": revision(profile), "filter_policy": POLICY,
        "equipment_visibility": equipment_visibility(rules), "equipment_bases": equipment_bases(rules),
        "drop_visibility": drop_visibility(rules),
        "rarity_thresholds": rules.get("rarity_thresholds", {}),
        "minimum_market_rank": minimum_market_rank(rules), "pickup_floor": rules.get("pickup_floor", ""),
        "item_visibility": item_visibility(rules),
        "rarity_visibility": rarity_visibility(rules), "appearance": appearance(rules),
        "native_filter_revision": native_filter_revision(rules),
    }


def publish_filter(path, body):
    """Avoid an in-game reload when only the generated timestamp changed."""
    scrub = re.compile(r"(# League: [^\r\n]+? \| )\d{4}-\d{2}-\d{2} \d{2}:\d{2} UTC", re.MULTILINE)
    try:
        previous = path.read_text(encoding="utf-8")
        if scrub.sub(r"\1", previous, count=1) == scrub.sub(r"\1", body, count=1):
            return False
    except (OSError, ValueError):
        pass
    atomic_write(path, body)
    return True


def publish_managed_filters(directory, body, *, followed=None, use_personal=False):
    """Publish the active Evi filter and retire the old managed alias."""
    path = directory / FILTER_NAME
    alias = directory / SHUJIN_FILTER_NAME
    try:
        current = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        current = ""
    if followed is not None:
        shared_body, preset = followed
        changed = publish_filter(path, shared_body)
        shared.record_applied(preset)
        if changed:
            request_filter_reload(path)
    elif use_personal or not current.startswith(shared.SHARED_HEADER):
        publish_filter(path, body)
    try:
        with alias.open(encoding="utf-8") as source:
            is_managed = source.readline().startswith("# Evi Market Adaptive |")
        if is_managed:
            alias.unlink()
    except FileNotFoundError:
        pass
    except (OSError, UnicodeError) as error:
        logging.warning("Could not check the legacy filter alias. %s", error)
    return path


def compile_followed_preset(directory, snapshot, profile, now):
    target = directory / FILTER_NAME
    try:
        owner = shared.publisher_for(directory, snapshot["league"])
        if profile["rules"].get("native_active") and not owner:
            return None
        preset = shared.current_preset(profile["rules"], directory=directory, league=snapshot["league"])
        if preset is None or owner:
            return None
        body, priced = cached_filter(snapshot, {**profile, "rules": preset["rules"]}, now)
        if not priced and target.is_file() and target.read_text(encoding="utf-8").startswith(shared.SHARED_HEADER):
            return None
        marker = f'{shared.SHARED_HEADER}{preset["revision"]}\n'
        return marker + body, preset
    except (OSError, ValueError, ArithmeticError) as error:
        logging.warning("Could not refresh the published Evi Market Adaptive rules. %s", error)
        return None


def rebuild_saved_filter(directory, league, *, queue_reload=False):
    """Apply saved market prices and current personal or shared rules."""
    with filter_publish_lock(SNAPSHOT_PATH.with_name("filter-publish.lock")):
        now = utc_now()
        snapshot = read_prior(SNAPSHOT_PATH)
        if snapshot.get("league") != league:
            snapshot = {"league": league, "updated": "", "prices": {}}
        profile = profile_for(read_settings(), league, snapshot)
        output, priced = cached_filter(snapshot, profile, now)
        check_required_sounds(output, directory)
        path = publish_managed_filters(directory, output, followed=compile_followed_preset(directory, snapshot, profile, now),
                                       use_personal=bool(profile["rules"].get("native_active"))
                                       or shared.publisher_for(directory, league))
        if queue_reload:
            request_filter_reload(path)
        atomic_write(REFRESH_STATUS_PATH, json.dumps({
            "mode": "ready" if priced else "currency only",
            "updated": now.isoformat(), "league": league,
        }))
        if snapshot.get("updated"):
            snapshot.pop("currency_allowlist", None)
            atomic_write(SNAPSHOT_PATH, json.dumps({**snapshot, **applied_policy(profile)}, ensure_ascii=False))
        return priced


def read_prior(path):
    try:
        snapshot = json.loads(path.read_text(encoding="utf-8"))
        return snapshot if isinstance(snapshot, dict) else {}
    except (OSError, ValueError):
        return {}


def keep_recent_filter(path, prior, league, now):
    try:
        age = now - datetime.fromisoformat(prior["updated"])
        with path.open(encoding="utf-8") as existing:
            policy, header = existing.readline().strip(), existing.readline()
        return (prior["league"] == league and prior["filter_policy"] == POLICY
                and timedelta(0) <= age < MAX_QUOTE_AGE
                and policy == POLICY and header.rstrip().endswith("| Currency, Loot and Gear"))
    except (OSError, KeyError, TypeError, ValueError):
        return False


def update_trade_samples(market, prior, now):
    """Keep a separate cadence for optional Trade comparisons and retain existing cohorts."""
    same_league = prior if prior.get("league") == market["league"] else {}
    stamp = same_league.get("trade_checked", "")
    try:
        recently_checked = timedelta(0) <= now - datetime.fromisoformat(stamp) < timedelta(minutes=29)
    except (TypeError, ValueError):
        recently_checked = False
    if recently_checked or paused_until("trade") > now.timestamp():
        market.update({key: same_league.get(key, {}) for key in ("base_opportunities", "craft_targets", "waystone_quote")})
        market["trade_checked"] = stamp
        return same_league.get("base_opportunity_cursor", 0), same_league.get("craft_target_cursor", 0)
    market["base_opportunities"], base_cursor = refresh_opportunities(market, same_league, now)
    market["craft_targets"], target_cursor = refresh_targets(market, same_league, now)
    market["waystone_quote"] = refresh_waystone(market, same_league, now)
    market["trade_checked"] = now.isoformat()
    return base_cursor, target_cursor


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--league", default=DEFAULT_LEAGUE)
    parser.add_argument("--cached", action="store_true", help="Apply saved settings without downloading market data")
    parser.add_argument("--queue-reload", action="store_true", help="Queue the cached filter for guarded in-game reload")
    parser.add_argument("--directory", type=Path, required=True)
    args = parser.parse_args()
    log_dir = Path(os.environ["LOCALAPPDATA"]) / "EviMarketFilter"
    log_dir.mkdir(exist_ok=True)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
        handlers=[RotatingFileHandler(log_dir / "refresh.log", maxBytes=128 * 1024, backupCount=2),
                  logging.StreamHandler()],
    )

    if args.queue_reload and not args.cached:
        parser.error("--queue-reload requires --cached")
    if args.cached:
        try:
            rebuild_saved_filter(args.directory, args.league, queue_reload=args.queue_reload)
        except (OSError, ValueError) as exc:
            logging.error("Local rebuild failed. %s", exc)
            return 1
        return 0
    output = args.directory / FILTER_NAME
    prior = read_prior(SNAPSHOT_PATH)
    profile, ruleset = None, {}
    try:
        same_league = prior if prior.get("league") == args.league else {}
        profile = profile_for(read_settings(), args.league, same_league)
        ruleset = profile["rules"]
        with bulk_samples() as collected:
            raw_prices, currencies, volumes, loot_names, exchange_ids, exchange_categories = fetch_prices(args.league)
            estimates, catalog = fetch_unique_prices(args.league, max(5, ruleset["unique_listings"]))
        sampled_at = received_at(collected, utc_now())
        loot_names.update(entry["base"] for entry in catalog if entry["category"] in TOOLTIP_STASH_CATEGORIES)
        if prior.get("league") == args.league:
            loot_names.update(name for name in prior.get("loot_names", ()) if name not in currencies)
            exchange_categories = {**prior.get("exchange_categories", {}), **exchange_categories}
        now = utc_now()
        prices = smooth_prices(raw_prices, prior, args.league, ruleset["smoothing"], now,
                               volumes, ruleset["volume"])
        raw_by_name = {name: str(price) for (name, level), price in raw_prices.items() if not level}
        ruleset = priced_pickup_rules(ruleset, raw_by_name)
        # Price smoothing is for the desktop catalog. Visibility uses the latest sample.
        loot_quotes = catalog_loot_prices(catalog, ruleset)
        unique_floor = max(Decimal(ruleset["resale_floor"]), Decimal(ruleset["unique_floor"]))
        unique_details = {
            name: {"low": str(quote.low) if quote.low is not None else None,
                   "high": str(quote.high) if quote.high is not None else None,
                   "action": unique_decision(quote, unique_floor),
                   "ordinary_sockets": quote.ordinary_sockets, "missing_price": quote.missing_price}
            for name, quote in estimates.items()
        }
        market = {"league": args.league, "raw_prices": raw_by_name, "exchange_ids": exchange_ids,
                  "exchange_categories": exchange_categories,
                  "base_resale_floor": ruleset["resale_floor"], "loot_names": sorted(loot_names),
                  "minimum_exchange_volume": ruleset["volume"]}
        base_cursor, target_cursor = update_trade_samples(market, prior, now)
        previous_raw = prior.get("raw_prices", {}) if prior.get("league") == args.league else {}
        changes = {name: previous_raw[name] for name, raw in raw_by_name.items()
                   if name in previous_raw and Decimal(raw) != Decimal(previous_raw[name])}
        if not changes and raw_by_name == previous_raw:
            changes = prior.get("changes", {})
        fresh_snapshot = {
            **market, "updated": sampled_at.isoformat(),
            "prices": {name: str(price) for (name, level), price in prices.items() if not level},
            "changes": changes, "craft_target_cursor": target_cursor,
            "base_opportunity_cursor": base_cursor,
            "item_prices": [[name, level, str(price)] for (name, level), price in
                            sorted(raw_prices.items())],
            "item_catalog": catalog, "catalog_loot_quotes": loot_quotes,
            "volumes": {name: str(volume) for (name, level), volume in volumes.items() if not level},
            "gem_volumes": {f"{name}:{level}": str(volume) for (name, level), volume in volumes.items() if level},
            "unique_bases": {name: item["high"] for name, item in unique_details.items()
                             if item["high"] is not None},
            "unique_details": unique_details,
            "currencies": sorted(currencies),
        }
        with filter_publish_lock(SNAPSHOT_PATH.with_name("filter-publish.lock")):
            latest = profile_for(read_settings(), args.league, fresh_snapshot)
            compiled, priced = cached_filter(fresh_snapshot, latest, now)
            if not priced:
                raise ValueError("Refreshed prices could not produce a current filter.")
            payload = json.dumps({**fresh_snapshot, **applied_policy(latest)}, ensure_ascii=False)
            check_required_sounds(compiled, args.directory)
            publish_managed_filters(args.directory, compiled,
                                    followed=compile_followed_preset(args.directory, fresh_snapshot, latest, now),
                                    use_personal=bool(latest["rules"].get("native_active"))
                                    or shared.publisher_for(args.directory, args.league))
            atomic_write(SNAPSHOT_PATH, payload)
            atomic_write(REFRESH_STATUS_PATH, json.dumps({"mode": "ready", "updated": utc_now().isoformat(),
                                                           "league": args.league, "operation": "market"}))
        logging.info("Refreshed %s for %s (%d exchange items and variants)",
                     output.name, args.league, len(prices))
        return 0
    except (OSError, ValueError, KeyError, ArithmeticError, subprocess.SubprocessError) as error:
        now = utc_now()
        mode = "last good"
        try:
            with filter_publish_lock(SNAPSHOT_PATH.with_name("filter-publish.lock")):
                prior = read_prior(SNAPSHOT_PATH)
                same_league = prior if prior.get("league") == args.league else {}
                if profile is not None:
                    profile = profile_for(read_settings(), args.league, same_league)
                    ruleset = profile["rules"]
                previous_policy = equipment_visibility({"equipment_visibility": prior.get("equipment_visibility", {})})
                previous_items = item_visibility({"item_visibility": prior.get("item_visibility", {})})
                changed_visibility = profile is not None and (
                    previous_policy != equipment_visibility(ruleset) or previous_items != item_visibility(ruleset)
                    or equipment_bases(prior) != equipment_bases(ruleset)
                    or drop_visibility(prior) != drop_visibility(ruleset)
                    or prior.get("rarity_thresholds", {}) != ruleset.get("rarity_thresholds", {})
                    or prior.get("pickup_floor", "") != ruleset.get("pickup_floor", "")
                    or minimum_market_rank(prior) != minimum_market_rank(ruleset)
                    or rarity_visibility(prior) != rarity_visibility(ruleset)
                    or appearance(prior) != appearance(ruleset)
                    or prior.get("native_filter_revision") != native_filter_revision(ruleset))
                if not keep_recent_filter(output, prior, args.league, now) or changed_visibility:
                    cached_profile = profile or {"rules": ruleset}
                    compiled, priced = cached_filter({"league": args.league, **same_league}, cached_profile, now)
                    check_required_sounds(compiled, args.directory)
                    followed = compile_followed_preset(args.directory, {"league": args.league, **same_league}, cached_profile, now)
                    publish_managed_filters(args.directory, compiled, followed=followed,
                                            use_personal=bool(cached_profile["rules"].get("native_active"))
                                            or shared.publisher_for(args.directory, args.league))
                    mode = "last good" if priced else "currency only"
                else:
                    followed = compile_followed_preset(args.directory, {"league": args.league, **same_league}, profile, now) if profile else None
                    publish_managed_filters(args.directory, output.read_text(encoding="utf-8"), followed=followed,
                                            use_personal=bool(ruleset.get("native_active"))
                                            or shared.publisher_for(args.directory, args.league))
                atomic_write(REFRESH_STATUS_PATH, json.dumps({"mode": mode, "updated": now.isoformat(),
                                                               "league": args.league, "operation": "market",
                                                               "reason": str(error)}))
        except (OSError, ValueError):
            logging.exception("Could not publish a safe fallback filter")
        logging.error("Refresh failed (%s). %s", mode, error)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
