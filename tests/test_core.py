from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from grovegrab.config import ConfigManager
from grovegrab.core import DownloadManager
from grovegrab.downloader import SpotDLDownloader
from grovegrab.tasks import TaskManager

TRACK_URL = "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT"
PLAYLIST_URL = "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M"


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
        self.dm.start_download("task-no-cred", TRACK_URL, "/downloads")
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
                    PLAYLIST_URL,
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
                self.dm.start_download("task-fail", TRACK_URL, download_dir)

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
                self.dm.start_download("task-retry-nest", PLAYLIST_URL, download_dir)
                task = self.tasks.get("task-retry-nest")
                self.assertTrue(task["download_path"].endswith("Great Playlist"))

                task["status"] = "failed"
                self.tasks.save_task(task, force=True)

                self.dm.start_download("task-retry-nest", PLAYLIST_URL, task["download_path"])
                task_after = self.tasks.get("task-retry-nest")
                self.assertFalse(task_after["download_path"].endswith("Great Playlist/Great Playlist"))
                self.assertTrue(task_after["download_path"].endswith("Great Playlist"))

    # --- security ---------------------------------------------------------

    def test_invalid_url_fails_before_spotdl(self):
        self.config.update(client_id="id", client_secret="secret")
        with patch.object(self.downloader, "download") as mock_dl:
            self.dm.start_download("task-bad", f"--ffmpeg=x#{TRACK_URL}", str(self.config_dir))
        mock_dl.assert_not_called()
        task = self.tasks.get("task-bad")
        self.assertEqual(task["status"], "failed")
        self.assertIn("Invalid Spotify URL", task["error"])

    def test_download_uses_canonical_url(self):
        self.config.update(client_id="id", client_secret="secret")
        with patch.object(self.downloader, "get_collection_name", return_value=None):
            with patch.object(self.downloader, "download", return_value={"success": True}) as mock_dl:
                self.dm.start_download("task-canon", f"{TRACK_URL}?si=abc", str(self.config_dir / "m"))
        self.assertEqual(mock_dl.call_args.kwargs["url"], TRACK_URL)

    def test_folder_name_cannot_escape_download_dir(self):
        self.config.update(client_id="id", client_secret="secret")
        download_dir = str(self.config_dir / "music")
        with patch.object(self.downloader, "get_collection_name", return_value="../outside"):
            with patch.object(self.downloader, "download", return_value={"success": True}):
                self.dm.start_download("task-escape", PLAYLIST_URL, download_dir)
        self.assertEqual(self.tasks.get("task-escape")["download_path"], download_dir)

    # --- state machine ----------------------------------------------------

    def test_unwritable_download_folder_fails_cleanly(self):
        self.config.update(client_id="id", client_secret="secret")
        blocker = self.config_dir / "file"
        blocker.write_text("x")
        with patch.object(self.downloader, "get_collection_name", return_value=None):
            with patch.object(self.downloader, "download") as mock_dl:
                self.dm.start_download("task-mkdir", TRACK_URL, str(blocker / "sub"))
        mock_dl.assert_not_called()
        task = self.tasks.get("task-mkdir")
        self.assertEqual(task["status"], "failed")
        self.assertIn("Cannot create download folder", task["error"])

    def test_unexpected_exception_never_leaves_task_running(self):
        self.config.update(client_id="id", client_secret="secret")
        with patch.object(self.downloader, "get_collection_name", return_value=None):
            with patch.object(self.downloader, "download", side_effect=RuntimeError("boom")):
                self.dm.start_download("task-boom", TRACK_URL, str(self.config_dir / "m"))
        task = self.tasks.get("task-boom")
        self.assertEqual(task["status"], "failed")
        self.assertIn("boom", task["error"])

    def test_all_tracks_failed_marks_task_failed(self):
        self.config.update(client_id="id", client_secret="secret")

        def fake_download(**kwargs):
            event = {"track_update": {"title": "A", "status": "failed"}, "track_error": "LookupError: A"}
            kwargs["progress_callback"]("task-allfail", event)
            return {"success": True}

        with patch.object(self.downloader, "get_collection_name", return_value=None):
            with patch.object(self.downloader, "download", side_effect=fake_download):
                self.dm.start_download("task-allfail", TRACK_URL, str(self.config_dir / "m"))
        task = self.tasks.get("task-allfail")
        self.assertEqual(task["status"], "failed")
        self.assertEqual(task["error"], "No tracks could be downloaded.")

    def test_cancel_requested_by_another_terminal_is_recorded_as_cancelled(self):
        self.config.update(client_id="id", client_secret="secret")

        def fake_download(**kwargs):
            # Another GroveGrab process cancels while spotdl is running.
            other = DownloadManager(
                config=self.config, tasks=TaskManager(self.config_dir), downloader=SpotDLDownloader(self.config)
            )
            other.tasks.get("task-remote")["spotdl_pid"] = None
            self.assertTrue(other.cancel_task("task-remote"))
            return {"success": False, "error": "Exit code -15"}

        with patch.object(self.downloader, "get_collection_name", return_value=None):
            with patch.object(self.downloader, "download", side_effect=fake_download):
                self.dm.start_download("task-remote", TRACK_URL, str(self.config_dir / "m"))
        self.assertEqual(self.tasks.get("task-remote")["status"], "cancelled")
        self.assertFalse((self.config_dir / "tasks" / "task-remote.cancel").exists())

    def test_cancel_finished_task_is_refused(self):
        self.tasks.create_task("task-done", TRACK_URL, "/d")
        self.tasks.mark_completed("task-done")
        self.assertFalse(self.dm.cancel_task("task-done"))
        self.assertEqual(self.tasks.get("task-done")["status"], "completed")

    def test_retry_refused_for_clean_completed_task(self):
        self.tasks.create_task("task-ok", TRACK_URL, "/d")
        self.tasks.mark_completed("task-ok")
        self.assertIsNone(self.dm.retry_failed("task-ok"))

    def test_retry_allowed_for_cancelled_and_partial_tasks(self):
        self.tasks.create_task("task-c", TRACK_URL, "/d")
        self.tasks.mark_cancelled("task-c")
        self.tasks.create_task("task-p", TRACK_URL, "/d")
        self.tasks.update_from_event("task-p", {"total_tracks": 2})
        self.tasks.update_from_event("task-p", {"track_error": "LookupError: x"})
        self.tasks.mark_completed("task-p")
        with patch.object(self.dm, "start_download_async") as mock_async:
            self.assertTrue(self.dm.retry_failed("task-c"))
            self.assertTrue(self.dm.retry_failed("task-p"))
        self.assertEqual(mock_async.call_count, 2)

    def test_batch_queues_every_url_and_returns_results(self):
        self.config.update(client_id="id", client_secret="secret", default_download_path=str(self.config_dir / "m"))
        seen_statuses = []

        def fake_download(**kwargs):
            seen_statuses.append(sorted(t["status"] for t in self.tasks.get_all()))
            return {"success": True}

        with patch.object(self.downloader, "get_collection_name", return_value=None):
            with patch.object(self.downloader, "download", side_effect=fake_download):
                results = self.dm.batch_download([TRACK_URL, "not-a-url"], workers=1)

        self.assertEqual([t["status"] for t in results], ["completed", "failed"])
        # While the first URL downloaded, the second was visible as queued.
        self.assertEqual(seen_statuses[0], ["queued", "running"])

    def test_cancelled_queued_task_is_not_started(self):
        self.tasks.queue_task("task-q", TRACK_URL, "/d")
        self.assertTrue(self.dm.cancel_task("task-q"))
        with patch.object(self.downloader, "download") as mock_dl:
            self.dm.start_download("task-q", TRACK_URL)
        mock_dl.assert_not_called()
        self.assertEqual(self.tasks.get("task-q")["status"], "cancelled")

    # --- races between cancel and the download thread ----------------------

    def test_cancel_while_preparing_never_starts_spotdl(self):
        self.config.update(client_id="id", client_secret="secret")

        def cancel_during_lookup(url):
            self.assertTrue(self.dm.cancel_task("task-prep"))
            return None

        with patch.object(self.downloader, "get_collection_name", side_effect=cancel_during_lookup):
            with patch.object(self.downloader, "download") as mock_dl:
                self.dm.start_download("task-prep", TRACK_URL, str(self.config_dir / "m"))
        mock_dl.assert_not_called()
        self.assertEqual(self.tasks.get("task-prep")["status"], "cancelled")

    def test_cancel_just_before_spotdl_starts_stops_it(self):
        self.config.update(client_id="id", client_secret="secret")

        def fake_download(**kwargs):
            self.tasks.mark_cancelled("task-race")  # cancel lands after the status check
            with patch.object(self.downloader, "cancel") as stop:
                kwargs["process_callback"](4242)
            stop.assert_called_once_with("task-race")
            kwargs["process_callback"](None)
            return {"success": False, "error": "terminated"}

        with patch.object(self.downloader, "get_collection_name", return_value=None):
            with patch.object(self.downloader, "download", side_effect=fake_download):
                self.dm.start_download("task-race", TRACK_URL, str(self.config_dir / "m"))
        task = self.tasks.get("task-race")
        self.assertEqual(task["status"], "cancelled")
        self.assertIsNone(task["spotdl_pid"])

    def test_batch_ctrl_c_cancels_everything(self):
        self.config.update(client_id="id", client_secret="secret", default_download_path=str(self.config_dir / "m"))
        with patch("grovegrab.core.wait", side_effect=KeyboardInterrupt), \
                patch.object(self.downloader, "get_collection_name", return_value=None), \
                patch.object(self.downloader, "download", return_value={"success": True}):
            with self.assertRaises(KeyboardInterrupt):
                self.dm.batch_download([TRACK_URL, TRACK_URL, TRACK_URL], workers=1)
        statuses = {t["status"] for t in self.tasks.get_all()}
        self.assertNotIn("queued", statuses)
        self.assertNotIn("running", statuses)

    def test_collection_lookup_error_is_not_fatal(self):
        self.config.update(client_id="id", client_secret="secret")
        with patch.object(self.downloader, "get_collection_name", side_effect=RuntimeError("api down")):
            with patch.object(self.downloader, "download", return_value={"success": True}):
                self.dm.start_download("task-lookup", PLAYLIST_URL, str(self.config_dir / "m"))
        self.assertEqual(self.tasks.get("task-lookup")["status"], "completed")

    def test_get_task_refresh_and_logs(self):
        self.tasks.create_task("task-fresh", TRACK_URL, "/d")
        TaskManager(self.config_dir).add_log("task-fresh", "written elsewhere", force_save=True)
        self.assertFalse(any("written elsewhere" in line for line in self.dm.get_task_logs("task-fresh")))
        self.assertTrue(any("written elsewhere" in line for line in self.dm.get_task_logs("task-fresh", refresh=True)))
        self.assertEqual(self.dm.get_task_logs("missing"), [])


if __name__ == "__main__":
    unittest.main()
