import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import evi_market_helper as ui


class UpdateHandoffTests(TestCase):
    def test_restarts_only_the_idle_window_named_in_the_approved_request(self):
        root = Mock()
        root.tk.call.return_value = ""
        helper = SimpleNamespace(
            root=root, capture_item_draft=Mock(), rule_drafts={}, pending=None,
            pending_rebuild=None, pending_quote=None, settings_dialog=None,
        )
        with TemporaryDirectory() as temp:
            state = Path(temp)
            (state / "release-channel.json").write_text("{}", encoding="utf-8")
            (state / "software-update.json").write_text(
                '{"mode":"downloading","version":"v1.0.9"}', encoding="utf-8",
            )
            request = {"pid": os.getpid(), "version": "v1.0.9", "expires": ui.utc_now().timestamp() + 8}
            close = state / "app-update-close.json"
            with patch.multiple(ui, SETTINGS_PATH=state / "settings.json", __file__=str(state / "helper.py")):
                helper.rule_drafts = {"item": "draft"}
                close.write_text(json.dumps(request), encoding="utf-8")
                self.assertFalse(ui.MarketHelper.check_update_handoff(helper))
                report = json.loads((state / "app-update-window.json").read_text(encoding="utf-8"))
                self.assertFalse(report["ready"])
                helper.rule_drafts.clear()
                helper.settings_dialog = Mock()
                self.assertFalse(ui.MarketHelper.check_update_handoff(helper))
                helper.settings_dialog = None
                close.write_text(json.dumps({**request, "pid": 0}), encoding="utf-8")
                self.assertFalse(ui.MarketHelper.check_update_handoff(helper))
                root.destroy.assert_not_called()
                close.write_text(json.dumps(request), encoding="utf-8")
                self.assertTrue(ui.MarketHelper.check_update_handoff(helper))
                root.destroy.assert_called_once()
