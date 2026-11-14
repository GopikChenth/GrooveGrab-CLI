"""
SpotDL integration and download handling
"""
import logging
import os
import re
import subprocess
import sys
from typing import Callable, List, Optional

logger = logging.getLogger(__name__)

CREATE_NO_WINDOW = 0x08000000


def validate_url(url: str) -> dict:
    patterns = {
        "track": r"spotify\.com/track/([a-zA-Z0-9]+)",
        "playlist": r"spotify\.com/playlist/([a-zA-Z0-9]+)",
        "album": r"spotify\.com/album/([a-zA-Z0-9]+)",
        "artist": r"spotify\.com/artist/([a-zA-Z0-9]+)",
    }
    for url_type, pattern in patterns.items():
        m = re.search(pattern, url)
        if m:
            return {"valid": True, "type": url_type, "id": m.group(1), "url": url}
    return {
        "valid": False,
        "error": "Invalid Spotify URL. Please provide a valid track, playlist, album, or artist URL.",
    }


class SpotDLDownloader:
    def __init__(self, config_manager):
        self.config_manager = config_manager
        self.processes = {}

    def _get_start_options(self):
        creationflags = 0
        if sys.platform == "win32":
            creationflags = CREATE_NO_WINDOW

        env = os.environ.copy()
        env["PYTHONWARNINGS"] = "ignore"
        return creationflags, env

    def _get_spotify_client(self):
        client_id = self.config_manager.get("client_id")
        client_secret = self.config_manager.get("client_secret")
        if not client_id or not client_secret:
            return None
        try:
            import spotipy
            from spotipy.oauth2 import SpotifyClientCredentials

            return spotipy.Spotify(
                auth_manager=SpotifyClientCredentials(
                    client_id=client_id,
                    client_secret=client_secret,
                )
            )
        except Exception as e:
            logger.warning(f"Could not initialize Spotify client: {e}")
            return None

    def get_collection_name(self, url: str) -> Optional[str]:
        validation = validate_url(url)
        if not validation.get("valid"):
            return None

        url_type = validation.get("type")
        spotify_id = validation.get("id")

        if url_type == "track":
            return None

        sp = self._get_spotify_client()
        if sp:
            try:
                name = None
                if url_type == "album":
                    name = sp.album(spotify_id).get("name")
                elif url_type == "playlist":
                    name = sp.playlist(spotify_id).get("name")
                elif url_type == "artist":
                    name = sp.artist(spotify_id).get("name")

                if name:
                    name = name.strip('"\'')
                    name = re.sub(r'[<>:"/\\|?*]', "_", name)
                    return name[:100]
            except Exception as e:
                logger.warning(f"Failed to fetch metadata for {url}: {e}")

        return f"{url_type}_{spotify_id[:8]}"

    def _build_command(
        self,
        url: str,
        download_path: Optional[str] = None,
        audio_format: Optional[str] = None,
        quality: Optional[str] = None,
    ) -> List[str]:
        cmd = ["spotdl", url]
        if download_path:
            cmd.extend(["--output", download_path])

        fmt = audio_format or self.config_manager.get("audio_format", "mp3")
        cmd.extend(["--output-format", fmt])

        bitrate = quality or self.config_manager.get("audio_quality")
        if bitrate:
            cmd.extend(["--bitrate", bitrate])

        cmd.extend(["--path-template", "{artists}/{album}/{title}.{ext}"])
        return cmd

    def download(
        self,
        task_id: str,
        url: str,
        download_path: str,
        progress_callback: Callable[[str, dict], None],
        log_callback: Callable[[str], None],
        audio_format: Optional[str] = None,
        quality: Optional[str] = None,
    ) -> dict:
        cmd = self._build_command(url, download_path, audio_format=audio_format, quality=quality)
        flags, env = self._get_start_options()

        try:
            log_callback(f"Executing: {' '.join(cmd[:2])}...")
            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=False,
                bufsize=0,
                creationflags=flags,
                env=env,
            )
            self.processes[task_id] = process

            buffer = bytearray()
            while True:
                char = process.stdout.read(1)
                if not char:
                    break
                if char in (b"\n", b"\r"):
                    if buffer:
                        line = buffer.decode("utf-8", errors="replace").strip()
                        buffer.clear()
                        if line:
                            if any(noise in line for noise in ("pkg_resources", "UserWarning", "search-query")):
                                continue
                            log_callback(line)
                            updates = self._parse_line(line)
                            if updates:
                                progress_callback(task_id, updates)
                else:
                    buffer.extend(char)

            process.wait()
            self.processes.pop(task_id, None)

            if process.returncode == 0:
                return {"success": True}
            return {"success": False, "error": f"Exit code {process.returncode}"}

        except Exception as e:
            logger.error(f"SpotDL error: {e}")
            return {"success": False, "error": str(e)}

    def cancel(self, task_id: str):
        proc = self.processes.get(task_id)
        if proc:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                proc.kill()

    def _parse_line(self, line: str) -> dict:
        updates = {}

        m_total = re.search(r"Found\s+(\d+)\s+(songs?|tracks?)", line, re.IGNORECASE)
        if m_total:
            updates["total_tracks"] = int(m_total.group(1))

        title = None
        m_title = re.search(r'"([^"\n]+)"', line)
        if m_title:
            title = m_title.group(1)

        if not title:
            m_searching = re.search(r'Searching YouTube Music for "([^"]+)"', line)
            if m_searching:
                title = m_searching.group(1)

        if not title:
            m_processing = re.search(r"(?:Downloading|Processing)[:\s]+(.+)$", line, re.IGNORECASE)
            if m_processing:
                title = m_processing.group(1).strip()

        if title:
            updates["current_track"] = title
            updates["track_update"] = {"title": title}

            lowered = line.lower()
            if "searching" in lowered:
                updates["track_update"]["status"] = "searching"
            elif "downloading" in lowered or "processing" in lowered:
                updates["track_update"]["status"] = "downloading"
                m_pct = re.search(r"(\d{1,3})%", line)
                if m_pct:
                    updates["track_update"]["progress"] = int(m_pct.group(1))
            elif "downloaded" in lowered or "completed" in lowered:
                updates["track_update"]["status"] = "completed"
                updates["track_update"]["progress"] = 100
            elif "failed" in lowered or "error" in lowered:
                updates["track_update"]["status"] = "failed"
                updates["track_error"] = line

        return updates
