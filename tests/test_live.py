"""Opt-in integration test. Only download one authorized track."""
import os
import subprocess

import pytest

from grovegrab.core import DownloadManager
from grovegrab.downloader import validate_url
from grovegrab.tasks import TaskManager


@pytest.mark.live
@pytest.mark.skipif(not os.getenv("GROVEGRAB_TEST_URL"), reason="No live test URL supplied")
def test_live_audio(tmp_path, monkeypatch):
    manager = DownloadManager(tasks=TaskManager(tmp_path))
    monkeypatch.chdir(tmp_path)
    target = validate_url(os.environ["GROVEGRAB_TEST_URL"])
    assert target["valid"] and target["type"] in {"track", "playlist"}
    url = target["url"]
    if target["type"] == "playlist":
        client = manager.downloader._get_spotify_client()
        assert client is not None, "Spotify credentials required"
        page = client.playlist_items(target["id"], limit=10)
        for entry in page["items"]:
            track = entry.get("item") or entry.get("track") or {}
            if track.get("type") == "track" and track.get("id"):
                url = "https://open.spotify.com/track/" + track["id"]
                break
        else:
            pytest.fail("No accessible track in the first ten playlist entries")
    task = manager.start_download("live", url, str(tmp_path), "mp3", "128k")
    assert task["status"] == "completed" and not task["failed_tracks"], task["error"]
    audio, = tmp_path.rglob("*.mp3")
    assert audio.stat().st_size > 0
    subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-i", str(audio), "-f", "null", "-"],
                   check=True, timeout=90)
