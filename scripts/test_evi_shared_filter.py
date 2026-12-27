import json
import base64
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import evi_shared_filter as shared
import refresh_market_filter as market


class SharedFilterTests(TestCase):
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
            followed = shared.SHARED_HEADER + "revision\nHide\n"
            path = market.publish_managed_filters(folder, "Show\n", shared_body=followed)
            reload.assert_called_once_with(path)
            market.publish_managed_filters(folder, "Show\n")
            self.assertEqual(path.read_text(encoding="utf-8"), followed)
            market.publish_managed_filters(folder, "Show\n", use_personal=True)
            self.assertEqual(path.read_text(encoding="utf-8"), "Show\n")
            self.assertEqual(other.read_text(encoding="utf-8"), "Show\n")
