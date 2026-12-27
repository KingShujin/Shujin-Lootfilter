import json
import base64
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import evi_shared_filter as shared
import refresh_market_filter as market


class SharedFilterTests(TestCase):
    def test_only_registered_live_directory_and_league_can_publish(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            live = folder / "live"
            marker = folder / "publisher"
            marker.write_text(json.dumps({"directory": str(live.resolve()), "league": "Trade"}), encoding="utf-8")
            body = "# Evi Market Adaptive | Test\nShow\n    BaseType == \"Gold\"\nHide\n"
            with patch.multiple(shared, STATE_DIR=folder, PUBLISH=marker, STATUS=folder / "status.json"), patch.object(
                shared, "publish_compiled_filter"
            ) as publish:
                profile = {"rules": {}}
                market.publish_for_profile(folder / "test", body, {"league": "Trade"}, profile)
                market.publish_for_profile(live, body, {"league": "Wrong league"}, profile)
                publish.assert_not_called()
                market.publish_for_profile(live, body, {"league": "Trade"}, profile)
                publish.assert_called_once_with({}, body, {"league": "Trade"})

    def test_follower_installs_exact_owner_filter_and_uses_it_without_local_prices(self):
        with TemporaryDirectory() as temp, patch.object(market, "request_filter_reload") as reload:
            folder = Path(temp)
            body = "# Evi Market Adaptive | Test\nShow\n    BaseType == \"Gold\"\nHide\n"
            sample = {"league": "Trade", "updated": "", "prices": {"Exalted Orb": "0.065"}}
            preset = shared.compiled_preset({"pickup_floor": "1c"}, body, sample)
            with patch.multiple(shared, APPLIED=folder/"applied.json", CACHE=folder/"cache.json"), patch.object(
                shared, "follower_install", return_value=True
            ), patch.object(shared, "current_preset", return_value=preset) as download:
                path = market.publish_for_profile(folder, "Show\n", {"league": "Trade"}, {"rules": {}})
                self.assertEqual(path.read_bytes(), body.encode())
                reload.assert_called_once_with(path)
                self.assertEqual(shared.compiled_market(shared.applied_preset(path)), sample)
                download.return_value = None
                market.publish_for_profile(folder, "Show\n", {"league": "Trade"}, {"rules": {}})
                self.assertEqual(path.read_bytes(), body.encode())
                market.publish_for_profile(folder, "Show\n", {"league": "Other"}, {"rules": {}})
                self.assertIn("Waiting for published filter", path.read_text())
                self.assertTrue(path.read_text().rstrip().endswith("Hide"))

    def test_rejects_a_mismatched_artifact_without_serving_a_permissive_file(self):
        sample = {"league": "Trade", "prices": {}, "updated": ""}
        with self.assertRaisesRegex(ValueError, "hide rule"):
            shared.compiled_preset({}, "# Evi Market Adaptive | Test\nShow\n", sample)
        preset = shared.compiled_preset({}, "# Evi Market Adaptive | Test\nHide\n", sample)
        preset["compiled"]["sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "checksum"):
            shared.parse_preset(json.dumps(preset).encode())

    def test_uploads_changed_rules_and_skips_duplicate_rebuilds(self):
        with TemporaryDirectory() as temp, patch.multiple(
            shared, PUBLISHED=Path(temp) / "published"
        ), patch.object(shared.shutil, "which", return_value="gh.exe"), patch.object(shared, "_github") as github:
            github.return_value = {"content": "", "sha": "prior-file"}
            first = shared.make_preset({"pickup_floor": "1c"})
            second = shared.make_preset({"pickup_floor": "2c"})
            shared.publish_preset(first)
            shared.publish_preset(first)
            shared.publish_preset(second)
            updates = [call.args[3] for call in github.call_args_list if call.args[1] == "PUT"]
            self.assertEqual([shared.parse_preset(base64.b64decode(data["content"])) for data in updates],
                             [first, second])

    def test_round_trip_keeps_drop_rules_without_local_sound_paths(self):
        preset = shared.make_preset({
            "pickup_floor": "1c",
            "item_visibility": {"Exalted Orb": {"mode": "show", "style": {"sound_file": "Alerts/loot.wav"}}},
        })
        self.assertEqual(shared.parse_preset(json.dumps(preset).encode()), preset)
        self.assertEqual(preset["rules"]["item_visibility"]["Exalted Orb"]["style"], {"sound": 1})
        preset["rules"]["pickup_floor"] = "2c"
        with self.assertRaisesRegex(ValueError, "revision"):
            shared.parse_preset(json.dumps(preset).encode())

    def test_followed_filter_survives_failed_refresh_and_can_be_replaced_by_personal_source(self):
        with TemporaryDirectory() as temp, patch.object(market, "request_filter_reload") as reload:
            folder = Path(temp)
            other = folder / "Other.filter"
            other.write_text("Show\n", encoding="utf-8")
            preset = shared.make_preset({"pickup_floor": "1c"})
            body = shared.SHARED_HEADER + preset["revision"] + "\nHide\n"
            with patch.multiple(shared, APPLIED=folder / "applied.json", CACHE=folder / "downloaded.json"):
                path = market.publish_managed_filters(folder, "Show\n", followed=(body, preset))
                reload.assert_called_once_with(path)
                newer = shared.make_preset({"pickup_floor": "2c"})
                shared.CACHE.write_text(json.dumps(newer), encoding="utf-8")
                market.publish_managed_filters(folder, "Show\n")
                self.assertEqual(path.read_text(encoding="utf-8"), body)
                self.assertEqual(shared.applied_preset(path), preset)
                market.publish_managed_filters(folder, "Show\n", use_personal=True)
                self.assertIsNone(shared.applied_preset(path))
                self.assertEqual(path.read_text(encoding="utf-8"), "Show\n")
                self.assertEqual(other.read_text(encoding="utf-8"), "Show\n")
