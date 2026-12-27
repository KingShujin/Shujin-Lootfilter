"""Regression coverage for family policy precedence, tiers and stale catalogs."""

from unittest import TestCase

from evi_drop_families import families, family_catalog
from evi_item_pricing import parse_item
from market_currency_settings import normalize_filter_rules, utc_now
from refresh_market_filter import cached_filter, render_filter, trace_filter
from evi_poe1_filter import cached_filter as poe1_cached_filter


class DropFamilyTests(TestCase):
    def setUp(self):
        self.snapshot = {
            "league": "Test", "prices": {"Breach Splinter": "10", "Chaos Orb": "1", "Abyssal Bone": "1",
                                        "Omen of Whittling": "100", "Greater Essence of Abrasion": "8"},
            "currencies": ["Chaos Orb"],
            "exchange_categories": {"Omen of Whittling": "Abyss", "Abyssal Bone": "Abyss",
                                    "Breach Splinter": "Breach"},
            "loot_names": ["Faded Crisis Fragment"],
        }

    def outcome(self, body, name, item_class="Stackable Currency", rarity="Currency", properties=""):
        raw = f"Item Class: {item_class}\nRarity: {rarity}\n{name}\n--------\n{properties}"
        return trace_filter(body, parse_item(raw), name, raw)[0]

    def test_omen_family_is_specific_and_individual_rule_wins(self):
        rules = normalize_filter_rules({
            "drop_visibility": {"omens": {"mode": "hide"}, "abyss": {"mode": "show"}},
            "item_visibility": {"Omen of Whittling": {"mode": "show"}},
        })
        body = render_filter("Test", utc_now(), rules=rules, snapshot=self.snapshot)
        self.assertIn("Omen of Whittling", family_catalog(self.snapshot, "PoE 2")["omens"])
        self.assertNotIn("Omen of Whittling", family_catalog(self.snapshot, "PoE 2")["abyss"])
        self.assertEqual(self.outcome(body, "Omen of Whittling", "Omen"), "Show")
        self.assertEqual(self.outcome(body, "Omen of Bartering", "Omen"), "Hide")
        self.assertEqual(self.outcome(body, "Abyssal Bone"), "Show")
        self.assertEqual(self.outcome(body, "Quest Item", "Quest Items", "Quest"), "Show")
        self.assertEqual(self.outcome(body, "Chaos Orb"), "Show")

    def test_stack_gate_works_with_stale_market_and_unknown_essence(self):
        rules = normalize_filter_rules({
            "drop_visibility": {"essences": {"mode": "stack", "minimum": 4},
                                "breach": {"mode": "hide"}},
        })
        body, priced = cached_filter(self.snapshot, {"rules": rules}, utc_now())
        self.assertFalse(priced)
        self.assertEqual(self.outcome(body, "Greater Essence of Abrasion", properties="Stack Size: 3/20"), "Hide")
        self.assertEqual(self.outcome(body, "Greater Essence of Abrasion", properties="Stack Size: 4/20"), "Show")
        self.assertEqual(self.outcome(body, "Essence of Something New", properties="Stack Size: 1/20"), "Hide")
        self.assertEqual(self.outcome(body, "Breach Splinter", properties="Stack Size: 20/300"), "Hide")

    def test_game_specific_tier_gate_has_no_other_game_directives(self):
        rules = normalize_filter_rules({"drop_visibility": {
            "waystones": {"mode": "tier", "minimum": 12}, "maps": {"mode": "tier", "minimum": 12},
        }})
        poe2, _ = cached_filter(self.snapshot, {"rules": rules}, utc_now())
        poe1, _ = poe1_cached_filter(self.snapshot, {"rules": rules}, utc_now())
        self.assertNotIn("WaystoneTier", poe1)
        self.assertNotIn("MapTier", poe2)
        for text, name, cls, tier_field in (
            (poe1, "Dunes Map", "Maps", "Map Tier"), (poe2, "Waystone (Tier 12)", "Waystones", "Waystone Tier"),
        ):
            for tier, expected in ((11, "Hide"), (12, "Show")):
                self.assertEqual(self.outcome(text, name, cls, "Normal", f"{tier_field}: {tier}"), expected)

    def test_invalid_modes_and_types_refused(self):
        for key, rule in (("gems", {"mode": "stack", "minimum": 2}),
                          ("omens", {"mode": "tier", "minimum": 2}),
                          ("essences", {"mode": "stack", "minimum": 0}),
                          ("bad-name", {"mode": "hide"})):
            with self.subTest(key=key), self.assertRaises(ValueError):
                normalize_filter_rules({"drop_visibility": {key: rule}})

    def test_gold_migrates_to_the_individual_rule(self):
        old = {"drop_visibility": {"gold": {"mode": "stack", "minimum": 25}, "omens": {"mode": "hide"}},
               "item_visibility": {"Gold": {"mode": "auto", "style": {"font": 40}}}}
        rules = normalize_filter_rules(old, self.snapshot)
        self.assertEqual(rules["drop_visibility"], {"omens": {"mode": "hide"}})
        self.assertEqual(rules["item_visibility"]["Gold"], {"mode": "stack", "minimum": 25, "style": {"font": 40}})
        for game in ("PoE 1", "PoE 2"):
            self.assertNotIn("gold", {family.key for family in families(game)})
            self.assertFalse(any("Gold" in group for group in family_catalog(self.snapshot, game).values()))
        for renderer, source in ((cached_filter, self.snapshot), (poe1_cached_filter, self.snapshot)):
            body, _ = renderer(source, {"rules": old}, utc_now())
            self.assertEqual(self.outcome(body, "Gold", "Gold", properties="Stack Size: 24/100"), "Hide")
            self.assertEqual(self.outcome(body, "Gold", "Gold", properties="Stack Size: 25/100"), "Show")
        rules = normalize_filter_rules({**old, "item_visibility": {"Gold": {"mode": "never"}}}, self.snapshot)
        self.assertEqual(rules["item_visibility"]["Gold"], {"mode": "never"})
        rules = normalize_filter_rules({**old, "pickup_floor": "1c"}, self.snapshot)
        body, _ = cached_filter(self.snapshot, {"rules": rules}, utc_now())
        self.assertEqual(self.outcome(body, "Gold", "Gold", properties="Stack Size: 24/100"), "Hide")
        self.assertEqual(self.outcome(body, "Gold", "Gold", properties="Stack Size: 25/100"), "Show")
        for gold in ({}, {"Gold": {"mode": "stack", "minimum": 0}}):
            default = normalize_filter_rules({"pickup_floor": "1c", "item_visibility": gold})
            for renderer in (cached_filter, poe1_cached_filter):
                body, _ = renderer(self.snapshot, {"rules": default}, utc_now())
                self.assertEqual(self.outcome(body, "Gold", "Gold", properties="Stack Size: 1/100"), "Show")
        with self.assertRaises(ValueError):
            normalize_filter_rules({"item_visibility": {"Chaos Orb": {"mode": "stack", "minimum": 0}}})
