"""
SpotDL integration and download handling
"""
import logging
import os
import re
import subprocess
import sys
import unicodedata
from typing import Callable, List, Optional

logger = logging.getLogger(__name__)

CREATE_NO_WINDOW = 0x08000000

# Spotify IDs are 22 base-62 characters.
_SPOTIFY_URL_RE = re.compile(
    r"^(?:https?://)?open\.spotify\.com/"
    r"(?:intl-[a-zA-Z]{2}(?:-[a-zA-Z]{2})?/)?"
    r"(?P<type>track|playlist|album|artist)/"
    r"(?P<id>[A-Za-z0-9]{22})"
    r"(?:[/?#][^\s|]*)?$"
)
_SPOTIFY_URI_RE = re.compile(r"^spotify:(?P<type>track|playlist|album|artist):(?P<id>[A-Za-z0-9]{22})$")

# Values accepted by spotdl 4.x (`spotdl --help`).
SUPPORTED_FORMATS = ("mp3", "flac", "ogg", "opus", "m4a", "wav")
SUPPORTED_BITRATES = (
    "auto", "disable", "8k", "16k", "24k", "32k", "40k", "48k", "64k", "80k", "96k",
    "112k", "128k", "160k", "192k", "224k", "256k", "320k",
    "0", "1", "2", "3", "4", "5", "6", "7", "8", "9",
)

PATH_TEMPLATE = "{artists}/{album}/{title}.{output-ext}"

# Device names Windows reserves in every folder, with or without an extension.
_WINDOWS_RESERVED = (
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {f"{dev}{n}" for dev in ("COM", "LPT") for n in (*"123456789", "¹", "²", "³")}
)


def validate_url(url: str) -> dict:
    """Validate a Spotify URL or URI and return its canonical https URL.

    Only the canonical URL is ever passed to spotdl, so nothing else in the
    user-supplied string (extra options, `YouTubeURL|SpotifyURL` pairs, query
    strings) can reach the spotdl command line.
    """
    candidate = (url or "").strip()
    match = _SPOTIFY_URL_RE.match(candidate) or _SPOTIFY_URI_RE.match(candidate)
    if match:
        url_type = match.group("type")
        spotify_id = match.group("id")
        return {
            "valid": True,
            "type": url_type,
            "id": spotify_id,
            "url": f"https://open.spotify.com/{url_type}/{spotify_id}",
        }
    return {
        "valid": False,
        "error": "Invalid Spotify URL. Please provide a valid track, playlist, album, or artist URL.",
    }


def sanitize_folder_name(name: str, max_length: int = 100) -> str:
    """Turn an untrusted playlist/album/artist name into a safe single folder name.

    Returns an empty string when nothing safe is left, so callers can fall back.
    """
    if not name:
        return ""
    name = unicodedata.normalize("NFC", str(name))
    # Drop control characters, then replace characters that are invalid in
    # file names on Windows/macOS/Linux. Braces are replaced too, because
    # spotdl treats {...} in the output path as template variables.
    name = "".join(ch for ch in name if unicodedata.category(ch)[0] != "C")
    name = re.sub(r'[<>:"/\\|?*{}]', "_", name)
    # Leading/trailing dots and spaces cover ".", ".." and Windows' silent
    # trailing-dot/space stripping.
    name = name.strip(" .")[:max_length].strip(" .")
    # Windows also ignores spaces before the extension ("CON .txt" is CON).
    if name.split(".")[0].rstrip().upper() in _WINDOWS_RESERVED:
        name = f"{name}_"
    return name


class SpotifyAccessError(RuntimeError):
    """A known Spotify account restriction prevents this request."""


