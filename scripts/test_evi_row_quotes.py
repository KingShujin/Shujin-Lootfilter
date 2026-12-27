"""Targeted price coverage for the Market items context menu."""

from decimal import Decimal
from unittest import TestCase
from unittest.mock import patch

from evi_row_quotes import Lookup, lookup_for, refresh_row_quote


class RowQuoteTests(TestCase):
    def test_exchange_uses_only_the_selected_gem_level_and_category(self):
        key = "gem:Uncut Skill Gem:20"
        sample = {"league": "Test", "item_prices": [], "currencies": []}
        lookup = lookup_for(key, sample, "PoE 2")
        data = {"core": {"primary": "divine", "rates": {"chaos": "100"}},
                "items": [{"id": "19", "name": "Uncut Skill Gem (Level 19)"},
                          {"id": "20", "name": "Uncut Skill Gem (Level 20)"}],
                "lines": [{"id": "19", "primaryValue": "0.09"}, {"id": "20", "primaryValue": "0.31"}]}
        with patch("evi_row_quotes.fetch_overview", return_value=data) as fetch:
            amount, _ = refresh_row_quote(lookup, sample, {}, "PoE 2")
        self.assertEqual(amount, Decimal(31))
        fetch.assert_called_once_with("Test", "exchange/current", "UncutGems", "poe2")

    def test_poe1_mismatch_and_unknown_base_do_not_get_a_targeted_lookup(self):
        sample = {"league": "Standard", "league_request": "Standard", "currencies": ["Chaos Orb"]}
        self.assertIsNone(lookup_for("Chaos Orb", sample, "PoE 1", "Hardcore"))
        self.assertIsNone(lookup_for("Unpriced Base", sample, "PoE 1", "Standard"))
        self.assertEqual(lookup_for("Chaos Orb", sample, "PoE 1", "Standard").categories, ("Currency",))

    def test_catalog_does_not_mix_rare_and_unique_quotes(self):
        sample = {"league": "Test", "item_catalog": [
            {"base": "Abyss Tablet", "category": "PrecursorTablets"},
            {"base": "Abyss Tablet", "category": "UniqueTablets"}]}
        lookup = lookup_for("loot:Abyss Tablet (Normal)", sample, "PoE 2")
        self.assertEqual(lookup, Lookup("catalog", "Abyss Tablet", ("PrecursorTablets",), rarity="Normal"))
        rows = {"core": {"primary": "divine", "rates": {"chaos": "100"}}, "lines": [
            {"baseType": "Abyss Tablet", "variant": "Rare", "corrupted": False,
             "primaryValue": "1", "listingCount": 55},
            {"baseType": "Abyss Tablet", "variant": "Normal", "corrupted": False,
             "primaryValue": "0.25", "listingCount": 25},
        ]}
        with patch("evi_row_quotes.fetch_overview", return_value=rows):
            value, _ = refresh_row_quote(lookup, sample, {"unique_listings": 10}, "PoE 2")
        self.assertEqual(value, Decimal(25))
