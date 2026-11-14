from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from grovegrab.config import ConfigManager
from grovegrab.core import DownloadManager
from grovegrab.downloader import SpotDLDownloader
from grovegrab.tasks import TaskManager


class TestDownloadManager(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.config_dir = Path(self.temp_dir.name)
        self.config = ConfigManager(config_dir=self.config_dir)
        self.tasks = TaskManager(self.config_dir)
        self.downloader = SpotDLDownloader(self.config)
        self.dm = DownloadManager(config=self.config, tasks=self.tasks, downloader=self.downloader)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_start_download_fails_without_credentials(self):
        self.dm.start_download("task-no-cred", "https://open.spotify.com/track/123", "/downloads")
        task = self.tasks.get("task-no-cred")
        self.assertIsNotNone(task)
        self.assertEqual(task["status"], "failed")
        self.assertTrue(any("credentials not configured" in log for log in task["logs"]))

    def test_start_download_success_flow(self):
        self.config.update(client_id="id", client_secret="secret")
        mock_result = {"success": True}

        download_dir = str(self.config_dir / "music")
        with patch.object(self.downloader, "get_collection_name", return_value="Great Playlist"):
            with patch.object(self.downloader, "download", return_value=mock_result) as mock_dl:
                self.dm.start_download(
                    "task-success",
                    "https://open.spotify.com/playlist/123",
                    download_dir,
                    audio_format="flac",
                    quality="320k",
                )

                mock_dl.assert_called_once()
                call_kwargs = mock_dl.call_args.kwargs
                self.assertEqual(call_kwargs["audio_format"], "flac")
                self.assertEqual(call_kwargs["quality"], "320k")

        task = self.tasks.get("task-success")
        self.assertEqual(task["status"], "completed")
        self.assertEqual(task["progress"], 100)
        self.assertIn("Great Playlist", task["download_path"])

    def test_start_download_failure_flow(self):
        self.config.update(client_id="id", client_secret="secret")
        mock_result = {"success": False, "error": "SpotDL returned 1"}

        download_dir = str(self.config_dir / "music")
        with patch.object(self.downloader, "get_collection_name", return_value=None):
            with patch.object(self.downloader, "download", return_value=mock_result):
                self.dm.start_download("task-fail", "https://open.spotify.com/track/123", download_dir)

        task = self.tasks.get("task-fail")
        self.assertEqual(task["status"], "failed")
        self.assertTrue(any("SpotDL returned 1" in log for log in task["logs"]))

    def test_resolve_task_by_prefix(self):
        self.tasks.create_task("aaaa-1234", "https://spotify.com/1", "/d")
        self.tasks.create_task("aaab-5678", "https://spotify.com/2", "/d")
        self.tasks.create_task("bbbb-9999", "https://spotify.com/3", "/d")

        unique, matches = self.dm.resolve_task_by_prefix("bbbb")
        self.assertIsNotNone(unique)
        self.assertEqual(unique["id"], "bbbb-9999")
        self.assertEqual(len(matches), 1)

        ambiguous, matches = self.dm.resolve_task_by_prefix("aaa")
        self.assertIsNone(ambiguous)
        self.assertEqual(len(matches), 2)

        not_found, matches = self.dm.resolve_task_by_prefix("zzz")
        self.assertIsNone(not_found)
        self.assertEqual(len(matches), 0)

    def test_cancel_task(self):
        self.tasks.create_task("task-cancel", "https://spotify.com", "/d")
        with patch.object(self.downloader, "cancel") as mock_cancel:
            self.assertTrue(self.dm.cancel_task("task-cancel"))
            mock_cancel.assert_called_once_with("task-cancel")

        task = self.tasks.get("task-cancel")
        self.assertEqual(task["status"], "cancelled")

    def test_retry_failed_task(self):
        self.tasks.create_task("task-retry", "https://spotify.com", "/d")
        self.tasks.mark_failed("task-retry", "Initial error")

        with patch.object(self.dm, "start_download_async") as mock_async:
            success = self.dm.retry_failed("task-retry")
            self.assertTrue(success)
            mock_async.assert_called_once()

    def test_retry_does_not_double_nest_directory(self):
        self.config.update(client_id="id", client_secret="secret")
        download_dir = str(self.config_dir / "music")
        with patch.object(self.downloader, "get_collection_name", return_value="Great Playlist"):
            with patch.object(self.downloader, "download", return_value={"success": True}):
                self.dm.start_download("task-retry-nest", "https://open.spotify.com/playlist/123", download_dir)
                task = self.tasks.get("task-retry-nest")
                self.assertTrue(task["download_path"].endswith("Great Playlist"))

                task["status"] = "failed"
                self.tasks.save_task(task, force=True)

                self.dm.start_download("task-retry-nest", "https://open.spotify.com/playlist/123", task["download_path"])
                task_after = self.tasks.get("task-retry-nest")
                self.assertFalse(task_after["download_path"].endswith("Great Playlist/Great Playlist"))
                self.assertTrue(task_after["download_path"].endswith("Great Playlist"))


if __name__ == "__main__":
    unittest.main()
