import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from typer.testing import CliRunner

from grovegrab import doctor
from grovegrab.config import ConfigManager


class TestDoctorChecks(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.config_dir = Path(self.temp_dir.name)
        self.config = ConfigManager(config_dir=self.config_dir)
        self.config.update(default_download_path=str(self.config_dir / "music"))

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_python(self):
        self.assertEqual(doctor.check_python().status, doctor.OK)

    def test_ffmpeg_found_and_missing(self):
        self.assertEqual(doctor.check_ffmpeg(lambda: "/usr/bin/ffmpeg").status, doctor.OK)
        missing = doctor.check_ffmpeg(lambda: None)
        self.assertEqual(missing.status, doctor.FAIL)
        self.assertIn("--download-ffmpeg", missing.fix)

    def test_spotdl_start_failure_is_reported(self):
        def broken(*args, **kwargs):
            return subprocess.CompletedProcess(args, 1, "", "ModuleNotFoundError: No module named 'pkg_resources'")

        with patch.object(doctor.metadata, "version", return_value="4.6.0"):
            check = doctor.check_spotdl(run=broken)
        self.assertEqual(check.status, doctor.FAIL)
        self.assertIn("pkg_resources", check.detail)

    def test_spotdl_3_is_rejected(self):
        with patch.object(doctor.metadata, "version", return_value="3.9.6"):
            self.assertEqual(doctor.check_spotdl().status, doctor.FAIL)

    def test_credentials(self):
        self.assertEqual(doctor.check_credentials(self.config).status, doctor.FAIL)
        self.config.update(client_id="id", client_secret="secret")
        self.assertEqual(doctor.check_credentials(self.config).detail, "from config file")
        with patch.dict(os.environ, {"GROVEGRAB_CLIENT_ID": "a", "GROVEGRAB_CLIENT_SECRET": "b"}):
            self.assertEqual(doctor.check_credentials(self.config).detail, "from environment")

    @unittest.skipUnless(os.name == "posix", "POSIX permissions")
    def test_config_permissions(self):
        self.assertEqual(doctor.check_config_permissions(self.config).status, doctor.OK)
        os.chmod(self.config.config_file, 0o644)
        check = doctor.check_config_permissions(self.config)
        self.assertEqual(check.status, doctor.WARN)
        self.assertIn("chmod 600", check.fix)

    def test_download_folder(self):
        self.assertEqual(doctor.check_download_folder(self.config).status, doctor.OK)
        blocker = self.config_dir / "file"
        blocker.write_text("x")
        self.config.update(default_download_path=str(blocker / "sub"))
        self.assertEqual(doctor.check_download_folder(self.config).status, doctor.FAIL)

    def test_network(self):
        checks = doctor.check_network(probe=lambda url: None if "spotify" in url else "timed out")
        self.assertEqual([c.status for c in checks], [doctor.OK, doctor.FAIL])
        self.assertIn("timed out", checks[1].detail)

    def test_spotify_login_rejected(self):
        from spotipy.oauth2 import SpotifyOauthError

        self.config.update(client_id="id", client_secret="wrong")
        with patch("spotipy.oauth2.SpotifyClientCredentials.get_access_token",
                   side_effect=SpotifyOauthError("invalid_client")):
            check = doctor.check_spotify_login(self.config)
        self.assertEqual(check.status, doctor.FAIL)

    def test_run_checks_offline_skips_network(self):
        spotdl_ok = doctor.Check("spotdl", "ok", "x")
        with patch.object(doctor, "check_network") as net, patch.object(doctor, "check_spotdl", return_value=spotdl_ok):
            names = [c.name for c in doctor.run_checks(self.config, network=False)]
        net.assert_not_called()
        self.assertNotIn("Spotify login", names)


class TestDoctorNetworkProbe(unittest.TestCase):
    """_reachable against a real local HTTP server and a closed port."""

    def test_any_http_answer_counts_as_reachable(self):
        import http.server
        import threading

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_HEAD(self):
                self.send_response(404 if self.path == "/missing" else 200)
                self.end_headers()

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            base = f"http://127.0.0.1:{server.server_address[1]}"
            with patch.dict(os.environ, {"NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}):
                self.assertIsNone(doctor._reachable(base))
                self.assertIsNone(doctor._reachable(base + "/missing"))
        finally:
            server.shutdown()
            server.server_close()

    def test_unreachable_host_reports_error(self):
        import socket

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        with patch.dict(os.environ, {"NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}):
            self.assertIsNotNone(doctor._reachable(f"http://127.0.0.1:{port}", timeout=2))

    def test_full_run_with_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = ConfigManager(config_dir=Path(tmp))
            config.update(client_id="id", client_secret="secret", default_download_path=str(Path(tmp) / "m"))
            ok = doctor.Check("x", doctor.OK, "")
            with patch.object(doctor, "check_spotdl", return_value=ok), \
                    patch.object(doctor, "_reachable", return_value=None), \
                    patch.object(doctor, "check_spotify_login", return_value=doctor.Check("Spotify login", "ok", "")):
                names = [c.name for c in doctor.run_checks(config)]
        self.assertIn("Network: Spotify", names)
        self.assertEqual(names[-1], "Spotify login")


class TestDoctorCommand(unittest.TestCase):
    def test_json_output_and_exit_code(self):
        from grovegrab.cli import app

        checks = [doctor.Check("A", doctor.OK, "fine"), doctor.Check("B", doctor.FAIL, "bad", "fix it")]
        with patch("grovegrab.doctor.run_checks", return_value=checks):
            result = CliRunner().invoke(app, ["doctor", "--json"])
        self.assertEqual(result.exit_code, 1)
        expected = {"name": "B", "status": "fail", "detail": "bad", "fix": "fix it"}
        self.assertEqual(json.loads(result.stdout)[1], expected)

        with patch("grovegrab.doctor.run_checks", return_value=checks[:1]):
            result = CliRunner().invoke(app, ["doctor"])
        self.assertEqual(result.exit_code, 0)
        self.assertIn("Everything looks good", result.stdout)


if __name__ == "__main__":
    unittest.main()
