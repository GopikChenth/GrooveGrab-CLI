import unittest
import unittest.mock

from rich.console import Console

from grovegrab import ui as ui_module
from grovegrab.ui import UIManager


class FakeDM:
    """Returns a scripted sequence of task snapshots, one per poll."""

    def __init__(self, snapshots):
        self.snapshots = list(snapshots)
        self.last = None

    def get_task(self, task_id, refresh=False):
        if self.snapshots:
            self.last = self.snapshots.pop(0)
        return self.last


def make_task(status, tracks, **extra):
    task = {"id": "abcdef12-0000", "status": status, "tracks": tracks, "progress": 0,
            "total_tracks": len(tracks), "completed_tracks": 0, "failed_tracks": 0, "download_path": "/music"}
    task.update(extra)
    return task


class TestLiveProgress(unittest.TestCase):
    def run_ui(self, snapshots):
        console = Console(record=True, width=120, force_terminal=False)
        UIManager(console, FakeDM(snapshots), config_manager=None).show_live_progress("abcdef12", poll_interval=0)
        return console.export_text()

    def test_finished_tracks_are_listed_once(self):
        running = make_task("running", [
            {"title": "A - One", "status": "completed", "progress": 100},
            {"title": "B - Two", "status": "downloading", "progress": 70},
        ])
        done = make_task("completed", [
            {"title": "A - One", "status": "completed", "progress": 100},
            {"title": "B - Two", "status": "failed", "progress": 70},
        ], completed_tracks=1, failed_tracks=1)
        out = self.run_ui([make_task("running", []), running, running, done])
        self.assertEqual(out.count("✓ A - One"), 1)
        self.assertEqual(out.count("✗ B - Two"), 1)
        self.assertIn("Download finished with some failed tracks", out)
        self.assertIn("grovegrab retry abcdef12", out)

    def test_active_rows_are_capped(self):
        tracks = [{"title": f"Song {i}", "status": "downloading", "progress": 50} for i in range(20)]
        console = Console(record=True, width=120, force_terminal=False)
        manager = UIManager(console, FakeDM([make_task("running", tracks), make_task("cancelled", tracks)]), None)

        added = []
        original = ui_module.Progress.add_task

        def spy(self, *args, **kwargs):
            added.append(args)
            return original(self, *args, **kwargs)

        with unittest.mock.patch.object(ui_module.Progress, "add_task", spy):
            manager.show_live_progress("abcdef12", poll_interval=0)
        # One overall row plus at most MAX_ACTIVE_ROWS track rows.
        self.assertEqual(len(added), 1 + ui_module.MAX_ACTIVE_ROWS)

    def test_retry_does_not_reannounce_old_tracks(self):
        old = {"title": "Old Song", "status": "completed", "progress": 100}
        out = self.run_ui([make_task("running", [old]), make_task("completed", [old], completed_tracks=1)])
        self.assertNotIn("✓ Old Song", out)

    def test_markup_in_titles_and_errors_is_shown_literally(self):
        tricky = [
            {"title": "Weird [/] Title", "status": "completed", "progress": 100},
            {"title": "Track [bold]X", "status": "completed", "progress": 100},
        ]
        out = self.run_ui([make_task("running", []), make_task("failed", tricky, error="bad [/red] thing")])
        self.assertIn("Weird [/] Title", out)
        self.assertIn("Track [bold]X", out)
        self.assertIn("bad [/red] thing", out)

    def test_tasks_table_escapes_titles(self):
        console = Console(record=True, width=120)
        UIManager(console, None, None).show_tasks_table([
            {"id": "x", "status": "running", "current_track": "A [/] B", "progress": 5}
        ])
        self.assertIn("A [/] B", console.export_text())


class FakeConfig:
    is_android = True
    default_download_path = "/storage/emulated/0/Music/GroveGrab"
    config_file = "/cfg/config.json"

    def __init__(self):
        self.values = {"client_id": "abcdefghijkl", "client_secret": "s", "default_download_path": "/m [x]",
                       "audio_format": "mp3", "audio_quality": "320k"}
        self.updated = None

    def get(self, key, default=None):
        return self.values.get(key, default)

    def update(self, **kwargs):
        self.updated = kwargs


