from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from grovegrab.config import ConfigManager
from grovegrab.downloader import SpotDLDownloader, sanitize_folder_name, validate_url

TRACK_URL = "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT"
PLAYLIST_URL = "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M"


class TestValidateUrl(unittest.TestCase):
    def test_valid_types(self):
        cases = [
            (TRACK_URL, "track", "4cOdK2wGLETKBW3PvgPWqT"),
            (PLAYLIST_URL, "playlist", "37i9dQZF1DXcBWIGoYBM5M"),
            ("https://open.spotify.com/album/4aawyAB9vmqN3uQ7FjRGTy", "album", "4aawyAB9vmqN3uQ7FjRGTy"),
            ("https://open.spotify.com/artist/06HL4z0CvFAxyc27GXpf02", "artist", "06HL4z0CvFAxyc27GXpf02"),
        ]
        for url, expected_type, expected_id in cases:
            res = validate_url(url)
            self.assertTrue(res["valid"], url)
            self.assertEqual(res["type"], expected_type)
            self.assertEqual(res["id"], expected_id)

    def test_real_world_forms_are_normalized(self):
        for url in (
            f"{TRACK_URL}?si=abc123",
            "https://open.spotify.com/intl-de/track/4cOdK2wGLETKBW3PvgPWqT",
            "open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT",
            "spotify:track:4cOdK2wGLETKBW3PvgPWqT",
            f"  {TRACK_URL}  ",
        ):
            res = validate_url(url)
            self.assertTrue(res["valid"], url)
            self.assertEqual(res["url"], TRACK_URL)

    def test_invalid(self):
        res = validate_url("https://youtube.com/watch?v=123")
        self.assertFalse(res["valid"])
        self.assertIn("Invalid Spotify URL", res["error"])

    def test_rejects_option_injection_and_extra_content(self):
        for url in (
            f"--ffmpeg=/tmp/evil#{TRACK_URL}",
            f"--output=/etc/x {TRACK_URL}",
            f"https://www.youtube.com/watch?v=X|{TRACK_URL}",
            f"{TRACK_URL}|https://www.youtube.com/watch?v=X",
            "https://evil.example/open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT",
            "https://open.spotify.com/track/123",
        ):
            self.assertFalse(validate_url(url)["valid"], url)


class TestSanitizeFolderName(unittest.TestCase):
    def test_traversal_and_dots(self):
        for name in ("..", ".", "...", " .. "):
            self.assertEqual(sanitize_folder_name(name), "")
        self.assertEqual(sanitize_folder_name("../../etc"), "_.._etc")

    def test_invalid_characters_and_braces(self):
        self.assertEqual(sanitize_folder_name('a<b>c:d"e/f\\g|h?i*j{k}'), "a_b_c_d_e_f_g_h_i_j_k_")

    def test_control_characters_removed(self):
        self.assertEqual(sanitize_folder_name("Chill\x00\x1b[31m Mix\n"), "Chill[31m Mix")

    def test_windows_reserved_names(self):
        self.assertEqual(sanitize_folder_name("CON"), "CON_")
        self.assertEqual(sanitize_folder_name("nul.txt"), "nul.txt_")
        self.assertEqual(sanitize_folder_name("Console"), "Console")

    def test_trailing_dots_and_length(self):
        self.assertEqual(sanitize_folder_name("Hits..."), "Hits")
        self.assertEqual(len(sanitize_folder_name("x" * 300)), 100)


