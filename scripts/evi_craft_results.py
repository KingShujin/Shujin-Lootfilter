"""Compare explicit before/after copies and retain local, confirmed craft results."""

from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
import json
from math import sqrt
import re
import sqlite3
from time import time
from uuid import uuid4

from evi_item_pricing import GAME_LINK, Item
from market_currency_settings import STATE_DIR


RESULTS = STATE_DIR / "craft-results.sqlite3"
NUMERIC = re.compile(r"[+-]?\d+(?:\.\d+)?")
UNSPECIFIED_STEPS = {"Advanced item copy", "Catalysts", "Distilled Emotions", "Perfect Essence",
                     "Reforging Bench", "Well of Souls"}


def roll_parts(line):
    text = GAME_LINK.sub(r"\1", " ".join(line.split()).strip()).casefold()
    values = tuple(Decimal(n) for n in NUMERIC.findall(text))
    return NUMERIC.sub("#", text), values


def hits(mods, target):
    if not target:
        return False
    key, minimum = roll_parts(target)
    return any(shape == key and len(values) == len(minimum)
               and all(rolled <= wanted if wanted < 0 else rolled >= wanted
                       for rolled, wanted in zip(values, minimum))
               for shape, values in map(roll_parts, mods))


def digest(values):
    return sha256(json.dumps(values, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def item_state(item):
    return (item.item_class, item.rarity, item.item_level, item.level, item.quality,
            item.sockets or 0, item.corrupted, item.mirrored, sorted(item.mods))


def fingerprint(item):
    return digest((item.name, item.base, item_state(item)))


@dataclass(frozen=True)
class Tracking:
    id: str
    league: str
    base: str
    before: Item
    currency: str
    effect: dict
    target: str
    protect: str

    @property
    def cohort(self):
        return digest((self.league, self.base, item_state(self.before), self.currency,
                       roll_parts(self.target)[0], self.target.casefold(), self.protect.casefold()))


@dataclass(frozen=True)
class Outcome:
    title: str
    body: str
    hit: bool


def arm(league, base, before, craft, target, protect):
    if (not league or before.unidentified or before.bound or before.mirrored or before.visible_tooltip_only
            or not (before.item_level or before.is_gem)):
        raise ValueError("Use a complete copy of an identified, craftable item in the active league.")
    if craft.currency in UNSPECIFIED_STEPS:
        raise ValueError("Select a specific supported currency so unlike crafts do not share a hit rate.")
    target = (target.strip() or craft.added_stat or "")
    if len(target) > 250:
        raise ValueError("Enter a single target modifier of up to 250 characters.")
    if not (target or craft.state):
        raise ValueError("Enter the exact modifier you want, including its minimum roll.")
    if target and hits(before.mods, target):
        raise ValueError("The item already meets that target. Set a higher roll or another modifier.")
    if protect and protect not in before.mods:
        raise ValueError("Pick a protected modifier from this item's current rolls.")
    return Tracking(uuid4().hex, league, base, before, craft.currency, craft.state or {}, target, protect)


def compare_roll(tracking, after, base):
    before = tracking.before
    if (base, after.item_class, after.item_level) != (tracking.base, before.item_class, before.item_level):
        raise ValueError("The copied item has a different base, class, or item level.")
    if after.unidentified or after.visible_tooltip_only:
        raise ValueError("Copy the full revealed item after the craft.")
    if item_state(before) == item_state(after):
        raise ValueError("No visible change. Verify the craft applied and copy the item again.")
    removed = tuple((Counter(before.mods) - Counter(after.mods)).elements())
    added = tuple((Counter(after.mods) - Counter(before.mods)).elements())
    protected = not tracking.protect or hits(after.mods, tracking.protect)
    effect_hit = all(getattr(after, key) == value for key, value in tracking.effect.items())
    target_hit = (hits(after.mods, tracking.target) if tracking.target else True) and effect_hit
    notes = [tracking.currency]
    if added:
        notes.append("Added: " + "; ".join(added[:3]))
    if removed:
        notes.append("Removed: " + "; ".join(removed[:3]))
    if (after.sockets or 0) != (before.sockets or 0):
        notes.append(f"Sockets: {before.sockets or 0} → {after.sockets or 0}")
    if after.corrupted and not before.corrupted:
        notes.append("Item corrupted")
    if tracking.target:
        notes.append("Target: " + tracking.target)
    if not protected:
        notes.append("Protected: " + tracking.protect)
        return Outcome("Protected roll lost", "\n".join(notes), False)
    return Outcome("Craft hit" if target_hit else "Target missed", "\n".join(notes), target_hit)


def _db(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    return sqlite3.connect(path, timeout=1)


def record(tracking, item, outcome, path=RESULTS):
    with closing(_db(path)) as connection, connection:
        connection.execute("""CREATE TABLE IF NOT EXISTS attempts (
            id TEXT PRIMARY KEY, league TEXT NOT NULL, cohort TEXT NOT NULL, fingerprint TEXT NOT NULL,
            created REAL NOT NULL, hit INTEGER NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL
        )""")
        connection.execute("CREATE INDEX IF NOT EXISTS recent_result ON attempts(league, fingerprint, created)")
        connection.execute("CREATE INDEX IF NOT EXISTS craft_cohort ON attempts(cohort)")
        connection.execute("INSERT OR IGNORE INTO attempts VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                           (tracking.id, tracking.league, tracking.cohort, fingerprint(item),
                            time(), outcome.hit, outcome.title, outcome.body))
        hits_count, attempts = connection.execute(
            "SELECT SUM(hit), COUNT(*) FROM attempts WHERE cohort = ?", (tracking.cohort,)
        ).fetchone()
    return hits_count, attempts


def observed_rate(hits_count, trials):
    if trials < 20:
        return f"{hits_count}/{trials} tracked hits on this setup. Rate withheld until 20 trials."
    rate = hits_count / trials
    z = 1.96
    middle = rate + z * z / (2 * trials)
    spread = z * sqrt((rate * (1 - rate) + z * z / (4 * trials)) / trials)
    scale = 1 + z * z / trials
    return (f"{hits_count}/{trials} tracked hits · {rate:.0%} observed "
            f"(95% interval {(middle - spread) / scale:.0%}–{(middle + spread) / scale:.0%}).")


def recent_result(league, item, path=RESULTS):
    if not league or not path.is_file() or item.visible_tooltip_only or item.on_ground:
        return None
    try:
        with closing(sqlite3.connect(path, timeout=0.05)) as connection:
            row = connection.execute("""SELECT title, body, hit FROM attempts
                WHERE league=? AND fingerprint=? AND created>=? ORDER BY created DESC LIMIT 1
                """, (league, fingerprint(item), time() - 3600)).fetchone()
    except sqlite3.Error:
        return None
    return Outcome(row[0], row[1], bool(row[2])) if row else None
