"""Regression checks for resolving filter alert preview sources."""

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from evi_alert_preview import built_in_sample, import_clip, local_sample
from evi_item_appearance import inherited_clip, inherited_sound


class AlertPreviewTests(TestCase):
    def test_builtin_download_is_bounded_and_reused(self):
        with TemporaryDirectory() as tmp, patch("evi_alert_preview.subprocess.run") as request:
            data = b"ID3" + bytes(100)
            request.return_value = subprocess.CompletedProcess([], 0, data)
            folder = Path(tmp)
            path = built_in_sample(3, folder)
            self.assertEqual(path.read_bytes(), data)
            self.assertEqual(built_in_sample(3, folder), path)
            request.assert_called_once()
            self.assertIn("--max-filesize", request.call_args.args[0])

    def test_bad_download_does_not_enter_cache(self):
        with TemporaryDirectory() as tmp, patch("evi_alert_preview.subprocess.run") as request:
            folder = Path(tmp)
            request.return_value = subprocess.CompletedProcess([], 0, b"not a clip")
            with self.assertRaises(ValueError):
                built_in_sample(7, folder)
            self.assertEqual(list(folder.iterdir()), [])
            with self.assertRaises(ValueError):
                built_in_sample(17, folder)
            request.assert_called_once()

    def test_custom_clip_paths_stay_under_current_game_folder(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            local = root / "Game"
            source = root / "Map note.wav"
            source.write_bytes(b"clip data")
            relative = import_clip(source, local)
            self.assertEqual(import_clip(source, local), relative)
            self.assertEqual(local_sample(local, relative).read_bytes(), source.read_bytes())
            for invalid in ("../Map note.wav", "missing.wav", "https://example.com/tone.wav"):
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    local_sample(local, invalid)

    def test_inherited_alert_handles_silence_and_fallback_volume(self):
        self.assertEqual(inherited_sound({"PlayAlertSound": "None"}), (None, 100))
        self.assertEqual(inherited_sound({"PlayAlertSound": "2"}), (2, 50))
        self.assertEqual(inherited_sound({"PlayAlertSoundPositional": "5 240"}), (5, 240))
        self.assertEqual(inherited_clip({"CustomAlertSound": '"Some Clip.wav;Other Clip.wav" 120'}),
                         ("Some Clip.wav", 120))
