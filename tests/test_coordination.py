"""Regression tests for multiple CLI sessions sharing the same task directory."""
import json
import subprocess
import sys
from unittest.mock import patch

import pytest

from grovegrab.config import ConfigManager
from grovegrab.core import DownloadManager
from grovegrab.states import InvalidTransition
from grovegrab.tasks import TaskManager

URL = "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT"


def test_cancel_in_separate_process_before_worker_starts(tmp_path):
    owner = DownloadManager(config=ConfigManager(tmp_path))
    owner.tasks.queue_task("queued", URL, str(tmp_path))
    script = """
import sys
from pathlib import Path
from grovegrab.config import ConfigManager
from grovegrab.core import DownloadManager
assert DownloadManager(config=ConfigManager(Path(sys.argv[1]))).cancel_task("queued")
"""
    subprocess.run([sys.executable, "-c", script, str(tmp_path)], check=True, timeout=30)
    with patch.object(owner, "_run_download") as run:
        assert owner.start_download("queued", URL)["status"] == "cancelled"
        run.assert_not_called()
    assert TaskManager(tmp_path).get("queued")["status"] == "cancelled"


def test_late_completion_cannot_clobber_retry(tmp_path):
    old = TaskManager(tmp_path)
    old.create_task("active", URL, str(tmp_path))
    other = TaskManager(tmp_path)
    other.mark_cancelled("active")
    retry = other.reset_for_retry("active")
    old.mark_completed("active")
    old.add_log("active", "late write", force_save=True)
    current = TaskManager(tmp_path).get("active")
    assert current == retry
    with pytest.raises(InvalidTransition):
        old.create_task("active", URL, str(tmp_path))


def test_only_one_retry_can_claim_task(tmp_path):
    first = TaskManager(tmp_path)
    first.create_task("retry", URL, str(tmp_path))
    first.mark_failed("retry")
    second = TaskManager(tmp_path)
    assert first.reset_for_retry("retry")
    assert second.reset_for_retry("retry") is None


def test_retry_keeps_settings_after_restart(tmp_path):
    config = ConfigManager(tmp_path)
    config.update(client_id="test", client_secret="test")
    manager = DownloadManager(config=config)
    with patch.object(manager.downloader, "download", return_value={"success": False}):
        manager.start_download("audio", URL, str(tmp_path), "flac", "192k")
    config.update(audio_format="mp3", audio_quality="320k")
    new = DownloadManager(config=config)
    with patch.object(new.downloader, "download", return_value={"success": True}) as download:
        worker = new.retry_failed("audio")
        worker.join(10)
        assert not worker.is_alive()
    assert download.call_args.kwargs["audio_format"] == "flac"
    assert download.call_args.kwargs["quality"] == "192k"
    assert new.get_task("audio")["status"] == "completed"


def test_structured_lifecycle_events(tmp_path, caplog):
    tasks = TaskManager(tmp_path)
    with caplog.at_level("INFO", logger="grovegrab.lifecycle"):
        tasks.create_task("log", URL, str(tmp_path))
        tasks.mark_completed("log")
    events = [json.loads(r.message) for r in caplog.records if r.name == "grovegrab.lifecycle"]
    assert [e["status"] for e in events] == ["running", "completed"]
    assert URL not in str(events)


def test_spotify_access_error_is_not_success(tmp_path):
    manager = DownloadManager(config=ConfigManager(tmp_path))
    cmd = [sys.executable, "-c", "print('Active premium subscription required for the owner of the app.')"]
    with patch.object(manager.downloader, "_build_command", return_value=cmd):
        result = manager.downloader.download("t", URL, str(tmp_path), lambda *args: None, lambda line: None)
    assert not result["success"]
    assert "Premium" in result["error"]


@pytest.mark.parametrize("line,expected", [
    ("Unexpected spotDL output", False),
    ("Artist - Track: Done", True),
    ("Artist - Track: Skipped", True),
])
def test_exit_zero_requires_confirmation(tmp_path, line, expected):
    manager = DownloadManager(config=ConfigManager(tmp_path))
    cmd = [sys.executable, "-c", "import sys; print(sys.argv[1])", line]
    with patch.object(manager.downloader, "_build_command", return_value=cmd):
        result = manager.downloader.download("t", URL, str(tmp_path), lambda *args: None, lambda line: None)
    assert result["success"] is expected


def test_playlist_access_denied_stops_before_spotdl(tmp_path):
    config = ConfigManager(tmp_path)
    config.update(client_id="test", client_secret="test")
    manager = DownloadManager(config=config)
    playlist = URL.replace("track", "playlist")
    with patch.object(manager.downloader, "_get_spotify_client") as client, \
            patch.object(manager.downloader, "download") as run:
        client.return_value.playlist.side_effect = RuntimeError("Active premium subscription required")
        task = manager.start_download("restricted", playlist, str(tmp_path))
    run.assert_not_called()
    assert task["status"] == "failed"
    assert "Premium" in task["error"]
