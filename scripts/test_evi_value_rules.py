"""Regression coverage for configurable rank thresholds and currency value gates."""

from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from evi_item_pricing import parse_item
from evi_loot_policy import CURRENCY, GEAR, LOOT, RARITIES, item_value_gate, rarity_thresholds, tier_index
from evi_poe1_filter import cached_filter as poe1_filter
from market_currency_settings import normalize_filter_rules, utc_now
from refresh_market_filter import (base_rules, block, cached_filter, catalog_loot_rules, market_rules, render_filter, tier_style,
                                   trace_filter, waystone_rules)


class ValueRulesTests(TestCase):
    def setUp(self):
        self.now = utc_now()
        self.name = "Orb of Transmutation"
        self.snapshot = {"updated": self.now.isoformat(), "league": "Test",
                         "prices": {self.name: "0.5", "Chaos Orb": "1", "Divine Orb": "100"},
                         "raw_prices": {self.name: "0.4", "Chaos Orb": "1", "Divine Orb": "100"},
                         "currencies": [self.name, "Chaos Orb", "Divine Orb"],
                         "volumes": {self.name: "50"}}
        self.rules = normalize_filter_rules({
            "rarity_thresholds": {CURRENCY: ["2 c", "5c", "20c", "1 div"],
                                  LOOT: ["1c", "2c", "3c", "4c"], GEAR: ["1c", "2c", "3c", "4c"]},
            "drop_visibility": {"currency": {"mode": "hide"}},
            "item_visibility": {self.name: {"mode": "value", "value": "5c"}}})

    def trace(self, output, name, count):
        text = f"Item Class: Stackable Currency\nRarity: Currency\n{name}\n--------\nStack Size: {count}/40"
        return trace_filter(output, parse_item(text), name, text)

    def test_minimum_uses_raw_unit_price_and_tier_styles(self):
        gate = item_value_gate(self.name, "5c", self.snapshot, self.now, self.rules, "PoE 2")
        self.assertEqual(gate[0], 13)
        self.assertEqual(gate[1], Decimal("0.4"))
        priced = block("Show", 'Class == "Stackable Currency"', *tier_style(CURRENCY, 4))
        output = render_filter("Test", self.now, priced, rules=self.rules, snapshot=self.snapshot)
        self.assertEqual(self.trace(output, self.name, 12)[0], "Hide")
        action, _, _, styles = self.trace(output, self.name, 13)
        self.assertEqual(action, "Show")
        self.assertTrue(styles["SetTextColor"].startswith(RARITIES[2].text))
        self.assertEqual(self.trace(output, "Chaos Orb", 13)[0], "Hide")
        self.assertEqual(tier_index(GEAR, Decimal(3), Decimal(100), self.rules), 3)
        self.assertEqual(tier_index(LOOT, Decimal(4), Decimal(100), self.rules), 4)

    def test_price_refresh_recalculates_and_poe1_blocks_other_league(self):
        snapshot = {**self.snapshot, "raw_prices": {**self.snapshot["raw_prices"], self.name: "1"}}
        revised = item_value_gate(self.name, "5c", snapshot, self.now, self.rules, "PoE 2")
        self.assertEqual(revised[0], 5)
        self.assertEqual(item_value_gate(self.name, "0.01d", snapshot, self.now, self.rules, "PoE 2")[0], 1)
        profile = {"rules": {**self.rules, "poe1_league": "Standard"}}
        mismatch, _ = poe1_filter(snapshot, profile, self.now)
        self.assertEqual(self.trace(mismatch, self.name, 40)[0], "Hide")
        match, _ = poe1_filter({**snapshot, "league_request": "Standard"}, profile, self.now)
        self.assertEqual(self.trace(match, self.name, 5)[0], "Show")

    def test_unusable_quotes_fail_closed_even_with_imported_show(self):
        rules = {**self.rules, "native_filters": {"all.filter": "Show\n"}, "native_active": "all.filter"}
        for snapshot, now in (
            (self.snapshot, self.now + timedelta(hours=2)), ({**self.snapshot, "volumes": {self.name: "0.3"}}, self.now),
            ({**self.snapshot, "raw_prices": {self.name: "NaN"}}, self.now),
            ({**self.snapshot, "raw_prices": {"Divine Orb": "100"}}, self.now),
        ):
            with self.subTest(snapshot=snapshot):
                output = render_filter("Test", now, rules=rules, snapshot=snapshot)
                self.assertEqual(self.trace(output, self.name, 40)[0], "Hide")

    def test_threshold_validation_and_canonical_presets(self):
        self.assertEqual(self.rules["rarity_thresholds"][CURRENCY], ["2c", "5c", "20c", "1d"])
        self.assertEqual(normalize_filter_rules(self.rules), self.rules)
        for limits in (["5c", "2c", "20c", "2d"], ["0c", "2c", "3c", "4c"],
                       ["5c", "0.01d", "20c", "2d"], ["5c", "oops", "50c", "2d"]):
            with self.subTest(limits=limits), self.assertRaises(ValueError):
                rarity_thresholds({"rarity_thresholds": {CURRENCY: limits}}, Decimal(100))

    def test_blue_floor_and_equipment_exceptions(self):
        rules = normalize_filter_rules({
            "minimum_market_rank": 1,
            "equipment_visibility": {"rings": ["Unique"], "belts": ["Normal"]},
            "equipment_bases": {"belts": ["Heavy Belt", "Utility Belt"]},
        })
        market = market_rules({("Chaos Orb", 0): Decimal(1), ("Divine Orb", 0): Decimal(100)},
                              rules, {"Chaos Orb", "Divine Orb"}, {})
        market += catalog_loot_rules({"Unique": {"Cheap Relic": "8", "Expensive Relic": "101"}},
                                     Decimal(100), rules)
        market += waystone_rules({}, self.now, Decimal(100), rules)
        output = render_filter("Test", self.now, market, rules=rules)
        self.assertEqual(self.trace(output, "Chaos Orb", 4)[0], "Hide")
        self.assertEqual(self.trace(output, "Chaos Orb", 5)[0], "Show")
        fallback = render_filter("Test", self.now, rules=rules, currency_only=True)
        for cls, rarity, name, expected in (
            ("Rings", "Unique", "Gold Ring", "Show"),
            ("Rings", "Normal", "Gold Ring", "Hide"),
            ("Belts", "Normal", "Heavy Belt", "Show"),
            ("Belts", "Normal", "Utility Belt", "Show"),
            ("Belts", "Normal", "Runemastered Heavy Belt", "Hide"),
            ("Belts", "Magic", "Utility Belt", "Hide"),
            ("Skill Gems", "Gem", "Spark", "Hide"),
        ):
            title = "Name\n" + name if rarity == "Unique" else name
            raw = f"Item Class: {cls}\nRarity: {rarity}\n{title}\n--------"
            for result in (output, fallback):
                self.assertEqual(trace_filter(result, parse_item(raw), name, raw)[0], expected)
        self.assertNotIn("Cheap Relic", output)
        self.assertIn("Expensive Relic", output)
        self.assertNotIn("WaystoneTier", output)

    def test_protected_values_bypass_item_family_and_slot_hides(self):
        rules = normalize_filter_rules({
            "item_visibility": {"Chaos Orb": {"mode": "hide"}},
            "equipment_visibility": {"rings": []},
            "drop_visibility": {"currency": {"mode": "hide"}},
        })
        market = market_rules({("Chaos Orb",0): Decimal(1), ("Divine Orb",0): Decimal(100)},
                              rules, {"Chaos Orb","Divine Orb"}, {})
        market += catalog_loot_rules({"Unique": {"Test Ring": "120"}}, Decimal(100), rules)
        output = render_filter("Test", self.now, market, rules=rules, snapshot=self.snapshot)
        self.assertEqual(self.trace(output, "Chaos Orb", 4)[0], "Hide")
        self.assertEqual(self.trace(output, "Chaos Orb", 5)[0], "Show")
        self.assertEqual(self.trace(output, "Divine Orb", 1)[0], "Show")
        raw = "Item Class: Rings\nRarity: Unique\nNamed ring\nTest Ring\n--------"
        self.assertEqual(trace_filter(output, parse_item(raw), "Test Ring", raw)[0], "Show")

    def test_validated_craft_bypasses_hide_even_below_custom_tier(self):
        rules = normalize_filter_rules({
            "minimum_market_rank": 1,
            "rarity_thresholds": {"Gear": ["2d", "5d", "10d", "20d"]},
            "item_visibility": {"base:Soldier Cuirass": {"mode": "hide"}},
        })
        appraised = SimpleNamespace(gain=Decimal(110), sale_ask=Decimal(20), sellers=6)
        with patch("refresh_market_filter.opportunity",
                   side_effect=lambda base, *_: appraised if base.name == "Soldier Cuirass" else None):
            market = base_rules({}, rules, self.now, Decimal(100))
        body = render_filter("Test", self.now, market, rules=rules)
        raw = "Item Class: Body Armours\nRarity: Normal\nSoldier Cuirass\n--------\nItem Level: 100\n"
        self.assertEqual(trace_filter(body, parse_item(raw), "Soldier Cuirass", raw)[0], "Show")
        self.assertEqual(trace_filter(body, parse_item(raw + "Corrupted"), "Soldier Cuirass", raw + "Corrupted")[0], "Hide")

    def test_requested_bases_bypass_hides_but_respect_explicit_rarities(self):
        rules = normalize_filter_rules({
            "minimum_market_rank": 1,
            "rarity_visibility": {"Normal": "hide"},
            "equipment_visibility": {"belts": ["Normal"]},
            "equipment_bases": {"belts": ["Heavy Belt"], "boots": ["Silk Slippers"]},
            "item_visibility": {"Heavy Belt": {"mode": "hide"}, "base:Silk Slippers": {"mode": "hide"}},
        })
        for minimum in (0, 1):
            body = render_filter("Test", self.now, currency_only=True, rules={**rules, "minimum_market_rank": minimum})
            for cls, base, rarity, expected in (
                ("Belts", "Heavy Belt", "Normal", "Show"),
                ("Belts", "Heavy Belt", "Magic", "Hide"),
                ("Belts", "Runemastered Heavy Belt", "Normal", "Hide"),
                ("Boots", "Silk Slippers", "Normal", "Show"),
            ):
                raw = f"Item Class: {cls}\nRarity: {rarity}\n{base}\n--------"
                self.assertEqual(trace_filter(body, parse_item(raw), base, raw)[0], expected)

    def test_legacy_currency_rules_become_individual_visibility(self):
        market = {**self.snapshot, "currencies": ["Regal Orb", "Chaos Orb", "Mirror of Kalandra"],
                  "exchange_categories": {"New Currency": "Currency", "Essence of Abrasion": "Essence"}}
        rules = normalize_filter_rules({
            "minimum_market_rank": 1, "currency_allowlist": ["regal orb", "Chaos Orb"],
            "item_visibility": {"Regal Orb": {"mode": "hide", "style": {"font": 40}},
                                "Essence of Abrasion": {"mode": "hide"}},
        }, market)
        self.assertNotIn("currency_allowlist", rules)
        items = rules["item_visibility"]
        self.assertEqual(items["Regal Orb"], {"mode": "show", "style": {"font": 40}})
        self.assertEqual(items["New Currency"], {"mode": "never"})
        self.assertEqual(normalize_filter_rules(rules, market), rules)
        valued = market_rules({("Mirror of Kalandra", 0): Decimal(1000), ("Divine Orb", 0): Decimal(100),
                               ("Essence of Abrasion", 0): Decimal(120)}, rules,
                              {"Mirror of Kalandra", "Divine Orb"}, {("Essence of Abrasion", 0): Decimal(100),
                                                                    ("Mirror of Kalandra", 0): Decimal(100)})

        def check(expected_mirror):
            output = render_filter("Test", self.now, valued, rules=rules, snapshot=market)
            for name, expected in (("Mirror of Kalandra", expected_mirror), ("Regal Orb", "Show"),
                                   ("Chaos Orb", "Show"), ("Gold", "Hide"), ("Essence of Abrasion", "Show")):
                self.assertEqual(self.trace(output, name, 1)[0], expected, name)

        check("Hide")
        items["Mirror of Kalandra"]["mode"] = "hide"
        check("Show")

    def test_exalted_pickup_floor_controls_all_priced_stacks(self):
        rules = normalize_filter_rules({
            "pickup_floor": "1 Exalt", "minimum_market_rank": 4, "resale_floor": "20", "unique_floor": "30",
            "equipment_bases": {"belts": ["Heavy Belt"]},
            "item_visibility": {
                "Lesser Jeweller's Orb": {"mode": "show", "style": {"font": 40}},
                "Scroll of Wisdom": {"mode": "never"},
            },
        })
        self.assertEqual(rules["pickup_floor"], "1ex")
        prices = {"Divine Orb": "100", "Chaos Orb": "1", "Exalted Orb": "0.075",
                  "Lesser Jeweller's Orb": "0.025", "Flesh Catalyst": "0.03", "Scroll of Wisdom": "0.025"}
        snapshot = {**self.snapshot, "prices": prices, "currencies": [name for name in prices if name != "Flesh Catalyst"],
                    "volumes": dict.fromkeys(prices, "100")}
        profile = {"rules": rules}

        def compile_prices():
            snapshot["item_prices"] = [(name, 0, value) for name, value in prices.items()]
            return cached_filter(snapshot, profile, self.now)

        body, priced = compile_prices()
        self.assertTrue(priced)
        for name in ("Lesser Jeweller's Orb", "Flesh Catalyst"):
            self.assertEqual(self.trace(body, name, 2)[0], "Hide", name)
            self.assertEqual(self.trace(body, name, 3)[0], "Show", name)
        self.assertEqual(self.trace(body, "Lesser Jeweller's Orb", 3)[3]["SetFontSize"], "40")
        self.assertEqual(self.trace(body, "Scroll of Wisdom", 40)[0], "Hide")
        self.assertEqual(self.trace(body, "Exalted Orb", 1)[0], "Show")
        belt = "Item Class: Belts\nRarity: Normal\nHeavy Belt"
        self.assertEqual(trace_filter(body, parse_item(belt), "Heavy Belt", belt)[0], "Hide")

        prices["Exalted Orb"] = "0.10"
        body, priced = compile_prices()
        self.assertTrue(priced)
        self.assertEqual(self.trace(body, "Lesser Jeweller's Orb", 3)[0], "Hide")
        self.assertEqual(self.trace(body, "Lesser Jeweller's Orb", 4)[0], "Show")
        del prices["Exalted Orb"]
        body, priced = compile_prices()
        self.assertFalse(priced)
        self.assertEqual(self.trace(body, "Chaos Orb", 40)[0], "Hide")
        self.assertEqual(poe1_filter({**snapshot, "league_request": ""}, profile, self.now)[1], False)
        profile["rules"] = normalize_filter_rules({**rules, "pickup_floor": ""})
        body, priced = compile_prices()
        self.assertTrue(priced)
        self.assertEqual(self.trace(body, "Lesser Jeweller's Orb", 1)[0], "Show")
