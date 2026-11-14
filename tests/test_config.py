import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from grovegrab.config import ConfigManager


class TestConfigManager(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.config_dir = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_default_config_creation(self):
        cfg = ConfigManager(config_dir=self.config_dir)
        self.assertEqual(cfg.get("audio_format"), "mp3")
        self.assertEqual(cfg.get("audio_quality"), "320k")
        self.assertFalse(cfg.has_credentials())

    def test_has_credentials(self):
        cfg = ConfigManager(config_dir=self.config_dir)
        self.assertFalse(cfg.has_credentials())
        cfg.update(client_id="my-id", client_secret="my-secret")
        self.assertTrue(cfg.has_credentials())

    def test_update_and_persistence(self):
        cfg = ConfigManager(config_dir=self.config_dir)
        cfg.update(audio_format="flac", audio_quality="256k")

        # Reload from disk
        cfg2 = ConfigManager(config_dir=self.config_dir)
        self.assertEqual(cfg2.get("audio_format"), "flac")
        self.assertEqual(cfg2.get("audio_quality"), "256k")

    def test_reset(self):
        cfg = ConfigManager(config_dir=self.config_dir)
        cfg.update(audio_format="flac")
        self.assertEqual(cfg.get("audio_format"), "flac")
        cfg.reset()
        self.assertEqual(cfg.get("audio_format"), "mp3")

    def test_malformed_config_falls_back_to_defaults(self):
        config_file = self.config_dir / "config.json"
        config_file.write_text("invalid json content {{{", encoding="utf-8")

        cfg = ConfigManager(config_dir=self.config_dir)
        self.assertEqual(cfg.get("audio_format"), "mp3")

    def test_termux_detection(self):
        cfg = ConfigManager(config_dir=self.config_dir)
        with patch.dict(os.environ, {"PREFIX": "/data/data/com.termux/files/usr"}):
            self.assertTrue(cfg.is_android)
            self.assertEqual(cfg.default_download_path, "/storage/emulated/0/Music/GroveGrab")


if __name__ == "__main__":
    unittest.main()