class TestSpotDLDownloader(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.config = ConfigManager(config_dir=Path(self.temp_dir.name))
        self.downloader = SpotDLDownloader(self.config)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_build_command_defaults(self):
        cmd = self.downloader._build_command(TRACK_URL, "/downloads")
        self.assertEqual(cmd[:3], [sys.executable, "-m", "spotdl"])
        self.assertEqual(cmd[cmd.index("--format") + 1], "mp3")
        self.assertEqual(cmd[cmd.index("--bitrate") + 1], "320k")
        self.assertTrue(cmd[cmd.index("--output") + 1].startswith("/downloads"))
        self.assertIn("--simple-tui", cmd)
        # The URL always comes after "--" so it can't be read as an option.
        self.assertEqual(cmd[-3:], ["--", "download", TRACK_URL])

    def test_build_command_with_overrides(self):
        cmd = self.downloader._build_command(TRACK_URL, "/custom", audio_format="flac", quality="192k")
        self.assertTrue(cmd[cmd.index("--output") + 1].startswith("/custom"))
        self.assertEqual(cmd[cmd.index("--format") + 1], "flac")
        self.assertEqual(cmd[cmd.index("--bitrate") + 1], "192k")

    def test_build_command_rejects_bad_values(self):
        with self.assertRaises(ValueError):
            self.downloader._build_command(TRACK_URL, "/d", audio_format="exe")
        with self.assertRaises(ValueError):
            self.downloader._build_command(TRACK_URL, "/d", quality="999k")
        with self.assertRaises(ValueError):
            self.downloader._build_command(f"--ffmpeg=x#{TRACK_URL}", "/d")

    def test_download_reports_bad_values_without_running_spotdl(self):
        with patch("grovegrab.downloader.subprocess.Popen") as popen:
            result = self.downloader.download(
                "t", TRACK_URL, "/d", lambda *a: None, lambda m: None, audio_format="exe"
            )
        popen.assert_not_called()
        self.assertFalse(result["success"])
        self.assertIn("Unsupported audio format", result["error"])

    def test_failed_run_reports_last_spotdl_error(self):
        script = "print('Processing query: x'); print('ProxyError: cannot reach api.spotify.com'); raise SystemExit(1)"
        with patch.object(self.downloader, "_build_command", return_value=[sys.executable, "-c", script]):
            result = self.downloader.download("t", TRACK_URL, "/d", lambda *a: None, lambda m: None)
        self.assertFalse(result["success"])
        self.assertEqual(result["error"], "spotdl exited with code 1: ProxyError: cannot reach api.spotify.com")

    def test_parse_found_songs(self):
        updates = self.downloader._parse_line("Found 15 songs in Chill Mix (Playlist)")
        self.assertEqual(updates.get("total_tracks"), 15)

    def test_parse_status_lines(self):
        cases = [
            ("M83 - Midnight City: Searching for song", "searching", 25),
            ("M83 - Midnight City: Downloading", "downloading", 70),
            ("M83 - Midnight City: Embedding metadata", "downloading", 95),
            ("M83 - Midnight City: Done", "completed", 100),
            ("M83 - Midnight City: Skipped", "completed", 100),
        ]
        for line, status, progress in cases:
            updates = self.downloader._parse_line(line)
            self.assertEqual(updates["current_track"], "M83 - Midnight City", line)
            expected = {"title": "M83 - Midnight City", "status": status, "progress": progress}
            self.assertEqual(updates["track_update"], expected)

    def test_parse_title_containing_colon(self):
        updates = self.downloader._parse_line("Artist - Intro: Part 1: Downloading")
        self.assertEqual(updates["track_update"]["title"], "Artist - Intro: Part 1")

    def test_parse_downloaded_and_skipping_lines(self):
        updates = self.downloader._parse_line('Downloaded "M83 - Midnight City": https://music.youtube.com/watch?v=x')
        self.assertEqual(updates["track_update"]["status"], "completed")
        updates = self.downloader._parse_line("Skipping M83 - Midnight City (file already exists) ")
        expected = {"title": "M83 - Midnight City", "status": "completed", "progress": 100}
        self.assertEqual(updates["track_update"], expected)

    def test_parse_error_lines(self):
        updates = self.downloader._parse_line("LookupError: No results found for song: M83 - Midnight City")
        self.assertIn("track_error", updates)
        self.assertEqual(updates["track_update"], {"title": "M83 - Midnight City", "status": "failed"})

        updates = self.downloader._parse_line("AudioProviderError: YT-DLP download error - https://x")
        self.assertIn("track_error", updates)
        self.assertNotIn("track_update", updates)

    def test_parse_unrelated_line(self):
        self.assertEqual(self.downloader._parse_line("Processing query: https://open.spotify.com/..."), {})

    def test_spotify_client_keeps_token_in_memory(self):
        self.config.update(client_id="id", client_secret="secret")
        sp = self.downloader._get_spotify_client()
        from spotipy.cache_handler import MemoryCacheHandler

        self.assertIsInstance(sp.auth_manager.cache_handler, MemoryCacheHandler)

    def test_get_collection_name_fallback_without_credentials(self):
        self.assertEqual(self.downloader.get_collection_name(PLAYLIST_URL), "playlist_37i9dQZF")

    def test_get_collection_name_sanitizes_hostile_names(self):
        self.config.update(client_id="id", client_secret="secret")
        fake = MagicMock()
        fake.playlist.return_value = {"name": ".."}
        with patch.object(self.downloader, "_get_spotify_client", return_value=fake):
            self.assertEqual(self.downloader.get_collection_name(PLAYLIST_URL), "playlist_37i9dQZF")
        fake.playlist.return_value = {"name": "My/Mix"}
        with patch.object(self.downloader, "_get_spotify_client", return_value=fake):
            self.assertEqual(self.downloader.get_collection_name(PLAYLIST_URL), "My_Mix")

    def test_get_collection_name_track_returns_none(self):
        self.assertIsNone(self.downloader.get_collection_name(TRACK_URL))

    def test_get_collection_name_invalid_url(self):
        self.assertIsNone(self.downloader.get_collection_name("invalid_url"))


class TestRealSpotDLSmoke(unittest.TestCase):
    """Runs the command GroveGrab builds through the real spotdl parser.

    This is the test that would have caught the spotdl 3.x breakages.
    """

    def test_command_parses_with_installed_spotdl(self):
        try:
            from spotdl.utils.arguments import parse_arguments
        except Exception as e:  # pragma: no cover - only when spotdl is missing
            self.skipTest(f"spotdl not importable: {e}")

        with tempfile.TemporaryDirectory() as tmp:
            downloader = SpotDLDownloader(ConfigManager(config_dir=Path(tmp)))
            cmd = downloader._build_command(TRACK_URL, "/music", audio_format="flac", quality="256k")

        with patch.object(sys, "argv", ["spotdl", *cmd[3:]]):
            args = parse_arguments()
        self.assertEqual(args.operation, "download")
        self.assertEqual(args.query, [TRACK_URL])
        self.assertEqual(args.format, "flac")
        self.assertEqual(args.bitrate, "256k")
        self.assertTrue(args.output.startswith("/music"))

    def test_spotdl_runs_as_module(self):
        import subprocess

        try:
            import spotdl  # noqa: F401
        except Exception as e:  # pragma: no cover
            self.skipTest(f"spotdl not importable: {e}")
        result = subprocess.run(
            [sys.executable, "-m", "spotdl", "--version"], capture_output=True, text=True, timeout=120
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
