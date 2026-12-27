"""Regression coverage for saved native filters and item appearance overrides."""

from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import evi_poe1_filter as poe1
import refresh_market_filter as updater
from evi_item_pricing import parse_item
from evi_native_filter import check_game, import_native, installed_filter_sources
from market_currency_settings import equipment_bases, normalize_filter_rules


class NativeFilterTests(TestCase):
    def setUp(self):
        self.raw = "Item Class: Rings\nRarity: Rare\nTest Item\nGold Ring\n--------\nItem Level: 82\n"
        self.now = updater.utc_now()

    def trace(self, body, raw=None, area=None):
        raw = raw or self.raw
        return updater.trace_filter(body, parse_item(raw), "Gold Ring", raw, area)

    def test_source_list_includes_downloaded_online_filters_for_the_current_game(self):
        with TemporaryDirectory() as location:
            root = Path(location)
            online = root / "OnlineFilters"
            online.mkdir()
            local = root / "Mapping.filter"
            local.write_text("Show\n", encoding="utf-8")
            (root / "Evi Market Adaptive.filter").write_text("Show\n", encoding="utf-8")
            followed = online / "AB12"
            followed.write_text("#Online Item Filter\n#name:Mapping\n#version:1\n#realm:poe2\nShow\n", encoding="utf-8-sig")
            (online / "CD34").write_text("#Online Item Filter\n#name:Other realm\n#realm:pc\nHide\n", encoding="utf-8")
            (online / "notes").write_text("#name:Unrelated file\nShow\n", encoding="utf-8")
            sources = installed_filter_sources([root, root], "PoE 2", ("Evi Market Adaptive.filter",))
            self.assertEqual(sources, {"Mapping.filter": local, "Mapping · Online": followed})
            self.assertIn("Show", import_native(sources["Mapping · Online"]))
            self.assertIn("Other realm · Online", installed_filter_sources([root], "PoE 1"))

    def test_automatic_style_preserves_native_hide_and_area_gate(self):
        original = ('Hide\n    AreaLevel >= 80\n    BaseType "Gold"\n\n'
                    'Show\n    Rarity >= Magic\n    BaseType == "Gold Ring" "Breach Ring" # many names\n'
                    '    SetTextColor 20 30 40\n    PlayAlertSound 1 100\n\nHide\n')
        rules = normalize_filter_rules({
            "native_filters": {"existing.filter": original}, "native_active": "existing.filter",
            "item_visibility": {"gear:Gold Ring (Rare)": {"mode": "auto",
                                "style": {"text": "#ff6622", "border": "#11aa77", "sound": 3,
                                          "sound_file": "Alerts/new.wav", "volume": 80}}}})
        output = updater.render_filter("Test", self.now, currency_only=True, rules=rules)
        self.assertEqual(self.trace(output)[0], "Unknown")
        self.assertEqual(self.trace(output, area=82)[0], "Hide")
        action, _, conditions, styles = self.trace(output, area=72)
        self.assertEqual(action, "Show")
        self.assertEqual(sum(line.startswith("BaseType") for line in conditions), 1)
        self.assertEqual(styles["SetTextColor"], "255 102 34 255")
        self.assertEqual(styles["SetBorderColor"], "17 170 119 255")
        self.assertEqual(styles["PlayAlertSound"], "3 80")
        self.assertEqual(styles["CustomAlertSoundOptional"], '"Alerts/new.wav" 80')
        magic = self.raw.replace("Rare\nTest Item\n", "Magic\n")
        self.assertEqual(self.trace(output, raw=magic, area=72)[3]["PlayAlertSound"], "1 100")

    def test_import_used_alone_or_after_market_and_original_remains(self):
        original = 'Hide\n    BaseType == "Gold Ring"\n\nShow\n    SetFontSize 40\n'
        market = updater.block("Show", 'BaseType == "Gold Ring"', "SetFontSize 35")
        rules = {"native_filters": {"old.filter": original}, "native_active": "old.filter"}
        alone = updater.render_filter("Test", self.now, market, rules=rules)
        self.assertEqual(self.trace(alone)[0], "Hide")
        self.assertIn(original, alone)
        hybrid = updater.render_filter("Test", self.now, market, rules={**rules, "native_mode": "Market + imported rules"})
        self.assertEqual(self.trace(hybrid)[3]["SetFontSize"], "35")
        self.assertIn(original, hybrid)

    def test_local_include_order_optional_failure_and_cycle(self):
        with TemporaryDirectory() as location:
            root = Path(location)
            main, child = root / "main.filter", root / "part.filter"
            child.write_text('Hide\n    BaseType "Gold Ring"\n', encoding="utf-16")
            main.write_text('Import "part.filter"\nImport "absent.filter" Optional\nShow\n', encoding="utf-8-sig")
            self.assertTrue(import_native(main).startswith("Hide\n"))
            main.write_text('Import "../secret.filter"\nShow\n', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Invalid local include"):
                import_native(main)
            main.write_text('Import "part.filter"\nShow\n', encoding="utf-8")
            child.write_text('Import "main.filter"\nHide\n', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "cycle"):
                import_native(main)

    def test_required_sound_error_keeps_previous_publication(self):
        with TemporaryDirectory() as location:
            root = Path(location)
            ready = root / updater.FILTER_NAME
            ready.write_text("previous", encoding="utf-8")
            snapshot = root / "prices.json"
            original = 'Show\n    CustomAlertSound "sound.wav" 85\n'
            settings = {"profiles": {"Test": {"rules": normalize_filter_rules({
                "native_filters": {"audio.filter": original}, "native_active": "audio.filter",
            })}}}
            with patch.object(updater, "SNAPSHOT_PATH", snapshot), patch.object(updater, "read_settings", return_value=settings), patch.object(updater, "REFRESH_STATUS_PATH", root / "status.json"):
                with self.assertRaisesRegex(ValueError, "sound.wav"):
                    updater.rebuild_saved_filter(root, "Test")
                self.assertEqual(ready.read_text(encoding="utf-8"), "previous")
                (root / "sound.wav").touch()
                self.assertFalse(updater.rebuild_saved_filter(root, "Test"))
                self.assertIn(original, ready.read_text(encoding="utf-8"))

    def test_belt_base_list_limits_existing_rarities_and_market_rules(self):
        rules = normalize_filter_rules({
            "equipment_visibility": {"belts": ["Normal", "Magic"]},
            "belt_bases": ["Heavy Belt", "Utility Belt"],
        })
        priced = updater.block("Show", 'Class == "Belts"')
        output = updater.render_filter("Test", self.now, priced, rules=rules)
        for base, rarity, action in (
            ("Heavy Belt", "Magic", "Show"), ("Utility Belt", "Normal", "Show"),
            ("Heavy Belt", "Rare", "Hide"), ("Runemastered Heavy Belt", "Normal", "Hide"),
            ("Wide Belt", "Magic", "Hide"),
        ):
            name = f"Test Item\n{base}" if rarity == "Rare" else base
            item = f"Item Class: Belts\nRarity: {rarity}\n{name}\n--------"
            with self.subTest(base=base, rarity=rarity):
                self.assertEqual(updater.trace_filter(output, parse_item(item), base, item)[0], action)

    def test_base_lists_migrate_clear_and_remain_slot_scoped(self):
        legacy = {
            "belt_bases": ["Heavy Belt", "Utility Belt"],
            "equipment_visibility": {"belts": ["Magic", "Normal"], "rings": ["Magic"]},
        }
        migrated = normalize_filter_rules(legacy)
        self.assertNotIn("belt_bases", migrated)
        self.assertEqual(migrated["equipment_bases"], {"belts": ["Heavy Belt", "Utility Belt"]})
        self.assertEqual(
            equipment_bases(normalize_filter_rules({**legacy, "equipment_bases": {}})), {},
        )

        migrated["equipment_bases"]["rings"] = ["Gold Ring"]
        output = updater.render_filter("Test", self.now, updater.block("Show", 'Class == "Rings"'), rules=migrated)
        for cls, base, rarity, wanted in (
            ("Belts", "Utility Belt", "Normal", "Show"),
            ("Belts", "Runemastered Heavy Belt", "Magic", "Hide"),
            ("Rings", "Gold Ring", "Magic", "Show"),
            ("Rings", "Gold Ring", "Normal", "Hide"),
            ("Rings", "Diamond Ring", "Magic", "Hide"),
            ("Amulets", "Gold Amulet", "Normal", "Show"),
        ):
            raw = f"Item Class: {cls}\nRarity: {rarity}\n{base}\n--------"
            self.assertEqual(updater.trace_filter(output, parse_item(raw), base, raw)[0], wanted)

    def test_invalid_appearance_cannot_enter_preset(self):
        for style in ({"text": "#bad"}, {"sound": 17}, {"sound_file": "../song.mp3"}, {"volume": 200}):
            with self.subTest(style=style), self.assertRaises(ValueError):
                normalize_filter_rules({"item_visibility": {"Gold Ring": {"mode": "auto", "style": style}}})


class PoE1FilterTests(TestCase):
    def test_import_game_conditions(self):
        for game, bad in (("PoE 1", "WaystoneTier >= 15"), ("PoE 2", "LinkedSockets >= 5")):
            with self.subTest(game=game), self.assertRaisesRegex(ValueError, "Switch games"):
                check_game(f"Show\n    {bad}\n", game)
        self.assertIn("LinkedSockets", check_game("Show\n    LinkedSockets >= 5", "PoE 1"))

    def test_poe1_market_hybrid_and_expired_fallback(self):
        now = updater.utc_now()
        original = 'Hide\n    BaseType == "Divine Orb"\n\nShow\n'
        rules = normalize_filter_rules({
            "native_filters": {"my.filter": original}, "native_active": "my.filter",
            "native_mode": "Market + imported rules", "poe1_league": "Standard",
            "equipment_visibility": {"shields": ["Rare"]},
        })
        sample = {"league": "Standard", "league_request": "Standard", "updated": now.isoformat(),
                  "prices": {"Divine Orb": "200"}, "currencies": ["Divine Orb"]}
        body, priced = poe1.cached_filter(sample, {"rules": rules}, now)
        self.assertTrue(priced)
        self.assertIn('Class == "Shields"', body)
        self.assertNotIn("WaystoneTier", body)
        raw = "Item Class: Stackable Currency\nRarity: Currency\nDivine Orb\n--------"
        item = parse_item(raw)
        self.assertEqual(updater.trace_filter(body, item, item.base, raw)[0], "Show")
        for data, clock in (
            ({**sample, "league_request": "Hardcore"}, now),
            (sample, now + timedelta(hours=3)),
        ):
            body, priced = poe1.cached_filter(data, {"rules": rules}, clock)
            self.assertFalse(priced)
            self.assertEqual(updater.trace_filter(body, item, item.base, raw)[0], "Hide")
