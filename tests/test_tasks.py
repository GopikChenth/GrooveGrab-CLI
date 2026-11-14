from pathlib import Path
import tempfile
import unittest

from grovegrab.tasks import TaskManager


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


if __name__ == "__main__":
    unittest.main()
