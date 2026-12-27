"""Regression tests for price tiers, unique safety, and in-game reload eligibility."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest import TestCase, main
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import refresh_market_filter as updater
from evi_craft_targets import TARGETS, refresh_targets
from evi_filter_reload import Arrival, matching_reload_request, selected_managed_filter
from evi_filter_backups import FilterBackups, read_filter_backup, write_filter_backup
from evi_item_pricing import Item, Quote, parse_item, quote_item
from evi_loot_policy import CURRENCY, LOOT, GEAR, item_category, tier_index
from market_currency_settings import DEFAULT_RULES, profile_for
from refresh_market_filter import (POLICY, UniqueQuote, catalog_loot_prices, catalog_loot_rules, keep_recent_filter,
                                   market_rules, render_filter, smooth_prices, unique_rules, waystone_rules)


NOW = datetime(2026, 12, 21, 6, 30, tzinfo=timezone.utc)
LEAGUE = "Fixture"


class FilterTests(TestCase):
    def setUp(self):
        self.profile = profile_for({"profiles": {}}, LEAGUE)
        self.profile["rules"] = deepcopy(DEFAULT_RULES)

    def test_rarity_boundaries_differ_by_category_and_keep_red_above_orange(self):
        for category, boundaries in ((CURRENCY, (0, 5, 12.5, 25, 250)),
                                     (LOOT, (0, 25, 250, 1250, 2500)),
                                     (GEAR, (0, 25, 250, 1250, 2500))):
            for index, raw in enumerate(boundaries):
                value = Decimal(str(raw))
                self.assertEqual(tier_index(category, value, Decimal(25)), index)
                if index:
                    self.assertEqual(tier_index(category, value - Decimal("0.01"), Decimal(25)), index - 1)
        self.assertEqual(tier_index(GEAR, Decimal(999), None), 0)

    def test_target_refresh_is_bounded_and_thin_results_remove_old_quotes(self):
        base = "Sirenscale Gloves"
        snapshot = {"league": LEAGUE}
        prior = {"league": LEAGUE, "craft_target_cursor": 1, "craft_targets": {
            base: {"ask": "250", "updated": NOW.isoformat(), "sellers": 5}}}
        values = tuple(map(Decimal, (50, 75, 90, 100, 200)))
        compare = Mock(return_value=Quote("", "", "", values))
        updated, cursor = refresh_targets(snapshot, prior, NOW, compare)
        compare.assert_called_once()
        self.assertEqual(compare.call_args.args[1]["query"]["filters"]["equipment_filters"],
                         {"filters": {"es": {"min": 180}}})
        self.assertEqual(updated[base]["ask"], "75")
        self.assertEqual(cursor, 2)
        compare = Mock(return_value=Quote("", "", "", values[:1]))
        thin, _ = refresh_targets(snapshot, prior, NOW, compare)
        self.assertEqual(thin, {})
        failed, _ = refresh_targets(snapshot, prior, NOW, Mock(side_effect=ValueError("throttled")))
        self.assertEqual(failed, prior["craft_targets"])

    def test_single_currency_and_unknown_native_currency_always_show(self):
        prices = {("Divine Orb", 0): Decimal(25), ("Exalted Orb", 0): Decimal("0.1")}
        ruleset = self.profile["rules"]
        output = render_filter(LEAGUE, NOW, market_rules(prices, ruleset, {"Exalted Orb"}, {}))
        self.assertIn('Class == "Stackable Currency"', output)
        self.assertIn('BaseType == "Gold"', output)
        self.assertNotIn('Hide\n    BaseType == "Exalted Orb"', output)
        self.assertTrue(output.endswith("Hide\n\n"))
        self.assertNotIn("Soldier Cuirass", output)
        self.assertNotIn("UnidentifiedItemTier", output)

    def test_exchange_resale_requires_value_and_volume(self):
        prices = {
            ("Divine Orb", 0): Decimal(25),
            ("Uncut Spirit Gem", 18): Decimal(1),
            ("Uncut Spirit Gem", 19): Decimal(10),
            ("Uncut Skill Gem", 20): Decimal(20),
        }
        volumes = {("Uncut Spirit Gem", 18): Decimal(100), ("Uncut Spirit Gem", 19): Decimal(100)}
        output = market_rules(prices, self.profile["rules"], set(), volumes)
        self.assertIn('BaseType == "Uncut Spirit Gem"\n    Rarity <= Rare\n    GemLevel 18\n    StackSize >= 5', output)
        self.assertIn("GemLevel 19", output)
        self.assertNotIn("GemLevel 20", output)
        self.assertNotIn('BaseType == "Divine Orb"', output)

    def test_stack_alerts_use_live_conversion_and_category_shapes(self):
        rules = self.profile["rules"]
        prices = {("Divine Orb", 0): Decimal(24), ("Mirror of Kalandra", 0): Decimal(1200),
                  ("Omen of Test", 0): Decimal(4)}
        volumes = {("Omen of Test", 0): Decimal(10), ("Mirror of Kalandra", 0): Decimal(10)}
        output = market_rules(prices, rules, {"Divine Orb", "Mirror of Kalandra"}, volumes)
        single = next(rule for rule in output.split("\n\n") if '"Divine Orb"' in rule and "StackSize" not in rule)
        self.assertIn("Orange Circle", single)
        mirror = next(rule for rule in output.split("\n\n") if '"Mirror of Kalandra"' in rule)
        self.assertIn("Red Circle", mirror)
        self.assertNotIn("StackSize", mirror)
        self.assertTrue(all(int(line.split()[-1]) <= 45 for line in output.splitlines() if "SetFontSize" in line))
        self.assertIn('StackSize >= 6', output)
        self.assertIn("Blue Diamond", output)
        self.assertNotIn("Green Circle", output)
        self.assertNotIn("Green Diamond", output)

    def test_loot_categories_cover_maps_materials_and_valuable_unique_relics(self):
        map_item = parse_item("Item Class: Waystones\nRarity: Normal\nWaystone (Tier 15)\n--------")
        mat = Item("Stackable Currency", "Currency", "Test Essence", "Test Essence")
        self.assertEqual(item_category(map_item, {}), LOOT)
        self.assertEqual(item_category(mat, {"loot_names": ["Test Essence"]}), LOOT)
        self.assertEqual(item_category(Item("Boots", "Rare", "Test", "Boots"), {}), GEAR)
        market = {"waystone_quote": {"ask": "25", "updated": NOW.isoformat(), "sellers": 7}}
        rules = waystone_rules(market, NOW, Decimal(25))
        self.assertIn("Blue Diamond", rules)
        self.assertIn("WaystoneTier >= 15", rules)
        self.assertNotIn("Blue Diamond", waystone_rules(market, NOW + timedelta(hours=2), Decimal(25)))
        rows = [{"category": "UniqueSanctumRelics", "corrupted": False, "base": "Incense Relic",
                 "listings": 50, "price": "2600"}]
        quotes = catalog_loot_prices(rows, self.profile["rules"])
        self.assertIn("Red Diamond", catalog_loot_rules(quotes, Decimal(25)))
        relic = Item("Relics", "Unique", "Incense Relic", "Incense Relic", unidentified=True)
        rows[0]["name"] = "Fixture Relic"
        self.assertEqual(quote_item(relic, {"item_catalog": rows, "catalog_loot_quotes": quotes}).value, Decimal(2600))
        rows.append({**rows[0], "price": "1"})
        self.assertEqual(catalog_loot_rules(catalog_loot_prices(rows, self.profile["rules"]), Decimal(25)), "")

    def test_always_visible_drops_follow_price_highlights_in_both_modes(self):
        priced = 'Show\n    BaseType == "Uncut Skill Gem"\n    GemLevel 20\n\n'
        for prices, fallback in ((priced, False), ("", True)):
            output = render_filter(LEAGUE, NOW, prices, currency_only=fallback)
            uncut = output.index('Show\n    BaseType "Uncut Skill Gem" "Uncut Support Gem" "Uncut Spirit Gem"')
            cut = output.index('Show\n    Class == "Skill Gems" "Support Gems"')
            accessories = output.index('Show\n    Class == "Jewels" "Rings" "Amulets" "Belts" "Charms"')
            currency = output.index('Show\n    Class == "Stackable Currency"')
            if prices:
                self.assertLess(output.index(priced), uncut)
            self.assertLess(uncut, cut)
            self.assertLess(cut, accessories)
            self.assertLess(accessories, currency)
            self.assertLess(currency, output.rindex("Hide\n"))
            self.assertNotIn("AreaLevel", output)

    def test_green_is_reserved_for_quest_items(self):
        output = render_filter(LEAGUE, NOW)
        rules = [rule for rule in output.split("\n\n") if rule.startswith("Show\n")]
        quest, *ordinary = rules
        self.assertIn('"Quest Items" "Instance Local Items"', quest)
        self.assertIn("MinimapIcon 1 Green Diamond", quest)
        self.assertIn(f"SetTextColor {updater.QUEST_STYLE.text} 255", quest)
        skill = next(rule for rule in ordinary if 'BaseType "Uncut Skill Gem"' in rule)
        self.assertNotIn("GemLevel", skill)
        self.assertIn("MinimapIcon 1 White Diamond", skill)
        self.assertIn("PlayEffect White Temp", skill)
        for rule in ordinary:
            self.assertNotIn("Green", rule)
            self.assertNotIn("Rarity >= Rare", rule)
            if not rule.endswith("Continue"):
                self.assertIn("SetTextColor", rule)
        self.assertTrue(output.endswith('Hide\n\n'))

    def test_equipment_override_hides_disallowed_rarities_and_keeps_market_alerts(self):
        market = updater.block("Show", 'Class == "Rings"', "Rarity Normal", *updater.tier_style(GEAR, 2))
        rules = {"equipment_visibility": {"rings": ["Normal"], "amulets": [], "boots": ["Magic", "Rare"]}}
        for fallback in (False, True):
            output = render_filter(LEAGUE, NOW, market, currency_only=fallback, rules=rules)
            for rarity in ("Magic", "Rare", "Unique"):
                hide = f'Hide\n    Class == "Rings"\n    Rarity {rarity}\n'
                self.assertLess(output.index(hide), output.index(market))
            self.assertLess(output.index(market), output.index(
                'Show\n    Class == "Rings"\n    Rarity Normal\n', output.index(market) + len(market)))
            self.assertIn('Hide\n    Class == "Amulets"\n    Rarity Normal', output)
            self.assertIn('Show\n    Class == "Boots"\n    Rarity Magic', output)
            self.assertNotIn('Hide\n    Class == "Belts"', output)
            self.assertNotIn('Hide\n    Class == "Stackable Currency"', output)

    def test_individual_rule_precedes_currency_and_slot_defaults(self):
        rules = {"equipment_visibility": {"rings": []}, "item_visibility": {
            "Scroll of Wisdom": {"mode": "hide"},
            "Orb of Transmutation": {"mode": "stack", "minimum": 5},
            "base:Gold Ring": {"mode": "show"},
            "unique:Gold Ring": {"mode": "hide"},
        }}
        market = updater.block("Show", 'BaseType == "Scroll of Wisdom"', *updater.tier_style(CURRENCY, 2))
        for fallback in (False, True):
            output = render_filter(LEAGUE, NOW, market, currency_only=fallback, rules=rules)
            self.assertLess(output.index('Hide\n    BaseType == "Scroll of Wisdom"'), output.index(market))
            self.assertLess(output.index("StackSize < 5"), output.index('Class == "Stackable Currency"'))
            self.assertLess(output.index('Show\n    BaseType == "Gold Ring"\n    Rarity Normal'),
                            output.index('Hide\n    Class == "Rings"'))
            self.assertIn('Hide\n    BaseType == "Gold Ring"\n    Rarity Unique', output)
            self.assertIn('Class == "Quest Items" "Instance Local Items"', output)

    def test_preview_explains_conditional_per_rarity_rule_and_fallback(self):
        rules = {
            "rarity_visibility": {"Rare": "hide"},
            "equipment_visibility": {"rings": ["Normal", "Rare"]},
            "item_visibility": {"gear:Gold Ring (Rare)": {"mode": "hide", "ilvl": 82}},
            "appearance": {"icons": False, "beams": False, "alert_volume": 0},
        }
        output = render_filter(LEAGUE, NOW, currency_only=True, rules=rules)
        rare_ring = "Item Class: Rings\nRarity: Rare\nSample\nGold Ring\n--------\nItem Level: "
        for level, expected in ((81, "Show"), (82, "Hide"), (83, "Hide")):
            text = rare_ring + str(level)
            action, _, conditions, styles = updater.trace_filter(output, parse_item(text), "Gold Ring", text)
            self.assertEqual(action, expected)
            self.assertEqual("ItemLevel >= 82" in conditions, level >= 82)
            self.assertIn("SetBorderColor", styles)
        boots = "Item Class: Boots\nRarity: Rare\nSample\nSilk Slippers\n--------"
        self.assertEqual(updater.trace_filter(output, parse_item(boots), "Silk Slippers", boots)[0], "Hide")
        self.assertNotIn("MinimapIcon", output)
        self.assertNotIn("PlayEffect", output)

    def test_native_border_layers_do_not_change_market_alerts_or_visibility(self):
        market = updater.block("Show", 'Class == "Rings"', *updater.tier_style(GEAR, 2))
        output = render_filter(LEAGUE, NOW, market)
        for rarity, rgb in updater.NATIVE_RARITY_BORDERS.items():
            background = updater.NATIVE_GROUND_BACKGROUNDS[rarity]
            style = (f"Show\n    Rarity {rarity}\n    SetBorderColor {rgb} 255\n"
                     f"    SetBackgroundColor {background} 255\n    Continue")
            self.assertLess(output.index(style), output.index(market))
        self.assertNotIn("SetBorderColor", market)
        self.assertNotIn("SetBackgroundColor", market)
        self.assertIn("SetTextColor", market)
        self.assertIn("Purple Square", market)
        self.assertIn("SetBorderColor", "\n".join(updater.tier_style(CURRENCY, 3)))
        self.assertTrue(output.endswith("Hide\n\n"))

    def test_fallback_only_reuses_fresh_same_league_strict_output(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "sample.filter"
            prior = {"league": LEAGUE, "updated": NOW.isoformat(), "filter_policy": POLICY}
            path.write_text("Show\n", encoding="utf-8")
            self.assertFalse(keep_recent_filter(path, prior, LEAGUE, NOW))
            path.write_text(render_filter(LEAGUE, NOW), encoding="utf-8")
            self.assertTrue(keep_recent_filter(path, prior, LEAGUE, NOW))
            self.assertFalse(keep_recent_filter(path, prior, "Other", NOW))
            self.assertFalse(keep_recent_filter(path, prior, LEAGUE, NOW + timedelta(hours=2)))
            path.write_text(render_filter(LEAGUE, NOW, currency_only=True), encoding="utf-8")
            self.assertFalse(keep_recent_filter(path, prior, LEAGUE, NOW))

    def test_refresh_publishes_strict_filter_without_template_and_fails_closed(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            output = root / updater.FILTER_NAME
            snapshot = root / "snapshot.json"
            status = root / "status.json"
            output.write_text('Show\n    BaseType == "Soldier Cuirass"\n', encoding="utf-8")
            prices = {("Divine Orb", 0): Decimal(25), ("Chaos Orb", 0): Decimal(1)}
            with (
                patch.dict("os.environ", {"LOCALAPPDATA": temp}),
                patch.object(updater, "SNAPSHOT_PATH", snapshot),
                patch.object(updater, "REFRESH_STATUS_PATH", status),
                patch.object(updater, "read_settings", return_value={"profiles": {}}),
                patch.object(updater, "logging"),
                patch.object(updater, "RotatingFileHandler"),
                patch.object(updater, "utc_now", return_value=NOW) as clock,
                patch.object(updater, "fetch_prices", side_effect=OSError("offline")) as fetch,
                patch.object(updater, "fetch_unique_prices", return_value=({}, [])),
                patch.object(updater, "refresh_targets", return_value=({}, 0)),
                patch.object(updater, "refresh_opportunities", return_value=({}, 0)),
                patch.object(updater, "refresh_waystone", return_value={}),
                patch("sys.argv", ["refresh", "--directory", temp, "--league", LEAGUE]),
            ):
                self.assertEqual(updater.main(), 1)
                self.assertIn("Currency and essential drops", output.read_text(encoding="utf-8"))
                self.assertNotIn("Soldier Cuirass", output.read_text(encoding="utf-8"))
                self.assertFalse(snapshot.exists())
                fetch.side_effect = None
                fetch.return_value = (prices, {"Divine Orb", "Chaos Orb"}, {}, set(), {}, {})
                self.assertEqual(updater.main(), 0)
                good = output.read_text(encoding="utf-8")
                self.assertIn("Currency, Loot and Gear", good)
                self.assertTrue(snapshot.exists())
                cached, priced = updater.cached_filter(updater.read_prior(snapshot),
                                                        {"rules": updater.profile_for({"profiles": {}}, LEAGUE)["rules"]}, NOW)
                self.assertTrue(priced)
                self.assertEqual(cached, good)
                fetch.side_effect = OSError("offline")
                self.assertEqual(updater.main(), 1)
                self.assertEqual(output.read_text(encoding="utf-8"), good)
                clock.return_value = NOW + timedelta(hours=2)
                self.assertEqual(updater.main(), 1)
                self.assertIn("Currency and essential drops", output.read_text(encoding="utf-8"))

    def test_smoothing_only_uses_recent_same_league_confident_quotes(self):
        old = {"league": LEAGUE, "updated": "2026-12-21T06:00:00+00:00",
               "prices": {"Foo": "4", "Thin": "1"}}
        prices = {("Foo", 0): Decimal(8), ("Thin", 0): Decimal(8)}
        value = smooth_prices(prices, old, LEAGUE, 25, NOW, {("Foo", 0): Decimal(10)}, "1")
        self.assertEqual(value, {("Foo", 0): Decimal(7), ("Thin", 0): Decimal(8)})
        self.assertIs(prices, smooth_prices(prices, old, "Other", 25, NOW, {}, "1"))

    def test_only_unambiguously_valuable_unique_bases_are_eligible(self):
        prices = {
            "Cheap": UniqueQuote(Decimal("0.2"), Decimal("2.5"), False, 2),
            "Mixed": UniqueQuote(Decimal("0.2"), Decimal(100), False),
            "Incomplete": UniqueQuote(Decimal(12), Decimal(100), True),
            "Premium": UniqueQuote(Decimal(6), Decimal(100), False),
        }
        result = unique_rules(prices, self.profile["rules"], Decimal(25))
        self.assertIn('BaseType == "Premium"', result)
        self.assertIn("Corrupted False", result)
        self.assertIn("HasVaalUniqueMod False", result)
        for name in ("Cheap", "Mixed", "Incomplete"):
            self.assertNotIn(name, result)


class FilterManagementTests(TestCase):
    def test_evi_is_the_only_managed_filter_and_other_filters_are_preserved(self):
        with TemporaryDirectory() as temp:
            directory = Path(temp)
            body = render_filter(LEAGUE, NOW)
            legacy = updater.publish_managed_filters(directory, body)
            shujin = directory / updater.SHUJIN_FILTER_NAME
            self.assertFalse(shujin.exists())
            shujin.write_text(body, encoding="utf-8")
            newer = render_filter(LEAGUE, NOW + timedelta(minutes=5))
            updater.publish_managed_filters(directory, newer)
            self.assertFalse(shujin.exists())
            (directory / "poe2_production_Config.ini").write_text("item_filter=Evi Market Adaptive.filter\n", encoding="utf-8")
            self.assertEqual(selected_managed_filter(directory), legacy)
            self.assertTrue(matching_reload_request(legacy, "digest", None, {
                "id": "test", "signature": "digest", "filter": str(legacy),
            }))
            shujin.write_text("Show\n", encoding="utf-8")
            updater.publish_managed_filters(directory, newer)
            self.assertEqual(shujin.read_text(encoding="utf-8"), "Show\n")
            self.assertEqual(legacy.read_bytes(), body.encode())

    def test_saved_setups_round_trip_and_previous_is_profile_specific(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            backups = FilterBackups("PoE 2", "Trade", root)
            other = FilterBackups("PoE 2", "Another league", root)
            rules = {"pickup_floor": "1c", "native_filters": {"demo.filter": "Show\n"}}
            setup = backups.save("Mapping", rules)
            backups.save_previous({"pickup_floor": "2c"})
            self.assertEqual(read_filter_backup(setup, "PoE 2")["rules"], rules)
            self.assertEqual([entry.name for entry in backups.list()], ["Previous settings", "Mapping"])
            self.assertEqual([entry.name for entry in other.list()], ["Mapping"])
            with self.assertRaisesRegex(ValueError, "Switch to the game"):
                read_filter_backup(setup, "PoE 1")
            write_filter_backup(root / "export.json", "PoE 2", rules)
            self.assertEqual(read_filter_backup(root / "export.json", "PoE 2")["rules"], rules)
            backups.remove(backups.list()[1])
            self.assertEqual(len(backups.list()), 1)


class ReloadTests(TestCase):
    def test_saved_source_is_selected_when_the_client_is_closed(self):
        import evi_filter_reload as reload_helper

        with TemporaryDirectory() as temp:
            directory = Path(temp)
            config = directory / "poe2_production_Config.ini"
            original = b"\xef\xbb\xbf[UI]\r\nitem_filter=Other.filter\r\nitem_filter_loaded_successfully=Other.filter\r\n"
            config.write_bytes(original)
            (directory / updater.FILTER_NAME).write_text("Show\n", encoding="utf-8")
            with patch.object(reload_helper, "SELECTION", directory / "selection.json"), patch.object(
                reload_helper, "client_running", return_value=True
            ) as running:
                reload_helper.request_evi_selection(directory)
                reload_helper.apply_pending_selection(directory)
                self.assertEqual(config.read_bytes(), original)
                running.return_value = False
                reload_helper.apply_pending_selection(directory)
                self.assertEqual(config.read_bytes(), original.replace(
                    b"item_filter=Other.filter", b"item_filter=Evi Market Adaptive.filter"
                ))
                self.assertFalse(reload_helper.SELECTION.exists())

                config.write_bytes(original)
                reload_helper.request_evi_selection(directory)
                manual = original.replace(b"item_filter=Other.filter", b"item_filter=Manual.filter")
                config.write_bytes(manual)
                reload_helper.apply_pending_selection(directory)
                self.assertEqual(config.read_bytes(), manual)
                self.assertFalse(reload_helper.SELECTION.exists())

    def test_same_area_persists_each_successful_reload_signature(self):
        import evi_filter_reload as reload_helper
        with TemporaryDirectory() as temp:
            root = Path(temp)
            client_log = root / "Game" / "logs" / "Client.txt"
            filter_path = root / reload_helper.FILTER_NAME
            filter_path.write_text("Show\n", encoding="utf-8")
            (root / "poe2_production_Config.ini").write_text(
                f"item_filter={reload_helper.FILTER_NAME}\n", encoding="utf-8")
            prefs, status = root / "prefs.json", root / "status.json"
            prefs.write_text('{"enabled": true}', encoding="utf-8")
            system = Mock()
            system.configure_chat_guard.return_value = False
            system.foreground.return_value = (1, 42)
            system.kernel.GetTickCount.side_effect = [900] + [2000] * 10
            system.image.return_value = client_log.parent.parent / "PathOfExileSteam.exe"
            system.modifiers_down.return_value = False
            system.chat_tick = None

            def between_passes(_seconds):
                if system.wait.call_count == 1:
                    filter_path.write_text("Show\n    Rarity Rare\n", encoding="utf-8")
                else:
                    raise KeyboardInterrupt

            system.wait.side_effect = between_passes
            with (patch.object(reload_helper, "Windows", return_value=system),
                  patch.object(reload_helper, "LogTail") as tail,
                  patch.object(reload_helper, "STATE_DIR", root),
                  patch.object(reload_helper, "STATUS", status),
                  patch.object(reload_helper, "PREFERENCES", prefs),
                  patch.object(reload_helper, "logging"),
                  patch.object(reload_helper, "RotatingFileHandler")):
                tail.return_value.read.return_value = Arrival(42, "HideoutShoreline", 1000, 950)
                with self.assertRaises(KeyboardInterrupt):
                    reload_helper.watch(root, client_log)

            self.assertEqual(system.reload.call_count, 2)
            self.assertEqual(reload_helper.read_json(status)["signature"], reload_helper.filter_signature(filter_path))

    def test_tray_request_reloads_once_with_automatic_reload_disabled(self):
        import evi_filter_reload as reload_helper
        with TemporaryDirectory() as temp:
            root = Path(temp)
            client_log = root / "Game" / "logs" / "Client.txt"
            filter_path = root / reload_helper.FILTER_NAME
            filter_path.write_text("Show\n", encoding="utf-8")
            (root / "poe2_production_Config.ini").write_text(
                f"item_filter={reload_helper.FILTER_NAME}\n", encoding="utf-8")
            prefs, status, request = (root / name for name in ("prefs.json", "status.json", "request.json"))
            prefs.write_text('{"enabled": false}', encoding="utf-8")
            system = Mock()
            system.configure_chat_guard.return_value = False
            system.foreground.return_value = (1, 42)
            system.kernel.GetTickCount.side_effect = [900] + [2000] * 16
            system.image.return_value = client_log.parent.parent / "PathOfExileSteam.exe"
            system.modifiers_down.return_value = False
            system.chat_tick = None
            with (patch.object(reload_helper, "Windows", return_value=system),
                  patch.object(reload_helper, "LogTail") as tail,
                  patch.object(reload_helper, "STATE_DIR", root),
                  patch.object(reload_helper, "STATUS", status),
                  patch.object(reload_helper, "PREFERENCES", prefs),
                  patch.object(reload_helper, "REQUEST", request),
                  patch.object(reload_helper, "logging"),
                  patch.object(reload_helper, "RotatingFileHandler")):
                tail.return_value.read.return_value = Arrival(42, "Map", 0, 950)
                reload_helper.request_filter_reload(filter_path)
                queued = reload_helper.read_json(request)
                self.assertFalse(reload_helper.matching_reload_request(root / "other.filter", queued["signature"], None, queued))
                repaired = {}

                def between_passes(_seconds):
                    if system.wait.call_count == 1:
                        system.reload.assert_not_called()
                        tail.return_value.read.return_value = Arrival(42, "HideoutShoreline", 1000, 950)
                    elif system.wait.call_count == 2:
                        system.reload.assert_called_once()
                        reload_helper.request_filter_reload(filter_path, force=True)
                        repaired.update(reload_helper.read_json(request))
                    elif system.wait.call_count == 3:
                        self.assertEqual(system.reload.call_count, 2)
                    else:
                        self.assertEqual(system.reload.call_count, 2)
                        raise KeyboardInterrupt

                system.wait.side_effect = between_passes
                with self.assertRaises(KeyboardInterrupt):
                    reload_helper.watch(root, client_log)
                self.assertEqual(reload_helper.read_json(status)["request_id"], repaired["id"])

    def test_completed_hideout_allows_reload_but_loading_chat_maps_and_towns_block_it(self):
        a = Arrival()
        a.ingest(['2026/12/21 14:19:28 1000 x [DEBUG Client 42] Generating level 65 area "HideoutVampireManor"'])
        self.assertFalse(a.safe(42, 1200, 900, None))
        a.ingest(['2026/12/21 14:19:30 4000 x [INFO Client 42] [LOADING SCREEN] (Hideout) Duration = 3'])
        self.assertFalse(a.safe(42, 4120, 900, None))
        self.assertTrue(a.safe(42, 4200, 900, None))
        self.assertTrue(a.safe(42, 800000, 900, None))
        self.assertFalse(a.safe(43, 4500, 900, None))
        self.assertFalse(a.safe(42, 4500, 4100, None))
        self.assertFalse(a.safe(42, 4500, 900, 4100))
        a.ingest(['2026/12/21 14:19:35 5000 x [INFO Client 42] Connecting to instance server at 0.0.0.0'])
        self.assertFalse(a.safe(42, 5300, 900, None))
        a.ingest(['2026/12/21 14:19:36 6000 x [DEBUG Client 42] Generating level 80 area "MapOverlook"',
                  '2026/12/21 14:19:38 8000 x [INFO Client 42] [LOADING SCREEN] (Map) Duration = 2'])
        self.assertFalse(a.safe(42, 8300, 900, None))
        a.ingest(['2026/12/21 14:19:40 9000 x [DEBUG Client 42] Generating level 30 area "G2_town"',
                  '2026/12/21 14:19:42 11000 x [INFO Client 42] [LOADING SCREEN] (Town) Duration = 2'])
        self.assertFalse(a.safe(42, 11300, 900, None))
        self.assertFalse(a.safe(42, 8300, 900, 8200))


if __name__ == "__main__":
    main()
