"""CLI flows: first run, config, logs, batch results, banner and main()."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from typer.testing import CliRunner

from grovegrab import cli
from grovegrab.cli import app

URL = "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT"


class TestFirstRun(unittest.TestCase):
    def setUp(self):
        self.runner = CliRunner()

    def test_interactive_setup_then_download(self):
        done = {"id": "x", "status": "completed", "failed_tracks": 0}
        with patch("grovegrab.cli.config_manager.has_credentials", return_value=False), \
                patch("grovegrab.cli._is_interactive", return_value=True), \
                patch("grovegrab.cli.Confirm.ask", return_value=True), \
                patch("grovegrab.cli.ui.run_setup_wizard") as wizard, \
                patch("grovegrab.cli.download_manager.start_download_async", return_value=None), \
                patch("grovegrab.cli.ui.show_live_progress"), \
                patch("grovegrab.cli.download_manager.get_task", return_value=done):
            result = self.runner.invoke(app, ["dl", URL])
        wizard.assert_called_once()
        self.assertIn("Setup complete", result.stdout)
        self.assertEqual(result.exit_code, 0)

    def test_declining_setup_exits_with_error(self):
        with patch("grovegrab.cli.config_manager.has_credentials", return_value=False), \
                patch("grovegrab.cli._is_interactive", return_value=True), \
                patch("grovegrab.cli.Confirm.ask", return_value=False):
            result = self.runner.invoke(app, ["dl", URL])
        self.assertEqual(result.exit_code, 1)
        self.assertIn("Remember to run", result.stdout)


class TestCommands(unittest.TestCase):
    def setUp(self):
        self.runner = CliRunner()

    def test_version_shows_banner(self):
        result = self.runner.invoke(app, ["version"])
        self.assertEqual(result.exit_code, 0)
        self.assertGreater(len(result.stdout.splitlines()), 3)

    def test_config_show_reset_and_hint(self):
        with patch("grovegrab.cli.ui.show_config") as show:
            self.assertEqual(self.runner.invoke(app, ["config", "--show"]).exit_code, 0)
        show.assert_called_once()
        with patch("grovegrab.cli.Confirm.ask", return_value=True), \
                patch("grovegrab.cli.config_manager.reset") as reset:
            result = self.runner.invoke(app, ["config", "--reset"])
        reset.assert_called_once()
        self.assertIn("Configuration reset", result.stdout)
        self.assertIn("--show", self.runner.invoke(app, ["config"]).stdout)

    def test_auth_runs_wizard(self):
        with patch("grovegrab.cli.ui.run_setup_wizard") as wizard:
            self.assertEqual(self.runner.invoke(app, ["auth"]).exit_code, 0)
        wizard.assert_called_once()

    def test_logs_and_follow(self):
        target = {"id": "task-123"}
        with patch("grovegrab.cli.download_manager.resolve_task_by_prefix", return_value=(target, [target])):
            with patch("grovegrab.cli.ui.show_logs") as show, patch("grovegrab.cli.ui.follow_logs") as follow:
                self.runner.invoke(app, ["logs", "task"])
                self.runner.invoke(app, ["logs", "task", "-f"])
        show.assert_called_once_with("task-123")
        follow.assert_called_once_with("task-123")

    def test_list_table(self):
        tasks = [{"id": "abc", "status": "running", "created_at": "1", "progress": 10}]
        with patch("grovegrab.cli.download_manager.get_all_tasks", return_value=tasks):
            result = self.runner.invoke(app, ["list"])
        self.assertIn("running", result.stdout)

    def test_batch_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            urls = Path(tmp) / "urls.txt"
            urls.write_text(URL + "\n")
            failed = [{"id": "a", "status": "failed"}]
            with patch("grovegrab.cli.ui.batch_download", return_value=failed):
                self.assertEqual(self.runner.invoke(app, ["batch", str(urls)]).exit_code, 1)
            with patch("grovegrab.cli.ui.batch_download", side_effect=KeyboardInterrupt):
                self.assertEqual(self.runner.invoke(app, ["batch", str(urls)]).exit_code, 130)

    def test_retry_ctrl_c_cancels(self):
        target = {"id": "task-failed-123"}
        thread = MagicMock()
        with patch("grovegrab.cli.download_manager.resolve_task_by_prefix", return_value=(target, [target])), \
                patch("grovegrab.cli.download_manager.retry_failed", return_value=thread), \
                patch("grovegrab.cli.ui.show_live_progress", side_effect=KeyboardInterrupt), \
                patch("grovegrab.cli.download_manager.cancel_task") as cancel:
            result = self.runner.invoke(app, ["retry", "task"])
        self.assertEqual(result.exit_code, 130)
        cancel.assert_called_once_with("task-failed-123")
        thread.join.assert_called_once()


class TestMain(unittest.TestCase):
    def test_keyboard_interrupt_and_errors(self):
        with patch("grovegrab.cli.app", side_effect=KeyboardInterrupt):
            with self.assertRaises(SystemExit) as ctx:
                cli.main()
        self.assertEqual(ctx.exception.code, 130)
        with patch("grovegrab.cli.app", side_effect=RuntimeError("boom")):
            with self.assertRaises(SystemExit) as ctx:
                cli.main()
        self.assertEqual(ctx.exception.code, 1)


if __name__ == "__main__":
    unittest.main()
