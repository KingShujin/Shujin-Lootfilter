"""Regression coverage for drop candidates and verified roll changes."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from evi_base_opportunities import BASES, SOCKET_CURRENCY, opportunity, refresh_opportunities
from evi_craft_advice import Craft, actions
from evi_craft_results import arm, compare_roll, observed_rate, recent_result, record
from evi_item_pricing import Item, Quote
from market_currency_settings import DEFAULT_RULES
from refresh_market_filter import base_rules


NOW = datetime(2026, 12, 23, tzinfo=timezone.utc)
BASE = BASES[0]
LEAGUE = "Fixture"
MARKET = {"league": LEAGUE, "raw_prices": {"Divine Orb": "25", SOCKET_CURRENCY: "1"}}


def sample(*asks):
    return Quote("", "", "", tuple(map(Decimal, asks)))


class OpportunityTests(TestCase):
    def test_quote_scope_and_priced_actions(self):
        compare = Mock(side_effect=(sample(5, 6, 7, 8, 9), sample(40, 41, 42, 43, 44)))
        rows, cursor = refresh_opportunities(MARKET, {}, NOW, compare)
        self.assertEqual(cursor, 1)
        before, after = compare.call_args_list
        self.assertEqual(before.args[1]["query"]["filters"]["equipment_filters"]["filters"],
                         {"total_augment_sockets": {"min": 0, "max": 0}})
        self.assertEqual(after.args[1]["query"]["filters"]["equipment_filters"]["filters"],
                         {"total_augment_sockets": {"min": 1, "max": 1}})
        guard = after.kwargs["item_matches"]
        listing = {"frameType": 0, "identified": True, "ilvl": 82, "sockets": [{}]}
        self.assertTrue(guard(listing))
        self.assertFalse(guard({**listing, "socketedItems": [{}]}))
        self.assertFalse(guard({**listing, "frameType": 2}))
        snapshot = {**MARKET, "base_opportunities": rows}
        candidate = opportunity(BASE, snapshot, NOW)
        self.assertEqual(candidate.gain, 32)
        self.assertEqual(candidate.spread_support, 1)
        self.assertIn("Socket craft", base_rules(snapshot, DEFAULT_RULES, NOW, Decimal(25)))
        self.assertEqual(base_rules(snapshot, DEFAULT_RULES, NOW + timedelta(hours=3), Decimal(25)), "")

    def test_thin_and_low_margin_quotes_cannot_create_craft_rule(self):
        snapshot = {**MARKET, "base_opportunities": {
            BASE.name: {"updated": NOW.isoformat(), "before": [6] * 5, "after": [1000]}}}
        self.assertIsNone(opportunity(BASE, snapshot, NOW).gain)
        self.assertIn("Sell as-is", base_rules(snapshot, DEFAULT_RULES, NOW, Decimal(25)))
        snapshot["base_opportunities"][BASE.name]["after"] = [30] * 5
        self.assertIsNone(opportunity(BASE, snapshot, NOW).gain)
        thin = Mock(return_value=sample(5, 6))
        refreshed, _ = refresh_opportunities(MARKET, {}, NOW, thin)
        self.assertEqual(refreshed, {})
        thin.assert_called_once()

    def test_artificer_excludes_caster_weapons(self):
        wand = Item("Wands", "Normal", "Dueling Wand", "Dueling Wand", item_level=82)
        self.assertNotIn(SOCKET_CURRENCY, {entry.currency for entry in actions(wand)})


class ResultTests(TestCase):
    def setUp(self):
        self.before = Item("Boots", "Rare", "Fixture Pace", "Tasalian Greaves", item_level=82,
                           mods=("35% increased Movement Speed", "+90 to maximum Life"))
        self.craft = Craft("Chaos Orb", "Replace a modifier", "Random")
        self.track = arm(LEAGUE, self.before.base, self.before, self.craft,
                         "+20% to Chaos Resistance", self.before.mods[0])

    def test_target_hit_protected_loss_and_no_change(self):
        success = replace(self.before, mods=(self.before.mods[0], "+23% to Chaos Resistance"))
        self.assertTrue(compare_roll(self.track, success, success.base).hit)
        failure = replace(self.before, mods=("30% increased Movement Speed", "+23% to Chaos Resistance"))
        verdict = compare_roll(self.track, failure, failure.base)
        self.assertEqual(verdict.title, "Protected roll lost")
        self.assertFalse(verdict.hit)
        with self.assertRaisesRegex(ValueError, "No visible change"):
            compare_roll(self.track, self.before, self.before.base)
        with self.assertRaisesRegex(ValueError, "different base"):
            compare_roll(self.track, success, "Other")

    def test_socket_result_and_record_persist_without_double_counting(self):
        step = Craft(SOCKET_CURRENCY, "Add a socket", "Guaranteed socket", {"sockets": 1})
        track = arm(LEAGUE, self.before.base, self.before, step, "", "")
        after = replace(self.before, sockets=1)
        outcome = compare_roll(track, after, after.base)
        self.assertIn("Sockets: 0 → 1", outcome.body)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "results.sqlite3"
            self.assertIsNone(recent_result(LEAGUE, after, path))
            self.assertEqual(record(track, after, outcome, path), (1, 1))
            self.assertEqual(record(track, after, outcome, path), (1, 1))
            self.assertEqual(recent_result(LEAGUE, after, path), outcome)
            self.assertIsNone(recent_result("Other", after, path))
            self.assertIsNone(recent_result(LEAGUE, self.before, path))
        self.assertIn("withheld", observed_rate(1, 1))
        self.assertIn("95% interval", observed_rate(15, 20))
