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
        self.assertIn("v1.0.6", result.stdout)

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
            with patch("grovegrab.cli.download_manager.retry_failed", return_value=True):
                result = self.runner.invoke(app, ["retry", "task-failed"])
                self.assertEqual(result.exit_code, 0)
                self.assertIn("restarted", result.stdout)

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


if __name__ == "__main__":
    unittest.main()
