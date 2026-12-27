"""Regression coverage for crafting decisions and market comparisons."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import unittest
from unittest.mock import Mock, patch

from evi_craft_advice import (
    CraftAssessment, actions, assess_craft, assess_exalt, best_preview, evaluate, exalt_scenarios, gamble,
    identified_cohort,
)
from evi_item_pricing import Item, Quote, parse_item
from evi_price_tooltip import craft_heading, lookup_hover


def snapshot():
    return {"updated": datetime.now(timezone.utc).isoformat(), "league": "Conquerors of Wraeclast",
            "raw_prices": {"Artificer's Orb": "0.10", "Scroll of Wisdom": "0.001",
                           "Greater Essence of the Body": "0.5", "Perfect Jeweller's Orb": "4"}}


def market(*amounts):
    return Quote("Fixture", "", "", tuple(sorted(map(Decimal, amounts))))


def boots():
    return parse_item("Item Class: Boots\nRarity: Magic\nFleet Reefsteel Greaves\n--------\n"
                      "Item Level: 80\n--------\n{ Prefix Modifier \"Fleet\" (Tier: 2) }\n"
                      "30(30-34)% increased Movement Speed")


class CraftAdviceTest(unittest.TestCase):
    def test_tooltip_colors_net_gain_and_keeps_gross_target_distinct(self):
        title, color = craft_heading(CraftAssessment("", "high", Decimal(250), Decimal(1250)), Decimal(25))
        self.assertIn("+10 div modeled", title)
        self.assertEqual(color, "#d07fff")
        title, color = craft_heading(CraftAssessment("", "potential", target_ask=Decimal(1250)), Decimal(25))
        self.assertIn("50 div low ask", title)
        self.assertEqual(color, "#ffffff")
        _, color = craft_heading(CraftAssessment("", "high", Decimal(2500)), Decimal(25))
        self.assertEqual(color, "#ff6570")
        self.assertEqual(craft_heading(CraftAssessment("", "potential"), Decimal(25))[0], "Craft candidate")

    def test_hover_uses_exact_craft_samples_even_when_general_price_is_thin(self):
        item = Item("Skill Gems", "Gem", "Spark", "Spark", level=20, quality=20, sockets=4)
        with patch("evi_price_tooltip.lookup_gear", return_value=market(999)), patch(
            "evi_price_tooltip.trade_catalog", return_value=[]
        ), patch("evi_price_tooltip.compare", side_effect=(market(*[2] * 5), market(*[9] * 5))) as compare:
            _, verdict = lookup_hover(item, snapshot(), True, (next(actions(item)),), Decimal(5), Decimal(1))
        self.assertEqual(verdict.gain, Decimal(3))
        self.assertEqual(compare.call_count, 2)

    def test_identification_cohort_uses_revealed_same_base_and_ilvl_without_hidden_tier(self):
        item = Item("Boots", "Rare", "Reefsteel Greaves", "Reefsteel Greaves",
                    item_level=80, unidentified=True, unidentified_tier=4)
        self.assertIn("Identify first", best_preview(item, snapshot(), Decimal(5)))
        self.assertEqual(tuple(actions(item)), ())
        query = identified_cohort(item, item.base)["query"]
        self.assertEqual(query["filters"]["type_filters"]["filters"]["ilvl"], {"min": 80})
        self.assertEqual(query["filters"]["misc_filters"]["filters"]["identified"], {"option": "true"})
        self.assertNotIn("unidentified_tier", query["filters"]["misc_filters"]["filters"])

    def test_advanced_copy_and_rarity_restrictions(self):
        item = boots()
        self.assertEqual(item.mods, ("30% increased Movement Speed",))
        self.assertEqual(item.affixes, ("prefix",))
        options = {craft.currency: craft for craft in actions(item)}
        self.assertIn("Orb of Augmentation", options)
        self.assertIn("Greater Essence of Insulation", options)
        self.assertNotIn("Greater Essence of Flames", options)
        self.assertNotIn("Orb of Chance", options)
        full = replace(item, rarity="Rare", affixes=("prefix",) * 3 + ("suffix",) * 3)
        self.assertNotIn("Exalted Orb", {craft.currency for craft in actions(full)})
        self.assertFalse(tuple(actions(replace(item, corrupted=True))))
        self.assertFalse(tuple(actions(replace(item, mirrored=True))))
        self.assertFalse(tuple(actions(replace(item, bound=True))))

    def test_rare_open_prefix_advice_survives_missing_prices_and_comparables(self):
        gloves = Item("Gloves", "Rare", "Rapture Vise", "Pauascale Gloves", item_level=55, sockets=1,
                      affixes=("prefix",) * 2 + ("suffix",) * 3)
        data = snapshot()
        data["raw_prices"]["Exalted Orb"] = "0.4"
        limit = Decimal(5)
        advice = best_preview(gloves, data, limit)
        self.assertIn("Exalt · prefix · 0.4c per try", advice)
        self.assertIn("0.4c per try", advice)
        self.assertIn("exceeds budget", best_preview(gloves, data, Decimal("0.3")))
        self.assertIn("orb price unavailable", best_preview(gloves, snapshot(), limit))
        self.assertNotIn("Exalt · prefix", best_preview(replace(gloves, visible_tooltip_only=True), data, limit))
        full = replace(gloves, affixes=("prefix",) * 3 + ("suffix",) * 3)
        self.assertIn("all affixes filled", best_preview(full, data, limit))
        unsocketed = replace(gloves, sockets=0)
        socket_craft = next(step for step in actions(unsocketed) if step.currency == "Artificer's Orb")
        with patch("evi_price_tooltip.lookup_gear", return_value=market()), patch(
            "evi_price_tooltip.trade_catalog", return_value=[]
        ), patch("evi_price_tooltip.compare", return_value=market()):
            _, result = lookup_hover(unsocketed, data, True, (socket_craft,), limit, Decimal(1))
        self.assertIsNone(result.gain)
        self.assertIn("Exalt · prefix", result.message)

    def test_exalt_forecast_preserves_item_and_reports_conditional_margin(self):
        item = Item("Gloves", "Rare", "Fixture Gloves", "Pauascale Gloves", item_level=55,
                    sockets=1, affixes=("prefix", "prefix", "suffix", "suffix"),
                    mods=("+57 to maximum Mana", "+16% to Fire Resistance"))
        data = snapshot()
        data["raw_prices"]["Exalted Orb"] = "0.4"
        definitions = [{"id": "explicit", "entries": [
            {"id": "mana", "text": "+# to maximum Mana"}, {"id": "fire", "text": "+#% to Fire Resistance"},
            {"id": "life", "text": "+# to maximum Life"}, {"id": "chaos", "text": "+#% to Chaos Resistance"},
        ]}]
        scenarios = exalt_scenarios(item, data, Decimal(5))
        self.assertEqual([row[2] for row in scenarios], ["80+ life", "12%+ chaos res"])
        compare = Mock(side_effect=(market(*[4] * 5), market(*[11] * 5), market(6, 7)))
        result = assess_exalt(item, item.base, scenarios, data, definitions, Decimal(5), Decimal(1), compare)
        self.assertIn("80+ life → 11c ask · +6.60c on hit · 20.0%", result.message)
        self.assertIn("12%+ chaos res · only 2 target sellers", result.message)
        self.assertIsNone(result.gain)
        args = [call.args for call in compare.call_args_list]
        self.assertEqual([call[3] for call in args], [2, 3, 3])
        view = args[1][1]["query"]
        self.assertEqual(view["filters"]["type_filters"]["filters"]["ilvl"], {"min": 55, "max": 55})
        self.assertEqual(view["filters"]["equipment_filters"]["filters"]["total_augment_sockets"], {"min": 1, "max": 1})
        self.assertEqual([row["id"] for row in view["stats"][0]["filters"]], ["mana", "fire", "life"])

        compare = Mock(side_effect=(market(1, 1), market(*[8] * 5), market()))
        result = assess_exalt(item, item.base, scenarios, data, definitions, Decimal(5), Decimal(1), compare)
        self.assertIn("2/5 current sellers", result.message)
        self.assertIn("80+ life · 8c goal ask", result.message)
        self.assertNotIn("hit rate needed", result.message)
        self.assertIsNone(result.gain)
        reference = compare.call_args_list[1].args
        self.assertIsNone(reference[3])
        self.assertEqual(reference[1]["query"]["filters"]["type_filters"]["filters"]["ilvl"], {"min": 55, "max": 60})
        self.assertEqual(len(reference[1]["query"]["stats"][0]["filters"]), 1)
        self.assertFalse(exalt_scenarios(replace(item, corrupted=True), data, Decimal(5)))
        only_suffix = replace(item, affixes=("prefix",) * 3 + ("suffix",))
        self.assertTrue(all(row[0] == "suffix" for row in exalt_scenarios(only_suffix, data, Decimal(5))))

    def test_essence_retains_existing_stat_and_requires_target_and_sample(self):
        item = boots()
        craft = next(step for step in actions(item) if step.currency == "Greater Essence of the Body")
        definitions = [{"id": "explicit", "entries": [
            {"id": "explicit.speed", "text": "#% increased Movement Speed"},
            {"id": "explicit.life", "text": "# to maximum Life"}]}]
        base = "Reefsteel Greaves"
        compare = Mock(side_effect=(market(2, 2, 2, 3, 3), market(4, 5, 5, 5, 6)))
        verdict = evaluate(item, base, craft, snapshot(), definitions, Decimal(5), Decimal(1), compare)
        self.assertIn("Consider crafting", verdict)
        self.assertIn("+2.50c", verdict)
        before, after = [call.args for call in compare.call_args_list]
        self.assertEqual(before[3], 1)
        self.assertEqual(after[3], 2)
        target = after[1]["query"]
        self.assertEqual(target["filters"]["type_filters"]["filters"]["rarity"], {"option": "rare"})
        self.assertEqual([stat["value"]["min"] for stat in target["stats"][0]["filters"]], [30.0, 100.0])
        compare = Mock(side_effect=(market(2, 2, 2, 3, 3), market(4, 5)))
        self.assertIn("thin", evaluate(item, base, craft, snapshot(), definitions, Decimal(5), Decimal(1), compare))
        compare = Mock(side_effect=(market(2, 2, 2, 3, 3), market(3, 3, 5, 5, 6)))
        self.assertIn("Sell as-is", evaluate(item, base, craft, snapshot(), definitions, Decimal(5), Decimal(1), compare))

    def test_jeweller_rule_exact_sockets_quality_and_budget(self):
        item = Item("Skill Gems", "Gem", "Spark", "Spark", level=20, quality=20, sockets=4)
        craft = next(actions(item))
        self.assertEqual(craft.currency, "Perfect Jeweller's Orb")
        compare = Mock(side_effect=(market(2, 2, 2, 3, 3), market(10, 10, 12, 12, 12)))
        self.assertIn("exceeds", evaluate(item, item.base, craft, snapshot(), [], Decimal(1), Decimal(1), compare))
        compare.assert_not_called()
        data = snapshot()
        data["updated"] = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        self.assertIn("older", evaluate(item, item.base, craft, data, [], Decimal(5), Decimal(1), compare))
        self.assertIn("Consider crafting", evaluate(item, item.base, craft, snapshot(), [],
                                                   Decimal(5), Decimal(1), compare))
        before, after = [call.args[1]["query"]["filters"] for call in compare.call_args_list]
        self.assertEqual(before["type_filters"]["filters"]["quality"], {"min": 20, "max": 20})
        self.assertEqual(before["misc_filters"]["filters"]["gem_sockets"], {"min": 4, "max": 4})
        self.assertEqual(after["misc_filters"]["filters"]["gem_sockets"], {"min": 5, "max": 5})

    def test_profit_tiers_require_sufficient_comparables_and_margin(self):
        item = Item("Skill Gems", "Gem", "Spark", "Spark", level=20, quality=20, sockets=4)
        craft = next(actions(item))
        for before, after, confidence in (
            (market(2, 2), market(8, 8), "potential"),
            (market(2, 2), market(4, 4), "review"),
            (market(*[2] * 5), market(*[9] * 5), "high"),
            (market(*[2] * 8), market(*[11] * 8), "extreme"),
            (market(*[2] * 7, 9), market(*[11] * 8), "high"),
            (market(*[2] * 8), market(*[6] * 8), "review"),
        ):
            with self.subTest(confidence=confidence, before=before.asks, after=after.asks):
                result = assess_craft(item, item.base, craft, snapshot(), [], Decimal(5), Decimal(1),
                                      Mock(side_effect=(before, after)))
                self.assertEqual(result.confidence, confidence)

        compare = Mock()
        result = assess_craft(replace(item, visible_tooltip_only=True), item.base, craft,
                              snapshot(), [], Decimal(5), Decimal(1), compare)
        self.assertEqual(result.confidence, "review")
        compare.assert_not_called()

    def test_gamble_reports_break_even_and_hover_preserves_price_on_failure(self):
        self.assertIn("40.0%", gamble(*map(Decimal, (3, 10, 0, 0, 1))))
        self.assertIn("even the successful outcome", gamble(*map(Decimal, (3, 4, 0, 1, 1))))
        item = boots()
        with patch("evi_price_tooltip.lookup_gear", return_value=market(1, 2, 3)), patch(
            "evi_price_tooltip.trade_catalog", side_effect=OSError("Throttle")
        ):
            quote, advice = lookup_hover(item, snapshot(), True, (next(actions(item)),), Decimal(5), Decimal(1))
        self.assertEqual(quote.asks, (1, 2, 3))
        self.assertIn("unavailable", advice.message)
        self.assertEqual(advice.confidence, "review")


if __name__ == "__main__":
    unittest.main()
