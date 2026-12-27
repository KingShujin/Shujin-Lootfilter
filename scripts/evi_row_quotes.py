"""Targeted market lookups for rows in the filter editor."""

from dataclasses import dataclass
from decimal import Decimal

from evi_base_opportunities import BASES, matches_listing
from evi_item_pricing import Item, comparable_query, compare
from evi_loot_policy import WAYSTONE_BASE, WAYSTONE_TIER
from evi_market_http import bulk_samples, received_at
from market_currency_settings import item_filter_identity, utc_now
from refresh_market_filter import fetch_overview, identities


@dataclass(frozen=True)
class Lookup:
    kind: str
    name: str
    categories: tuple = ()
    level: int = 0
    rarity: str = ""


def lookup_for(key, snapshot, game, requested_league=""):
    if not key or not snapshot.get("league") or (
        game == "PoE 1" and snapshot.get("league_request", "") != requested_league
    ):
        return None
    identity = item_filter_identity(key)
    if not identity:
        return None
    base, qualifier = identity
    if key.startswith(("unique:", "loot:")) and game == "PoE 2":
        rarity = "Unique" if key.startswith("unique:") else qualifier.removeprefix("Rarity ")
        categories = {
            row["category"] for row in snapshot.get("item_catalog", ())
            if row["base"] == base and (
                (row["category"] == "PrecursorTablets") == (rarity == "Normal")
            )
        }
        if categories:
            return Lookup("catalog", base, tuple(sorted(categories)), rarity=rarity)
    if key.startswith("base:") and game == "PoE 2" and any(base == row.name for row in BASES):
        return Lookup("base", base)
    if key == "waystone:15" and game == "PoE 2":
        return Lookup("waystone", WAYSTONE_BASE)
    if key.startswith("gem:"):
        return Lookup("exchange", base, ("UncutGems",), level=int(qualifier.rsplit(" ", 1)[1]))
    if qualifier is None:
        category = snapshot.get("exchange_categories", {}).get(base)
        if not category and base in snapshot.get("currencies", ()):
            category = "Currency"
        if category:
            return Lookup("exchange", base, (category,))
    return None


def chaos_rate(overview):
    core = overview["core"]
    value = Decimal(1 if core["primary"] == "chaos" else core["rates"]["chaos"])
    if not value.is_finite() or value <= 0:
        raise ValueError("The source did not provide a usable Chaos rate.")
    return value


def exchange_quote(lookup, overview, game):
    rate = chaos_rate(overview)
    if lookup.name == "Chaos Orb":
        return Decimal(1)
    if lookup.name == "Divine Orb":
        core = overview["core"]
        divisor = Decimal(1 if core["primary"] == "divine" else core["rates"]["divine"])
        return rate / divisor
    category = lookup.categories[0]
    matching_ids = {
        entry["id"] for entry in overview["items"]
        if (identities(category, entry["name"]) if game == "PoE 2" else (entry["name"], 0))
        == (lookup.name, lookup.level)
    }
    values = [Decimal(row["primaryValue"]) * rate for row in overview["lines"] if row["id"] in matching_ids]
    return min((price for price in values if price.is_finite() and price > 0), default=None)


def refresh_row_quote(lookup, snapshot, rules, game):
    """Read a single row's source for inspection. Full filter builds keep their own snapshot."""
    league = snapshot["league"]
    if lookup.kind == "exchange":
        with bulk_samples() as stamps:
            overview = fetch_overview(league, "exchange/current", lookup.categories[0],
                                      "poe1" if game == "PoE 1" else "poe2")
            value = exchange_quote(lookup, overview, game)
        detail = "Exchange quote per unit"
    elif lookup.kind == "catalog":
        values = []
        minimum = max(5, rules["unique_listings"]) if lookup.rarity == "Unique" else 5
        with bulk_samples() as stamps:
            for category in lookup.categories:
                overview = fetch_overview(league, "stash/current/item", category)
                rate = chaos_rate(overview)
                cohort = [row for row in overview["lines"]
                          if row.get("baseType") == lookup.name and row.get("corrupted") is False and
                          (lookup.rarity != "Normal" or row.get("variant") == "Normal")]
                if cohort and all(row.get("listingCount", 0) >= minimum for row in cohort):
                    values.extend(Decimal(row["primaryValue"]) * rate for row in cohort)
                elif cohort:
                    raise ValueError("The current listings are too thin for a reliable base quote.")
            value = min((price for price in values if price.is_finite() and price > 0), default=None)
        detail = "Low asking price across known variants"
    else:
        stamps = []
        if lookup.kind == "base":
            base = next(row for row in BASES if row.name == lookup.name)
            item = Item(base.item_class, "Normal", base.name, base.name, item_level=base.item_level, sockets=0)
            quote = compare(league, comparable_query(item, base.name, [], exact=True), snapshot, explicit_rows=0,
                            item_matches=lambda row: matches_listing(row, base, 0))
            detail = "Clean base as-is asking price"
        else:
            item = Item("Waystones", "Normal", WAYSTONE_BASE, WAYSTONE_BASE, waystone_tier=WAYSTONE_TIER)
            quote = compare(league, comparable_query(item, item.base, []), snapshot)
            detail = "Normal Tier 15 asking price"
        value = quote.value
    if value is None or not value.is_finite() or value <= 0:
        raise ValueError("No current comparable price for this item.")
    stamp = received_at(stamps, utc_now()).astimezone().strftime("%H:%M")
    return value, f"{detail} · checked {stamp}"
