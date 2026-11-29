from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch

from grovegrab.states import TaskStatus, can_transition_task, can_transition_track
from grovegrab.tasks import INTERRUPTED_ERROR, MAX_LOG_LINES, TaskManager


class TestTaskManager(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.config_dir = Path(self.temp_dir.name)
        self.tm = TaskManager(self.config_dir)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_create_and_get_task(self):
        task = self.tm.create_task("task-12345", "https://open.spotify.com/track/xyz", "/downloads")
        self.assertEqual(task["id"], "task-12345")
        self.assertEqual(task["status"], "running")
        self.assertEqual(task["progress"], 0)

        retrieved = self.tm.get("task-12345")
        self.assertIsNotNone(retrieved)
        self.assertEqual(retrieved["url"], "https://open.spotify.com/track/xyz")

    def test_find_by_prefix(self):
        self.tm.create_task("abc-1111", "https://spotify.com/1", "/d")
        self.tm.create_task("abc-2222", "https://spotify.com/2", "/d")
        self.tm.create_task("def-3333", "https://spotify.com/3", "/d")

        matches = self.tm.find_by_prefix("abc")
        self.assertEqual(len(matches), 2)

        matches_unique = self.tm.find_by_prefix("def")
        self.assertEqual(len(matches_unique), 1)
        self.assertEqual(matches_unique[0]["id"], "def-3333")

        matches_none = self.tm.find_by_prefix("xyz")
        self.assertEqual(len(matches_none), 0)

    def test_mark_completed(self):
        self.tm.create_task("task-comp", "https://spotify.com", "/d")
        self.tm.update_from_event("task-comp", {
            "track_update": {"title": "Song A", "status": "downloading", "progress": 50}
        })
        self.tm.mark_completed("task-comp")

        task = self.tm.get("task-comp")
        self.assertEqual(task["status"], "completed")
        self.assertEqual(task["progress"], 100)
        self.assertEqual(task["tracks"][0]["status"], "completed")
        self.assertEqual(task["tracks"][0]["progress"], 100)

    def test_mark_failed(self):
        self.tm.create_task("task-fail", "https://spotify.com", "/d")
        self.tm.mark_failed("task-fail", "Process aborted")

        task = self.tm.get("task-fail")
        self.assertEqual(task["status"], "failed")
        self.assertTrue(any("Process aborted" in log for log in task["logs"]))

    def test_mark_cancelled(self):
        self.tm.create_task("task-cancel", "https://spotify.com", "/d")
        self.tm.mark_cancelled("task-cancel")

        task = self.tm.get("task-cancel")
        self.assertEqual(task["status"], "cancelled")
        self.assertTrue(task["cancelled"])

    def test_reset_for_retry(self):
        self.tm.create_task("task-retry", "https://spotify.com", "/d")
        self.tm.mark_failed("task-retry", "Network error")

        reset_task = self.tm.reset_for_retry("task-retry")
        self.assertIsNotNone(reset_task)
        self.assertEqual(reset_task["status"], "running")
        self.assertEqual(reset_task["progress"], 0)
        self.assertEqual(reset_task["failed_tracks"], 0)
        self.assertFalse(reset_task["cancelled"])

        # Retrying a non-failed task returns None
        self.assertIsNone(self.tm.reset_for_retry("task-retry"))

    def test_update_from_event_progress_calculation(self):
        self.tm.create_task("task-progress", "https://spotify.com", "/d")
        self.tm.update_from_event("task-progress", {
            "total_tracks": 2,
            "track_update": {"title": "Song 1", "status": "completed", "progress": 100}
        })
        self.tm.update_from_event("task-progress", {
            "track_update": {"title": "Song 2", "status": "downloading", "progress": 50}
        })

        task = self.tm.get("task-progress")
        self.assertEqual(task["total_tracks"], 2)
        self.assertEqual(task["completed_tracks"], 1)
        self.assertEqual(task["progress"], 75)

    def test_persistence_across_instances(self):
        self.tm.create_task("task-persist", "https://spotify.com", "/d")
        self.tm.add_log("task-persist", "Persisted log message", force_save=True)

        # Reload new TaskManager from the same directory
        tm2 = TaskManager(self.config_dir)
        loaded = tm2.get("task-persist")
        self.assertIsNotNone(loaded)
        self.assertTrue(any("Persisted log message" in log for log in loaded["logs"]))

    def test_delete_task(self):
        self.tm.create_task("task-del", "https://spotify.com", "/d")
        self.assertTrue(self.tm.delete("task-del"))
        self.assertIsNone(self.tm.get("task-del"))
        self.assertFalse((self.config_dir / "tasks" / "task-del.json").exists())

    # --- state machine ----------------------------------------------------

    def test_transition_table(self):
        self.assertTrue(can_transition_task(None, "running"))
        self.assertTrue(can_transition_task("queued", "cancelled"))
        self.assertTrue(can_transition_task("failed", "running"))
        self.assertFalse(can_transition_task("completed", "cancelled"))
        self.assertFalse(can_transition_task("cancelled", "completed"))
        self.assertFalse(can_transition_task("bogus", "running"))

    def test_invalid_transitions_are_ignored(self):
        self.tm.create_task("task-x", "u", "/d")
        self.assertTrue(self.tm.mark_completed("task-x"))
        self.assertFalse(self.tm.mark_cancelled("task-x"))
        self.assertFalse(self.tm.mark_failed("task-x", "late error"))
        task = self.tm.get("task-x")
        self.assertEqual(task["status"], "completed")
        self.assertFalse(task["cancelled"])
        self.assertIsNone(task["error"])

    def test_failed_task_records_error(self):
        self.tm.create_task("task-err", "u", "/d")
        self.tm.mark_failed("task-err", "Network error")
        self.assertEqual(self.tm.get("task-err")["error"], "Network error")
        self.tm.reset_for_retry("task-err")
        self.assertIsNone(self.tm.get("task-err")["error"])

    def test_tracks_only_move_forward(self):
        self.assertFalse(can_transition_track("completed", "searching"))
        self.assertFalse(can_transition_track("failed", "completed"))
        self.assertTrue(can_transition_track("queued", "failed"))

        self.tm.create_task("task-t", "u", "/d")
        self.tm.update_from_event("task-t", {"track_update": {"title": "A", "status": "completed", "progress": 100}})
        self.tm.update_from_event("task-t", {"track_update": {"title": "A", "status": "searching", "progress": 25}})
        track = self.tm.get("task-t")["tracks"][0]
        self.assertEqual(track["status"], "completed")
        self.assertEqual(track["progress"], 100)

    def test_completed_count_excludes_failed_tracks(self):
        self.tm.create_task("task-count", "u", "/d")
        self.tm.update_from_event("task-count", {"total_tracks": 3})
        self.tm.update_from_event("task-count", {"track_update": {"title": "A", "status": "downloading"}})
        failed_b = {"track_update": {"title": "B", "status": "failed"}, "track_error": "x"}
        self.tm.update_from_event("task-count", failed_b)
        self.tm.mark_completed("task-count")
        task = self.tm.get("task-count")
        self.assertEqual(task["completed_tracks"], 1)
        self.assertEqual(task["failed_tracks"], 1)

    def test_retry_requeues_failed_tracks(self):
        self.tm.create_task("task-rq", "u", "/d")
        self.tm.update_from_event("task-rq", {"track_update": {"title": "A", "status": "failed"}, "track_error": "x"})
        self.tm.mark_completed("task-rq")
        self.assertIsNotNone(self.tm.reset_for_retry("task-rq"))
        self.assertEqual(self.tm.get("task-rq")["tracks"][0]["status"], "queued")

    def test_orphaned_running_task_is_recovered_on_load(self):
        self.tm.create_task("task-orphan", "u", "/d")
        self.tm.queue_task("task-orphan-q", "u", "/d")
        with patch("grovegrab.tasks.pid_alive", return_value=False):
            tm2 = TaskManager(self.config_dir)
        for task_id in ("task-orphan", "task-orphan-q"):
            task = tm2.get(task_id)
            self.assertEqual(task["status"], "failed")
            self.assertEqual(task["error"], INTERRUPTED_ERROR)

    def test_task_owned_by_live_process_is_left_alone(self):
        self.tm.create_task("task-live", "u", "/d")
        tm2 = TaskManager(self.config_dir)
        self.assertEqual(tm2.get("task-live")["status"], "running")

    def test_old_task_files_without_owner_are_recovered(self):
        legacy = {"id": "legacy", "url": "u", "status": "running", "logs": [], "tracks": []}
        (self.config_dir / "tasks" / "legacy.json").write_text(json.dumps(legacy))
        tm2 = TaskManager(self.config_dir)
        self.assertEqual(tm2.get("legacy")["status"], "failed")

    def test_logs_are_capped(self):
        self.tm.create_task("task-logs", "u", "/d")
        for i in range(MAX_LOG_LINES + 50):
            self.tm.add_log("task-logs", f"line {i}")
        logs = self.tm.get("task-logs")["logs"]
        self.assertEqual(len(logs), MAX_LOG_LINES)
        self.assertTrue(logs[-1].endswith(f"line {MAX_LOG_LINES + 49}"))

    def test_saves_are_atomic(self):
        self.tm.create_task("task-atomic", "u", "/d")
        files = sorted(p.name for p in (self.config_dir / "tasks").iterdir())
        self.assertEqual(files, ["task-atomic.json"])

    def test_refresh_reads_changes_from_other_process(self):
        self.tm.create_task("task-r", "u", "/d")
        other = TaskManager(self.config_dir)
        other.add_log("task-r", "from elsewhere", force_save=True)
        self.assertTrue(any("from elsewhere" in line for line in self.tm.refresh("task-r")["logs"]))

    def test_status_values_are_plain_json_strings(self):
        self.tm.create_task("task-json", "u", "/d")
        data = json.loads((self.config_dir / "tasks" / "task-json.json").read_text())
        self.assertEqual(data["status"], "running")
        self.assertEqual(data["status"], TaskStatus.RUNNING)

    def test_errors_before_any_song_are_not_failed_tracks(self):
        self.tm.create_task("task-crash", "u", "/d")
        self.tm.update_from_event("task-crash", {"track_error": "ProxyError: unreachable"})
        self.assertEqual(self.tm.get("task-crash")["failed_tracks"], 0)


if __name__ == "__main__":
    unittest.main()
