"""Price catalog, item parsing, and trade query regressions."""

from decimal import Decimal
from subprocess import CompletedProcess
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from evi_market_http import RESPONSE_BOUNDARY
from evi_item_pricing import (
    TradeRateLimited, ask_prices, canonical_base, comparable_query, download_json, parse_item,
    quote_item, stats_choices,
)
from evi_price_tooltip import Popup, Watcher, decode_hover, lookup_gear, nearby, popup_position, read_hover


FIXTURE = {
    "league": "Conquerors of Wraeclast",
    "raw_prices": {"Exalted Orb": "0.08", "Chaos Orb": "1"},
    "item_prices": [["Exalted Orb", 0, "0.08"], ["Uncut Spirit Gem", 18, "0.66"],
                    ["Revered Starlit Ore", 0, "4.5"]],
    "item_catalog": [
        {"name": "Headhunter", "base": "Heavy Belt", "price": "8755", "corrupted": False,
         "listings": 24, "category": "UniqueAccessories"},
        {"name": "Waistgate", "base": "Heavy Belt", "price": "0.1", "corrupted": False,
         "listings": 70, "category": "UniqueAccessories"},
        {"name": "Headhunter", "base": "Heavy Belt", "price": "8700", "corrupted": True,
         "listings": 32, "category": "UniqueAccessories"},
        {"name": "Expedition Tablet", "base": "Expedition Tablet", "price": "8", "corrupted": False,
         "listings": 20, "category": "PrecursorTablets", "variant": "Magic"},
    ],
}


def pasted(kind, rarity, title, text=""):
    return parse_item(f"Item Class: {kind}\nRarity: {rarity}\n{title}\n--------\n{text}")


