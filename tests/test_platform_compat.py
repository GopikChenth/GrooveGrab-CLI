"""Behaviour that differs between Windows and Linux/macOS."""
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from grovegrab import _fs
from grovegrab.cli import _ensure_utf8_output
from grovegrab.config import ConfigManager
from grovegrab.downloader import SpotDLDownloader, sanitize_folder_name

TRACK_URL = "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC"


class ReplaceFileTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.src = Path(self.temp_dir.name) / "a.tmp"
        self.dst = Path(self.temp_dir.name) / "a.json"
        self.src.write_text("new", encoding="utf-8")
        self.dst.write_text("old", encoding="utf-8")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_replaces(self):
        _fs.replace_file(self.src, self.dst)
        self.assertEqual(self.dst.read_text(encoding="utf-8"), "new")
        self.assertFalse(self.src.exists())

    def test_windows_retries_while_file_is_held_open(self):
        real_replace = _fs.os.replace
        calls = []

        def flaky(src, dst):
            calls.append(1)
            if len(calls) < 3:
                raise PermissionError(13, "file in use")
            real_replace(src, dst)

        with patch.object(_fs.sys, "platform", "win32"), patch.object(_fs.os, "replace", flaky), \
                patch.object(_fs.time, "sleep"):
            _fs.replace_file(self.src, self.dst)
        self.assertEqual(len(calls), 3)
        self.assertEqual(self.dst.read_text(encoding="utf-8"), "new")

    def test_windows_gives_up_eventually(self):
        with patch.object(_fs.sys, "platform", "win32"), \
                patch.object(_fs.os, "replace", side_effect=PermissionError(13, "in use")), \
                patch.object(_fs.time, "sleep"):
            with self.assertRaises(PermissionError):
                _fs.replace_file(self.src, self.dst)

    @unittest.skipUnless(sys.platform == "win32", "Windows file locking")
    def test_windows_replace_while_another_handle_reads(self):
        import threading

        stop = threading.Event()

        def reader():
            # Like `grovegrab logs -f`, but polling every 1 ms instead of 500 ms.
            while not stop.wait(0.001):
                try:
                    with open(self.dst, encoding="utf-8") as f:
                        f.read()
                except OSError:
                    pass

        thread = threading.Thread(target=reader)
        thread.start()
        try:
            for i in range(50):
                self.src.write_text(str(i), encoding="utf-8")
                _fs.replace_file(self.src, self.dst)
        finally:
            stop.set()
            thread.join()
        self.assertEqual(self.dst.read_text(encoding="utf-8"), "49")


class Utf8OutputTests(unittest.TestCase):
    def test_reconfigures_non_utf8_streams(self):
        raw = io.BytesIO()
        stream = io.TextIOWrapper(raw, encoding="cp1252")
        with patch.object(sys, "stdout", stream), patch.object(sys, "stderr", stream):
            _ensure_utf8_output()
            print("✓ Beyoncé – 東京", file=sys.stdout)
            sys.stdout.flush()
        self.assertEqual(raw.getvalue().decode("utf-8").strip(), "✓ Beyoncé – 東京")

    def test_leaves_utf8_and_unusual_streams_alone(self):
        utf8 = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        plain = io.StringIO()  # no reconfigure()
        with patch.object(sys, "stdout", utf8), patch.object(sys, "stderr", plain):
            _ensure_utf8_output()
        self.assertEqual(utf8.encoding, "utf-8")


class ClosedPipeTests(unittest.TestCase):
    """`grovegrab list | head` must exit quietly, not print a traceback."""

    def _main_raising(self, exc):
        from grovegrab import cli

        with patch.object(cli, "app", side_effect=exc), patch.object(cli, "_discard_stdout") as discard, \
                patch.object(cli.console, "print") as printed:
            with self.assertRaises(SystemExit) as ctx:
                cli.main()
        return ctx.exception.code, discard.called, printed.called

    def test_broken_pipe_is_silent(self):
        self.assertEqual(self._main_raising(BrokenPipeError()), (1, True, False))

    def test_windows_einval_on_closed_stdout_is_silent(self):
        import errno

        from grovegrab import cli

        broken = Mock()
        broken.flush.side_effect = OSError(errno.EINVAL, "Invalid argument")
        with patch.object(cli.sys, "platform", "win32"), patch.object(cli.sys, "stdout", broken):
            self.assertTrue(cli._is_closed_pipe(OSError(errno.EINVAL, "Invalid argument")))
        with patch.object(cli.sys, "platform", "linux"), patch.object(cli.sys, "stdout", broken):
            self.assertFalse(cli._is_closed_pipe(OSError(errno.EINVAL, "Invalid argument")))

    def test_other_errors_still_reported(self):
        self.assertEqual(self._main_raising(RuntimeError("boom")), (1, False, True))


class OutputReaderTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.downloader = SpotDLDownloader(ConfigManager(config_dir=Path(self.temp_dir.name)))

    def tearDown(self):
        self.temp_dir.cleanup()

    def _run(self, script, chunk=None):
        lines, events = [], []
        patches = [patch.object(self.downloader, "_build_command", return_value=[sys.executable, "-c", script])]
        if chunk:
            patches.append(patch.object(SpotDLDownloader, "_READ_CHUNK", chunk))
        for p in patches:
            p.start()
        try:
            result = self.downloader.download(
                "t", TRACK_URL, self.temp_dir.name, lambda tid, u: events.append(u), lines.append
            )
        finally:
            for p in patches:
                p.stop()
        return result, [line for line in lines if not line.startswith("Executing:")], events

    def test_splits_all_line_endings_and_unicode(self):
        script = (
            "import sys; w = sys.stdout.buffer.write;"
            "w('Found 2 songs in Mix (Playlist)\\r\\n'.encode());"
            "w('Beyoncé - Halo: Downloading\\rBeyoncé - Halo: Done\\n'.encode());"
            "w('東京 - 夜: Done'.encode())"  # no trailing newline
        )
        for chunk in (None, 1, 3):  # tiny chunks split lines and UTF-8 characters
            with self.subTest(chunk=chunk):
                result, lines, events = self._run(script, chunk)
                self.assertTrue(result["success"])
                self.assertEqual(lines, [
                    "Found 2 songs in Mix (Playlist)",
                    "Beyoncé - Halo: Downloading",
                    "Beyoncé - Halo: Done",
                    "東京 - 夜: Done",
                ])
                self.assertEqual(events[0], {"total_tracks": 2})
                self.assertEqual(events[-1]["track_update"], {"title": "東京 - 夜", "status": "completed",
                                                              "progress": 100})


class WindowsNameTests(unittest.TestCase):
    def test_extra_reserved_device_names(self):
        for name in ("CONIN$", "conout$", "COM¹", "LPT³", "CON .mp3", "nul.txt"):
            with self.subTest(name=name):
                self.assertTrue(sanitize_folder_name(name).endswith("_"), name)

    def test_ordinary_names_untouched(self):
        for name in ("Console", "COM10", "Concord", "LPT"):
            with self.subTest(name=name):
                self.assertEqual(sanitize_folder_name(name), name)


if __name__ == "__main__":
    unittest.main()
