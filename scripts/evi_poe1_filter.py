"""Local PoE 1 filter publishing and documented league exchange prices."""

from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
import json
import logging
import subprocess

from evi_market_http import MarketRateLimited, bulk_samples, received_at, request_json
from evi_native_filter import check_required_sounds
from market_currency_settings import (STATE_DIR, POE1_SLOTS, atomic_write, filter_publish_lock,
                                      profile_for, read_settings, revision, utc_now)
from refresh_market_filter import (FILTER_NAME, block, fetch_overview, market_rules, read_prior,
                                   publish_filter, render_filter, tier_style, identities)
from evi_loot_policy import CURRENCY, priced_pickup_rules


PROFILE = "PoE 1"
PRICES = STATE_DIR / "poe1-prices.json"
CATEGORIES = ("Currency", "Fragment", "DivinationCard", "Essence", "Scarab", "Oil", "Fossil",
              "Resonator", "DeliriumOrb", "Tattoo", "Omen")
EMPTY = {"league": "", "updated": "", "prices": {}}


def read_snapshot():
    return {**EMPTY, **read_prior(PRICES)}


def fetch_snapshot(download_leagues, overview=fetch_overview, league_request=""):
    leagues = download_leagues()
    options = [row["id"] for row in leagues if isinstance(row, dict) and isinstance(row.get("id"), str)]
    if league_request:
        league = next((name for name in options if name.casefold() == league_request.casefold()), None)
        if not league:
            raise ValueError(f"Unknown PoE 1 economy league. Available leagues: {', '.join(options)}")
    else:
        league = options[0] if options else None
    if not isinstance(league, str) or not league:
        raise ValueError("poe.ninja returned no active PoE 1 trade league.")
    prices, volumes, currency_names = {}, {}, set()
    exchange_categories = {}
    for category in CATEGORIES:
        try:
            data = overview(league, "exchange/current", category, "poe1")
            core = data["core"]
            reference = core["primary"]
            rates = core["rates"]
            chaos = Decimal(1 if reference == "chaos" else rates["chaos"])
            divine = chaos if reference == "divine" else chaos / Decimal(rates["divine"])
            if not all(rate.is_finite() and rate > 0 for rate in (chaos, divine)):
                raise ValueError(f"Invalid currency reference for {category}.")
            names = {row["id"]: identities(category, row["name"])[0] for row in data["items"]}
            for line in data["lines"]:
                if line["id"] not in names:
                    continue
                name = names[line["id"]]
                price = Decimal(line["primaryValue"]) * chaos
                volume = Decimal(line.get("volumePrimaryValue") or 0) * chaos
                if price.is_finite() and price > 0:
                    exchange_categories.setdefault(name, category)
                    prices[name] = min(price, prices.get(name, price))
                    if volume.is_finite() and volume >= 0:
                        volumes[name] = max(volume, volumes.get(name, 0))
            if category == "Currency":
                if len(prices) < 10:
                    raise ValueError("Incomplete PoE 1 currency sample.")
                prices.update({"Chaos Orb": Decimal(1), "Divine Orb": divine})
                currency_names = set(prices)
        except MarketRateLimited:
            raise
        except (OSError, ValueError, TypeError, KeyError, ArithmeticError, subprocess.SubprocessError):
            if category == "Currency":
                raise
            logging.warning("PoE 1 %s prices unavailable", category)
    quotes = {name: str(price) for name, price in prices.items()}
    return {"league": league, "league_request": league_request, "updated": utc_now().isoformat(), "prices": quotes,
            "volumes": {name: str(value) for name, value in volumes.items()},
            "currencies": sorted(currency_names), "exchange_categories": exchange_categories}


def download_leagues():
    return request_json("https://poe.ninja/poe1/api/economy/leagues", limit=65536, ttl=3600)


def cached_filter(snapshot, profile, now):
    rules = profile["rules"]
    priors = ""
    priced = False
    if snapshot.get("updated") and snapshot.get("league_request", "") == rules.get("poe1_league", ""):
        age = now - datetime.fromisoformat(snapshot["updated"])
        if timedelta(0) <= age < timedelta(hours=2):
            prices = {(name, 0): Decimal(price) for name, price in snapshot["prices"].items()}
            volumes = {(name, 0): Decimal(value) for name, value in snapshot.get("volumes", {}).items()}
            currency = set(snapshot.get("currencies", ()))
            try:
                effective = priced_pickup_rules(rules, snapshot["prices"])
            except ValueError:
                effective = None
            if effective is not None and ("Divine Orb", 0) in prices:
                if not effective.get("pickup_floor"):
                    floor = Decimal(effective["resale_floor"])
                    prices = {key: price for key, price in prices.items()
                              if key[0] == "Divine Orb" or key[0] not in currency or price >= floor}
                priors = market_rules(prices, effective, currency, volumes)
                priced = True
    defaults = block("Show", 'Class == "Stackable Currency" "Delve Stackable Socketable Currency" "Divination Cards" "Skill Gems" "Support Gems" "Maps"',
                     *tier_style(CURRENCY, 0)) + block("Show")
    league = rules.get("poe1_league") or (snapshot.get("league") if not snapshot.get("league_request") else None)
    label = f"PoE 1 · {league}" if league else "PoE 1"
    return render_filter(label, now, priors, currency_only=not priced, rules=rules,
                         slots=POE1_SLOTS, quest_classes=("Quest Items", "Pantheon Souls", "Cursed Ducat"),
                         defaults=defaults, snapshot=snapshot, game=PROFILE), priced


def publish(directory, *, refresh=False):
    snapshot = None
    if refresh:
        prior_profile = profile_for(read_settings(), PROFILE)
        league_request = prior_profile["rules"].get("poe1_league", "")
        with bulk_samples() as collected:
            snapshot = fetch_snapshot(download_leagues, league_request=league_request)
        snapshot["updated"] = received_at(collected, utc_now()).isoformat()
    with filter_publish_lock(PRICES.with_suffix(".lock")):
        profile = profile_for(read_settings(), PROFILE)
        if snapshot is not None and profile["rules"].get("poe1_league", "") != snapshot["league_request"]:
            raise ValueError("The PoE 1 league changed during refresh. Refresh prices again.")
        previous = read_snapshot()
        if snapshot is not None and previous["league"] == snapshot["league"]:
            snapshot["exchange_categories"] = {
                **previous.get("exchange_categories", {}), **snapshot.get("exchange_categories", {}),
            }
        data = snapshot if snapshot is not None else previous
        body, priced = cached_filter(data, profile, utc_now())
        check_required_sounds(body, directory)
        publish_filter(Path(directory) / FILTER_NAME, body)
        if snapshot is not None:
            atomic_write(PRICES, json.dumps({**snapshot, "settings_revision": revision(profile)}, ensure_ascii=False))
        return priced
