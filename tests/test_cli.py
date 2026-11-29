from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from typer.testing import CliRunner

from grovegrab.cli import app


class TestCLI(unittest.TestCase):
    def setUp(self):
        self.runner = CliRunner()

    def test_version_command(self):
        result = self.runner.invoke(app, ["version"])
        self.assertEqual(result.exit_code, 0)
        self.assertIn("GroveGrab CLI", result.stdout)
        self.assertIn("v1.0.7", result.stdout)

    def test_download_invalid_url(self):
        with patch("grovegrab.cli.check_first_run", return_value=False):
            result = self.runner.invoke(app, ["dl", "https://invalid.com/track/123"])
            self.assertEqual(result.exit_code, 1)
            self.assertIn("Invalid URL", result.stdout)

    def test_cancel_nonexistent_task(self):
        with patch("grovegrab.cli.download_manager.resolve_task_by_prefix", return_value=(None, [])):
            result = self.runner.invoke(app, ["cancel", "nonexistent"])
            self.assertEqual(result.exit_code, 1)
            self.assertIn("Task not found", result.stdout)

    def test_cancel_ambiguous_task(self):
        matches = [{"id": "abc-1"}, {"id": "abc-2"}]
        with patch("grovegrab.cli.download_manager.resolve_task_by_prefix", return_value=(None, matches)):
            result = self.runner.invoke(app, ["cancel", "abc"])
            self.assertEqual(result.exit_code, 1)
            self.assertIn("Multiple tasks match", result.stdout)

    def test_cancel_successful(self):
        target = {"id": "task-running-123"}
        with patch("grovegrab.cli.download_manager.resolve_task_by_prefix", return_value=(target, [target])):
            with patch("grovegrab.cli.download_manager.cancel_task", return_value=True):
                result = self.runner.invoke(app, ["cancel", "task-run"])
                self.assertEqual(result.exit_code, 0)
                self.assertIn("cancelled", result.stdout)

    def test_retry_nonexistent_task(self):
        with patch("grovegrab.cli.download_manager.resolve_task_by_prefix", return_value=(None, [])):
            result = self.runner.invoke(app, ["retry", "nonexistent"])
            self.assertEqual(result.exit_code, 1)
            self.assertIn("Task not found", result.stdout)

    def test_retry_successful(self):
        target = {"id": "task-failed-123"}
        with patch("grovegrab.cli.download_manager.resolve_task_by_prefix", return_value=(target, [target])):
            with patch("grovegrab.cli.download_manager.retry_failed", return_value=MagicMock()):
                with patch("grovegrab.cli.watch_task", return_value=0) as mock_watch:
                    result = self.runner.invoke(app, ["retry", "task-failed"])
                    self.assertEqual(result.exit_code, 0)
                    self.assertIn("restarted", result.stdout)
                    mock_watch.assert_called_once()

    def test_batch_missing_file(self):
        result = self.runner.invoke(app, ["batch", "/nonexistent/file.txt"])
        self.assertEqual(result.exit_code, 1)
        self.assertIn("File not found", result.stdout)

    def test_batch_empty_file(self):
        with tempfile.NamedTemporaryFile("w+", delete=False) as f:
            f.write("\n\n")
            f.flush()
            temp_path = f.name

        try:
            result = self.runner.invoke(app, ["batch", temp_path])
            self.assertEqual(result.exit_code, 1)
            self.assertIn("No URLs found", result.stdout)
        finally:
            Path(temp_path).unlink(missing_ok=True)

    def test_batch_valid_urls(self):
        with tempfile.NamedTemporaryFile("w+", delete=False) as f:
            f.write("https://open.spotify.com/track/123\nhttps://open.spotify.com/track/456\n")
            f.flush()
            temp_path = f.name

        try:
            with patch("grovegrab.cli.ui.batch_download") as mock_batch:
                result = self.runner.invoke(app, ["batch", temp_path])
                self.assertEqual(result.exit_code, 0)
                mock_batch.assert_called_once()
                urls_passed = mock_batch.call_args[0][0]
                self.assertEqual(len(urls_passed), 2)
        finally:
            Path(temp_path).unlink(missing_ok=True)

    def test_retry_not_retryable(self):
        target = {"id": "task-done-123", "status": "completed"}
        with patch("grovegrab.cli.download_manager.resolve_task_by_prefix", return_value=(target, [target])):
            with patch("grovegrab.cli.download_manager.retry_failed", return_value=None):
                result = self.runner.invoke(app, ["retry", "task-done"])
                self.assertEqual(result.exit_code, 1)
                self.assertIn("Nothing to retry", result.stdout)

    def test_cancel_reports_current_status(self):
        target = {"id": "task-done-123", "status": "completed"}
        with patch("grovegrab.cli.download_manager.resolve_task_by_prefix", return_value=(target, [target])):
            with patch("grovegrab.cli.download_manager.cancel_task", return_value=False):
                result = self.runner.invoke(app, ["cancel", "task-done"])
                self.assertEqual(result.exit_code, 1)
                self.assertIn("status: completed", result.stdout)

    def test_exit_codes(self):
        from grovegrab.cli import exit_code_for

        self.assertEqual(exit_code_for([{"status": "completed", "failed_tracks": 0}]), 0)
        self.assertEqual(exit_code_for([{"status": "completed", "failed_tracks": 2}]), 1)
        self.assertEqual(exit_code_for([{"status": "failed"}]), 1)
        self.assertEqual(exit_code_for([{"status": "cancelled"}]), 1)
        self.assertEqual(exit_code_for([None]), 1)

    def test_download_exit_code_follows_task_result(self):
        failed_task = {"id": "x", "status": "failed", "error": "boom"}
        with patch("grovegrab.cli.check_first_run", return_value=False), \
                patch("grovegrab.cli.download_manager.start_download_async", return_value=None), \
                patch("grovegrab.cli.ui.show_live_progress"), \
                patch("grovegrab.cli.download_manager.get_task", return_value=failed_task):
            result = self.runner.invoke(app, ["dl", "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT"])
        self.assertEqual(result.exit_code, 1)

    def test_download_ctrl_c_cancels_task(self):
        with patch("grovegrab.cli.check_first_run", return_value=False), \
                patch("grovegrab.cli.download_manager.start_download_async", return_value=None), \
                patch("grovegrab.cli.ui.show_live_progress", side_effect=KeyboardInterrupt), \
                patch("grovegrab.cli.download_manager.cancel_task") as mock_cancel:
            result = self.runner.invoke(app, ["dl", "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT"])
        self.assertEqual(result.exit_code, 130)
        mock_cancel.assert_called_once()

    def test_list_json(self):
        import json

        tasks = [
            {"id": "a", "status": "running", "created_at": "2026-01-01", "logs": ["x"]},
            {"id": "b", "status": "completed", "created_at": "2026-01-02"},
            {"id": "c", "status": "queued", "created_at": "2026-01-03"},
        ]
        with patch("grovegrab.cli.download_manager.get_all_tasks", return_value=tasks):
            active = json.loads(self.runner.invoke(app, ["list", "--json"]).stdout)
            everything = json.loads(self.runner.invoke(app, ["list", "--all", "--json"]).stdout)
        self.assertEqual([t["id"] for t in active], ["c", "a"])
        self.assertEqual([t["id"] for t in everything], ["c", "b", "a"])
        self.assertNotIn("logs", active[0])

    def test_legacy_options_still_accepted(self):
        done = {"id": "x", "status": "completed", "failed_tracks": 0}
        url = "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT"
        for args in (["--watch"], ["--no-watch"], ["-w"], ["--detach"], ["-d"]):
            with patch("grovegrab.cli.check_first_run", return_value=False), \
                    patch("grovegrab.cli.download_manager.start_download_async", return_value=None), \
                    patch("grovegrab.cli.ui.show_live_progress") as mock_watch, \
                    patch("grovegrab.cli.download_manager.get_task", return_value=done):
                result = self.runner.invoke(app, ["dl", url, *args])
            self.assertEqual(result.exit_code, 0, args)
            mock_watch.assert_called_once()
        self.assertEqual(self.runner.invoke(app, ["auth", "--no-interactive"]).exit_code, 0)

    def test_missing_credentials_without_terminal_fails_fast(self):
        with patch("grovegrab.cli.config_manager.has_credentials", return_value=False):
            result = self.runner.invoke(app, ["dl", "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT"])
        self.assertEqual(result.exit_code, 1)
        self.assertIn("GROVEGRAB_CLIENT_ID", result.stdout)


if __name__ == "__main__":
    unittest.main()