PREMIUM_ERROR = "Spotify requires active Premium for the app owner."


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
        # spotdl logs through Rich: a very wide virtual console stops it from
        # wrapping long track names across lines, NO_COLOR keeps output plain,
        # and UTF-8 output avoids crashes on non-ASCII titles on Windows.
        env["COLUMNS"] = "10000"
        env["NO_COLOR"] = "1"
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        return creationflags, env

    def _get_spotify_client(self):
        client_id = self.config_manager.get("client_id")
        client_secret = self.config_manager.get("client_secret")
        if not client_id or not client_secret:
            return None
        try:
            import spotipy
            from spotipy.cache_handler import MemoryCacheHandler
            from spotipy.oauth2 import SpotifyClientCredentials

            return spotipy.Spotify(
                auth_manager=SpotifyClientCredentials(
                    client_id=client_id,
                    client_secret=client_secret,
                    # Keep the access token in memory; spotipy's default
                    # writes it to ".cache" in the current directory.
                    cache_handler=MemoryCacheHandler(),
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

        if url_type == "track" or not spotify_id:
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

                safe_name = sanitize_folder_name(name or "")
                if safe_name:
                    return safe_name
            except Exception as e:
                if "active premium subscription required" in str(e).lower():
                    raise SpotifyAccessError(PREMIUM_ERROR) from e
                logger.warning(f"Failed to fetch metadata for {url}: {e}")

        return f"{url_type}_{spotify_id[:8]}"

    def _build_command(
        self,
        url: str,
        download_path: Optional[str] = None,
        audio_format: Optional[str] = None,
        quality: Optional[str] = None,
    ) -> List[str]:
        validation = validate_url(url)
        if not validation["valid"]:
            raise ValueError(validation["error"])

        fmt = (audio_format or self.config_manager.get("audio_format") or "mp3").lower()
        if fmt not in SUPPORTED_FORMATS:
            raise ValueError(f"Unsupported audio format '{fmt}'. Choose one of: {', '.join(SUPPORTED_FORMATS)}.")

        bitrate = quality or self.config_manager.get("audio_quality")
        if bitrate:
            bitrate = str(bitrate).lower()
            if bitrate not in SUPPORTED_BITRATES:
                raise ValueError(f"Unsupported audio quality '{bitrate}'. Use e.g. 128k, 192k, 256k or 320k.")

        # Run spotdl with the same interpreter as GroveGrab, so the spotdl
        # installed alongside it is used and no other "spotdl" executable on
        # PATH (or in the current folder on Windows) can be picked up.
        cmd = [sys.executable, "-m", "spotdl", "--simple-tui", "--format", fmt]
        if bitrate:
            cmd.extend(["--bitrate", bitrate])

        template = os.path.join(download_path, PATH_TEMPLATE) if download_path else PATH_TEMPLATE
        cmd.extend(["--output", template])

        # "--" ends option parsing: the URL can never be read as an option.
        cmd.extend(["--", "download", validation["url"]])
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
        process_callback: Optional[Callable[[Optional[int]], None]] = None,
    ) -> dict:
        try:
            cmd = self._build_command(url, download_path, audio_format=audio_format, quality=quality)
        except ValueError as e:
            return {"success": False, "error": str(e)}

        flags, env = self._get_start_options()

        try:
            log_callback(f"Executing: spotdl download {cmd[-1]}")
            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                text=False,
                bufsize=0,
                creationflags=flags,
                env=env,
            )
            self.processes[task_id] = process
            if process_callback:
                process_callback(process.pid)

            last_error = None
            access_denied = False
            confirmed = False

            def handle(raw: bytes):
                nonlocal last_error, access_denied, confirmed
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    return
                if "active premium subscription required" in line.lower():
                    access_denied = True
                log_callback(line)
                if self._ERROR_RE.match(line):
                    last_error = line
                updates = self._parse_line(line)
                if updates.get("track_update", {}).get("status") == "completed":
                    confirmed = True
                if updates:
                    progress_callback(task_id, updates)

            # The pipe is unbuffered (bufsize=0), so read() returns whatever is
            # available, up to the chunk size, as soon as spotdl writes it:
            # progress stays live without a system call per byte. Lines end in
            # \n, \r\n or a bare \r (progress redraws).
            buffer = b""
            assert process.stdout is not None
            while True:
                chunk = process.stdout.read(self._READ_CHUNK)
                if not chunk:
                    break
                *lines, buffer = self._LINE_SPLIT_RE.split(buffer + chunk)
                for raw in lines:
                    handle(raw)
            if buffer:
                handle(buffer)

            process.wait()
            self.processes.pop(task_id, None)
            if process_callback:
                process_callback(None)

            if access_denied:
                return {"success": False, "error": PREMIUM_ERROR}
            if process.returncode == 0:
                if not confirmed:
                    return {"success": False, "error": last_error or "spotDL did not confirm any completed tracks."}
                return {"success": True}
            error = f"spotdl exited with code {process.returncode}"
            if last_error:
                error += f": {last_error}"
            return {"success": False, "error": error}

        except Exception as e:
            logger.error(f"SpotDL error: {e}")
            return {"success": False, "error": str(e)}

    def cancel(self, task_id: str) -> bool:
        """Stop a spotdl process started by this GroveGrab process."""
        proc = self.processes.get(task_id)
        if not proc:
            return False
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        return True

    _READ_CHUNK = 64 * 1024
    _LINE_SPLIT_RE = re.compile(rb"\r\n|\r|\n")

    # spotdl 4.x with --simple-tui prints "<Artist - Title>: <status>".
    _STATUS_RE = re.compile(
        r"^(?P<title>.+): (?P<status>Searching for song|Getting audio meta|Downloading|Converting|"
        r"Embedding metadata|Done|Skipped|Error)$"
    )
    _STATUS_MAP = {
        "Searching for song": ("searching", 25),
        "Getting audio meta": ("searching", 40),
        "Downloading": ("downloading", 70),
        "Converting": ("downloading", 85),
        "Embedding metadata": ("downloading", 95),
        "Done": ("completed", 100),
        "Skipped": ("completed", 100),
    }
    _DOWNLOADED_RE = re.compile(r'^Downloaded "(?P<title>.+)": ')
    _SKIPPING_RE = re.compile(r"^Skipping (?P<title>.+?) \((?:file already exists|skip file found)\)")
    _ERROR_RE = re.compile(r"^(?P<kind>[A-Za-z_]*(?:Error|Exception)): (?P<message>.+)$")
    _NO_RESULTS_RE = re.compile(r"No results found for (?:song: )?(?P<title>.+)$")
    _FOUND_RE = re.compile(r"^Found (?P<count>\d+) songs? in ")

    def _parse_line(self, line: str) -> dict:
        updates: dict = {}

        m_found = self._FOUND_RE.match(line)
        if m_found:
            updates["total_tracks"] = int(m_found.group("count"))
            return updates

        title, status, progress = None, None, None
        m_status = self._STATUS_RE.match(line)
        m_error = None if m_status else self._ERROR_RE.match(line)
        if m_error:
            updates["track_error"] = line
            m_title = self._NO_RESULTS_RE.search(m_error.group("message"))
            if m_title:
                title = m_title.group("title").strip()
                updates["current_track"] = title
                updates["track_update"] = {"title": title, "status": "failed"}
            return updates

        if m_status:
            title = m_status.group("title").strip()
            if m_status.group("status") == "Error":
                status = "failed"
            else:
                status, progress = self._STATUS_MAP[m_status.group("status")]
        else:
            m_done = self._DOWNLOADED_RE.match(line) or self._SKIPPING_RE.match(line)
            if m_done:
                title = m_done.group("title").strip()
                status, progress = "completed", 100

        if title:
            updates["current_track"] = title
            updates["track_update"] = {"title": title, "status": status}
            if progress is not None:
                updates["track_update"]["progress"] = progress

        return updates