class PriceTests(unittest.TestCase):
    def test_trade_rate_limit_honors_retry_after_and_recovers(self):
        for headers, delay in ((b'{"retry-after":["27"]}', 27), (b'{}', 60)):
            with self.subTest(headers=headers), TemporaryDirectory() as folder:
                responses = [
                    CompletedProcess([], 0, b"{}" + RESPONSE_BOUNDARY + b"429\n" + headers),
                    CompletedProcess([], 0, b'{"result": []}' + RESPONSE_BOUNDARY + b"200\n{}"),
                ]
                with patch("evi_market_http.STATE", Path(folder)), \
                        patch("evi_market_http.subprocess.run", side_effect=responses) as run, \
                        patch("evi_market_http.time.time") as clock:
                    clock.return_value = 100
                    with self.assertRaises(TradeRateLimited) as response_error:
                        download_json("https://www.pathofexile.com/test")
                    self.assertEqual(response_error.exception.seconds, delay)
                    clock.return_value = 101
                    with self.assertRaises(TradeRateLimited) as cooldown_error:
                        download_json("https://www.pathofexile.com/other-lookup")
                    self.assertEqual(cooldown_error.exception.seconds, delay - 1)
                    self.assertEqual(run.call_count, 1)
                    clock.return_value = 100 + delay
                    self.assertEqual(download_json("https://www.pathofexile.com/test"), {"result": []})

    def test_exchange_stack_level_and_tooltip_only_currency(self):
        stack = pasted("Stackable Currency", "Currency", "Exalted Orb", "Stack Size: 14/20")
        self.assertEqual(stack.count, 14)
        self.assertIn("1.12c for 14", quote_item(stack, FIXTURE).headline)
        gem = pasted("Uncut Spirit Gems", "Currency", "Uncut Spirit Gem (Level 18)", "Stack Size: 1/20")
        self.assertEqual(gem.level, 18)
        self.assertEqual(quote_item(gem, FIXTURE).headline, "0.66c per unit")
        ore = pasted("Stackable Currency", "Currency", "Revered Starlit Ore")
        self.assertEqual(quote_item(ore, FIXTURE).headline, "4.5c per unit")

    def test_named_and_hidden_unique_are_distinct(self):
        unique = pasted("Belts", "Unique", "Headhunter\nHeavy Belt", "Corrupted")
        self.assertIn("8700", quote_item(unique, FIXTURE).headline.replace("8.700E+3", "8700"))
        unknown = pasted("Belts", "Unique", "Heavy Belt", "Unidentified")
        quote = quote_item(unknown, FIXTURE)
        self.assertIn("base range", quote.headline)
        self.assertIn("2 reported unique names", quote.detail)

    def test_rare_uses_real_stat_ids_and_unidentified_uses_visible_tier(self):
        rare = pasted("Rings", "Rare", "Fixture Eye\nGold Ring",
                      "Item Level: 80\n--------\n+80 to maximum Life\n+25% to Lightning Resistance")
        definitions = [{"id": "explicit", "entries": [
            {"id": "explicit.life", "text": "# to maximum Life"},
            {"id": "explicit.lightning", "text": "#% to Lightning Resistance"},
        ]}]
        matched = stats_choices(rare, definitions)
        self.assertEqual(len(matched), 2)
        query = comparable_query(rare, "Gold Ring", [entry for _, entry in matched])["query"]
        self.assertEqual(query["stats"][0]["filters"][0]["value"]["min"], 72.0)
        self.assertEqual(query["filters"]["misc_filters"]["filters"]["identified"]["option"], "true")
        unid = pasted("Rings", "Rare", "Gold Ring", "Item Level: 80\nUnidentified (Tier 3)")
        query = comparable_query(unid, "Gold Ring", [])["query"]
        self.assertIn("Unidentified base", quote_item(unid, FIXTURE).headline)
        self.assertEqual(query["filters"]["misc_filters"]["filters"]["unidentified_tier"]["min"], 3)
        self.assertEqual(stats_choices(unid, definitions), [])

    def test_magic_bases_and_unique_or_tablet_asks(self):
        magic = pasted("Rings", "Magic", "Stout Gold Ring of the Fox")
        self.assertEqual(canonical_base(magic, [{"entries": [{"type": "Gold Ring"}]}]), "Gold Ring")
        tablet = pasted("Tablets", "Magic", "Expedition Tablet")
        self.assertIn("8c estimate", quote_item(tablet, FIXTURE).headline)
        item = pasted("Quest Items", "Quest", "Quest Token")
        self.assertEqual(quote_item(item, FIXTURE).headline, "No trade price")

    def test_native_hover_accepts_full_identified_and_unidentified_item_text(self):
        for suffix, expected in (("+80 to maximum Life", False), ("Unidentified (Tier 3)", True)):
            import json
            from subprocess import CompletedProcess
            text = "Item Class: Rings\nRarity: Rare\nGold Ring\n--------\n" + suffix
            output = json.dumps({"itemText": text, "diagnostic": "native-item-copied", "tooltipSpan": {"Main": [15, 20, 810], "Blockers": [[840, 1020]]}})
            with patch("evi_price_tooltip.subprocess.run", return_value=CompletedProcess(
                    [], 0, stdout=output)):
                item, native, span = read_hover((200, 350))
            self.assertEqual(span, ((15, 20, 810), ((840, 1020),)))
            self.assertTrue(native)
            self.assertEqual(item.unidentified, expected)
        self.assertTrue(nearby((200, 350), (204, 355)))
        self.assertFalse(nearby((200, 350), (204, 356)))

    def test_automatic_price_query_uses_guarded_scope(self):
        from evi_item_pricing import Quote
        item = pasted("Rings", "Rare", "Gold Ring", "Item Level: 80\nUnidentified (Tier 3)")
        with patch("evi_price_tooltip.trade_catalog", return_value=[]), patch(
            "evi_price_tooltip.compare", return_value=Quote("3c median ask", "5 sellers", "Trade")
        ) as query:
            estimate = lookup_gear(item, FIXTURE)
        self.assertIn("unidentified base only", estimate.source)
        requested = query.call_args.args[1]["query"]
        self.assertEqual(requested["stats"], [])
        self.assertEqual(requested["filters"]["misc_filters"]["filters"]["identified"]["option"], "false")

    def test_ground_drop_keeps_gem_level_stack_and_gear_state(self):
        import json
        from subprocess import CompletedProcess
        def read(name, rarity, count=1, base=None, unidentified=False):
            response = {"diagnostic": "ground-tooltip-read", "ground": {
                "Name": name, "Rarity": rarity, "Count": count, "Base": base, "Unidentified": unidentified}}
            with patch("evi_price_tooltip.subprocess.run", return_value=CompletedProcess(
                    [], 0, stdout=json.dumps(response))):
                item, native, _ = read_hover((987, 505))
            self.assertTrue(item.on_ground)
            self.assertFalse(native)
            return item

        gem = read("Uncut Support Gem (Level 5)", "Currency", count=2)
        self.assertEqual(gem.level, 5)
        market = {"item_prices": [["Uncut Support Gem", 4, "1"], ["Uncut Support Gem", 5, "3"]]}
        self.assertEqual(quote_item(gem, market).headline, "6c for 2 · 3c each")
        gear = read("Gold Ring", "Rare", base="Gold Ring", unidentified=True)
        self.assertTrue(gear.unidentified)
        self.assertEqual(gear.mods, ())

    def test_visible_tooltip_fallback_preserves_stash_and_gem_properties(self):
        import json
        from subprocess import CompletedProcess
        response = {"diagnostic": "visible-tooltip-read/clipboard-unavailable", "tooltip": {
            "Name": "Alpha Talisman", "Base": "Alpha Talisman", "ItemClass": "Equipment",
            "Rarity": "Rare", "Count": 1, "ItemLevel": 81, "Tier": 2, "Unidentified": True}}
        def read():
            with patch("evi_price_tooltip.subprocess.run", return_value=CompletedProcess(
                    [], 0, stdout=json.dumps(response))):
                return read_hover((568, 372))
        talisman, exact, _ = read()
        self.assertFalse(exact)
        self.assertTrue(talisman.visible_tooltip_only)
        self.assertFalse(talisman.on_ground)
        self.assertEqual((talisman.base, talisman.item_level, talisman.unidentified_tier),
                         ("Alpha Talisman", 81, 2))
        self.assertTrue(talisman.unidentified)
        self.assertEqual(talisman.mods, ())
        response["tooltip"] = {"Name": "Spark", "ItemClass": "Skill Gems", "Rarity": "Gem",
                               "Count": 1, "GemLevel": 19}
        gem, _, _ = read()
        self.assertTrue(gem.is_gem)
        self.assertEqual(gem.level, 19)

    def test_asks_deduplicate_sellers_and_skip_wrong_base(self):
        def row(seller, amount, base="Gold Ring"):
            return {"item": {"baseType": base}, "listing": {"account": {"name": seller},
                    "price": {"amount": amount, "currency": "exalted"}}}
        prices = ask_prices([row("Sarah", 10), row("Sarah", 15), row("Joe", 20), row("Nell", 1, "Iron Ring")],
                            FIXTURE, "Gold Ring")
        self.assertEqual(prices, [Decimal("0.80"), Decimal("1.60")])
    def test_socketed_rune_shows_its_effect_without_a_price_lookup(self):
        from unittest.mock import Mock, patch
        message = {
            "diagnostic": "socketed-augment-read",
            "tooltip": {"Name": "Lesser Storm Rune", "Count": 1, "Rarity": "Currency",
                        "ItemClass": "Runes", "Effect": "Armour: +10% to Lightning Resistance"},
            "tooltipSpan": {"Main": [1375, 175, 1971], "Blockers": [[688, 1352]], "Bottom": 320},
        }
        item, native, layout = decode_hover(message)
        self.assertFalse(native)
        self.assertEqual(item.base, "Lesser Storm Rune")
        watcher = Mock()
        watcher.pref = {"craft_advice": True}
        watcher.tooltip_anchor = ((650, 273), layout)
        watcher.snapshot.return_value = {**FIXTURE, "item_prices": [["Lesser Storm Rune", 0, "1.25"]]}
        watcher.show.side_effect = lambda *args: Watcher.show(watcher, *args)
        with patch("evi_price_tooltip.quote_item") as quote, patch("evi_price_tooltip.compare") as compare:
            Watcher.render_hover(watcher, item, native, (650, 273))
            quote.assert_not_called()
            compare.assert_not_called()
        self.assertEqual(watcher.popup.show.call_args.args[:3], (item, (650, 273), ""))
        popup = Mock()
        Popup.render(popup, item, "", category="Loot")
        popup.details.configure.assert_called_with(text="Armour: +10% to Lightning Resistance")
        popup.category.configure.assert_any_call(text="Loot")
        self.assertEqual(popup_position((0, 0, 2220, 1400), (650, 273), (380, 240), layout), (1375, 323))

    def test_rare_hover_retains_affix_advice_without_trade(self):
        from unittest.mock import Mock, patch

        item = parse_item("\n".join((
            "Item Class: Rings", "Rarity: Rare", "Viper Nail", "Gold Ring", "--------",
            "Item Level: 81", "--------", '{ Prefix Modifier "Hoarder" (Tier: 2) }',
            "17% increased Rarity of Items found", '{ Suffix Modifier "of the Tempest" (Tier: 5) }',
            "+26% to Lightning Resistance",
        )))
        watcher = Mock()
        watcher.pref = {"craft_advice": True}
        watcher.tooltip_anchor = None
        watcher.snapshot.return_value = FIXTURE
        watcher.show.side_effect = lambda *args: Watcher.show(watcher, *args)
        with patch("evi_price_tooltip.quote_item") as quote, patch("evi_price_tooltip.compare") as compare:
            Watcher.render_hover(watcher, item, True, (650, 273))
            quote.assert_not_called()
            compare.assert_not_called()
        self.assertEqual(watcher.popup.show.call_args.args[2], "Exalted Orb can add a prefix or suffix.")

    def test_popup_docks_next_to_native_tooltip_inside_monitor(self):
        area = (-2560, 0, 0, 1400)
        self.assertEqual(popup_position(area, (-2450, 275), (398, 360), ((-2421, 0, -1588), ())), (-1585, 0))
        self.assertEqual(popup_position(area, (-550, 275), (398, 360), ((-1040, 70, -207), ())), (-1441, 70))
        self.assertEqual(popup_position(area, (-550, 1300), (398, 360), ((-1040, 1200, -207), ())), (-1441, 1040))
        self.assertIsNone(popup_position((0, 0, 1000, 850), (500, 580), (398, 360), ((200, 400, 800), ())))
        self.assertIsNone(popup_position((0, 0, 1000, 850), (500, 280), (398, 360), ((200, 50, 800), ())))

    def test_copied_item_waits_for_its_own_frame(self):
        from unittest.mock import Mock

        item = parse_item("Item Class: Shields\nRarity: Unique\nAlkem Eira\nBlazon Crest Shield")
        other = parse_item("Item Class: Shields\nRarity: Rare\nOther Shield\nBlazon Crest Shield")
        watcher = Mock()
        watcher.matching_anchor.side_effect = lambda *args: Watcher.matching_anchor(watcher, *args)
        watcher.tooltip_anchor = ((530, 615), ((558, 0, 1347), ()), other, True)
        Watcher.show(watcher, item, (530, 615))
        watcher.popup.hide.assert_called_once()
        watcher.popup.show.assert_not_called()
        self.assertIsNone(popup_position((0, 0, 2560, 1440), (530, 615), (350, 185)))
        self.assertEqual(popup_position((0, 0, 2560, 1440), (530, 615), (350, 185),
                                        ((558, 0, 1347), ())), (1350, 0))

    def test_companion_tooltips_force_the_other_edge_or_hide_the_popup(self):
        area = (0, 0, 2560, 1440)
        main = (600, 240, 1350)
        size = (390, 350)
        self.assertEqual(popup_position(area, (590, 430), size, (main, ())), (1353, 240))
        self.assertEqual(popup_position(area, (590, 430), size, (main, ((1380, 1690),))), (207, 240))
        self.assertEqual(popup_position(area, (590, 430), size, (main, ((0, 160),))), (1353, 240))
        self.assertIsNone(popup_position(area, (590, 430), size, (main, ((210, 400), (1380, 1690)))))


if __name__ == "__main__":
    unittest.main()