class FakeLogsDM:
    def __init__(self, snapshots):
        self.snapshots = list(snapshots)

    def get_task(self, task_id, refresh=False):
        assert refresh, "follow_logs must re-read the task from disk"
        return self.snapshots.pop(0) if len(self.snapshots) > 1 else self.snapshots[0]

    def get_task_logs(self, task_id, refresh=False):
        return ["[10:00:00] line [/] one"]


class TestOtherScreens(unittest.TestCase):
    def setUp(self):
        self.console = Console(record=True, width=120)

    def test_setup_wizard_saves_answers(self):
        config = FakeConfig()
        answers = iter(["my-id", "my-secret", "/music", "flac", "256k"])
        with unittest.mock.patch("grovegrab.ui.Prompt.ask", side_effect=lambda *a, **k: next(answers)):
            UIManager(self.console, None, config).run_setup_wizard()
        self.assertEqual(config.updated, {"client_id": "my-id", "client_secret": "my-secret",
                                          "default_download_path": "/music", "audio_format": "flac",
                                          "audio_quality": "256k"})
        self.assertIn("termux-setup-storage", self.console.export_text())

    def test_show_config_masks_secret_and_escapes_paths(self):
        UIManager(self.console, None, FakeConfig()).show_config()
        out = self.console.export_text()
        self.assertIn("abcdefgh...", out)
        self.assertNotIn("abcdefghijkl", out)
        self.assertIn("/m [x]", out)

    def test_show_logs(self):
        UIManager(self.console, FakeLogsDM([{}]), None).show_logs("abcdef12")
        self.assertIn("line [/] one", self.console.export_text())

    def test_follow_logs_until_finished(self):
        snapshots = [
            {"status": "running", "logs": ["a"]},
            {"status": "running", "logs": ["a", "b"]},
            {"status": "completed", "logs": ["a", "b", "c [/] d"]},
        ]
        with unittest.mock.patch("grovegrab.ui.time.sleep"):
            UIManager(self.console, FakeLogsDM(snapshots), None).follow_logs("abcdef12")
        out = self.console.export_text()
        for line in ("a", "b", "c [/] d", "Task completed"):
            self.assertIn(line, out)
        self.assertEqual(out.count("\nb\n"), 1)

    def test_task_result_variants(self):
        manager = UIManager(self.console, None, None)
        manager.show_task_result({"id": "abcdef12", "status": "cancelled"})
        manager.show_task_result({"id": "abcdef12", "status": "running"})
        manager.show_task_result({"id": "abcdef12", "status": "completed", "total_tracks": 2, "completed_tracks": 2})
        out = self.console.export_text()
        self.assertIn("Download cancelled", out)
        self.assertIn("still running", out)
        self.assertIn("Download complete", out)

    def test_batch_summary_lists_problem_tasks(self):
        class BatchDM:
            def batch_download(self, urls, workers, on_progress=None):
                on_progress()
                return [{"id": "good", "status": "completed", "failed_tracks": 0},
                        {"id": "bad-task", "status": "failed", "error": "boom"}]

        results = UIManager(self.console, BatchDM(), None).batch_download(["u1", "u2"], 2)
        out = self.console.export_text()
        self.assertEqual(len(results), 2)
        self.assertIn("1/2 downloads fully succeeded", out)
        self.assertIn("bad-task", out)

    def test_doctor_screen(self):
        from grovegrab.doctor import Check

        UIManager(self.console, None, None).show_doctor([Check("FFmpeg", "fail", "not [found]", "install it")])
        out = self.console.export_text()
        self.assertIn("not [found]", out)
        self.assertIn("install it", out)
        self.assertIn("1 problem(s) found", out)


if __name__ == "__main__":
    unittest.main()
