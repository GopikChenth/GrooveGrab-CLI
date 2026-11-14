from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from grovegrab.config import ConfigManager
from grovegrab.downloader import SpotDLDownloader, validate_url


class TestSpotDLDownloader(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.config = ConfigManager(config_dir=Path(self.temp_dir.name))
        self.downloader = SpotDLDownloader(self.config)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_validate_url_valid_types(self):
        cases = [
            ("https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT", "track", "4cOdK2wGLETKBW3PvgPWqT"),
            ("https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M", "playlist", "37i9dQZF1DXcBWIGoYBM5M"),
            ("https://open.spotify.com/album/4aawyAB9vmqN3uQ7FjRGTy", "album", "4aawyAB9vmqN3uQ7FjRGTy"),
            ("https://open.spotify.com/artist/06HL4z0CvFAxyc27GXpf02", "artist", "06HL4z0CvFAxyc27GXpf02"),
        ]
        for url, expected_type, expected_id in cases:
            res = validate_url(url)
            self.assertTrue(res["valid"])
            self.assertEqual(res["type"], expected_type)
            self.assertEqual(res["id"], expected_id)

    def test_validate_url_invalid(self):
        res = validate_url("https://youtube.com/watch?v=123")
        self.assertFalse(res["valid"])
        self.assertIn("Invalid Spotify URL", res["error"])

    def test_build_command_defaults(self):
        cmd = self.downloader._build_command("https://open.spotify.com/track/123", "/downloads")
        self.assertEqual(cmd[0], "spotdl")
        self.assertIn("--output", cmd)
        self.assertIn("/downloads", cmd)
        self.assertIn("--output-format", cmd)
        self.assertIn("mp3", cmd)
        self.assertIn("--bitrate", cmd)
        self.assertIn("320k", cmd)

    def test_build_command_with_overrides(self):
        cmd = self.downloader._build_command(
            "https://open.spotify.com/track/123",
            "/custom",
            audio_format="flac",
            quality="192k",
        )
        self.assertIn("/custom", cmd)
        self.assertIn("flac", cmd)
        self.assertIn("192k", cmd)

    def test_parse_line_total_tracks(self):
        updates = self.downloader._parse_line("Found 15 songs in playlist")
        self.assertEqual(updates.get("total_tracks"), 15)

    def test_parse_line_download_progress(self):
        line = 'Downloading: "Midnight City" - 65%'
        updates = self.downloader._parse_line(line)
        self.assertEqual(updates.get("current_track"), "Midnight City")
        track_update = updates.get("track_update", {})
        self.assertEqual(track_update.get("status"), "downloading")
        self.assertEqual(track_update.get("progress"), 65)

    def test_parse_line_completion(self):
        line = 'Downloaded: "Midnight City"'
        updates = self.downloader._parse_line(line)
        self.assertEqual(updates.get("current_track"), "Midnight City")
        track_update = updates.get("track_update", {})
        self.assertEqual(track_update.get("status"), "completed")
        self.assertEqual(track_update.get("progress"), 100)

    def test_get_collection_name_fallback_without_credentials(self):
        url = "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M"
        name = self.downloader.get_collection_name(url)
        self.assertEqual(name, "playlist_37i9dQZF")

    def test_get_collection_name_track_returns_none(self):
        url = "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT"
        self.assertIsNone(self.downloader.get_collection_name(url))

    def test_get_collection_name_invalid_url(self):
        self.assertIsNone(self.downloader.get_collection_name("invalid_url"))


if __name__ == "__main__":
    unittest.main()
