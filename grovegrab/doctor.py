"""
`grovegrab doctor`: checks everything a download needs, with a fix for each problem.
"""
from dataclasses import asdict, dataclass
from importlib import metadata
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Callable, List, Optional
import urllib.error
import urllib.request

from .config import ENV_OVERRIDES, ConfigManager

OK = "ok"
WARN = "warn"
FAIL = "fail"

MIN_PYTHON = (3, 11)
SPOTDL_MAJOR = 4
REINSTALL_SPOTDL = "Reinstall: pip install -U --force-reinstall spotdl"
NETWORK_HOSTS = (
    ("Spotify", "https://accounts.spotify.com"),
    ("YouTube Music", "https://music.youtube.com"),
)


@dataclass
class Check:
    name: str
    status: str
    detail: str
    fix: Optional[str] = None

    def to_dict(self) -> dict:
        return asdict(self)


def check_python() -> Check:
    version = ".".join(map(str, sys.version_info[:3]))
    if sys.version_info[:2] >= MIN_PYTHON:
        return Check("Python", OK, version)
    return Check("Python", FAIL, version, "Install Python 3.11 or newer.")


def check_spotdl(run: Optional[Callable] = None) -> Check:
    run = run or subprocess.run
    try:
        version = metadata.version("spotdl")
    except metadata.PackageNotFoundError:
        return Check("spotdl", FAIL, "not installed", "Reinstall: pip install -U GroveGrabCLI")

    if not version.startswith(f"{SPOTDL_MAJOR}."):
        return Check("spotdl", FAIL, f"{version} (needs {SPOTDL_MAJOR}.x)", "Reinstall: pip install -U GroveGrabCLI")

    try:
        result = run(
            [sys.executable, "-m", "spotdl", "--version"],
            capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError) as e:
        return Check("spotdl", FAIL, f"{version}, cannot start: {e}", REINSTALL_SPOTDL)
    if result.returncode != 0:
        lines = (result.stderr or result.stdout or "").strip().splitlines()
        reason = lines[-1] if lines else f"exit code {result.returncode}"
        return Check("spotdl", FAIL, f"{version}, cannot start: {reason}", REINSTALL_SPOTDL)
    return Check("spotdl", OK, version)


def _find_ffmpeg() -> Optional[str]:
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:  # spotdl can keep its own copy (`spotdl --download-ffmpeg`).
        from spotdl.utils.ffmpeg import get_local_ffmpeg

        local = get_local_ffmpeg()
        return str(local) if local else None
    except Exception:
        return None


def check_ffmpeg(find: Optional[Callable[[], Optional[str]]] = None) -> Check:
    path = (find or _find_ffmpeg)()
    if path:
        return Check("FFmpeg", OK, path)
    return Check(
        "FFmpeg", FAIL, "not found",
        "Install FFmpeg (see README), or run: python -m spotdl --download-ffmpeg",
    )


def check_credentials(config: ConfigManager) -> Check:
    if not config.has_credentials():
        return Check(
            "Spotify credentials", FAIL, "not configured",
            "Run 'grovegrab auth', or set GROVEGRAB_CLIENT_ID and GROVEGRAB_CLIENT_SECRET.",
        )
    from_env = all(os.environ.get(name) for name in ENV_OVERRIDES.values())
    return Check("Spotify credentials", OK, "from environment" if from_env else "from config file")


def check_config_permissions(config: ConfigManager) -> Check:
    path = config.config_file
    if not path.exists():
        return Check("Config file", OK, "not created yet")
    if os.name != "posix":
        return Check("Config file", OK, str(path))
    mode = path.stat().st_mode & 0o777
    if mode & 0o077:
        detail = f"{path} is readable by other users ({oct(mode)})"
        return Check("Config file", WARN, detail, f"Run: chmod 600 '{path}'")
    return Check("Config file", OK, f"{path} (private)")


def check_download_folder(config: ConfigManager) -> Check:
    folder = Path(config.get("default_download_path") or "")
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=folder, prefix=".grovegrab-check-"):
            pass
    except OSError as e:
        fix = "Run 'grovegrab auth' to choose another folder."
        if config.is_android:
            fix = "Run 'termux-setup-storage', or " + fix[0].lower() + fix[1:]
        return Check("Download folder", FAIL, f"{folder} is not writable: {e}", fix)
    return Check("Download folder", OK, str(folder))


def _reachable(url: str, timeout: float = 8.0) -> Optional[str]:
    """None when the host answers (any HTTP status counts), else the error."""
    request = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "grovegrab-doctor"})
    try:
        urllib.request.urlopen(request, timeout=timeout).close()
    except urllib.error.HTTPError:
        return None
    except Exception as e:
        return str(getattr(e, "reason", e))
    return None


def check_network(probe: Optional[Callable[[str], Optional[str]]] = None) -> List[Check]:
    probe = probe or _reachable
    checks = []
    for name, url in NETWORK_HOSTS:
        error = probe(url)
        if error is None:
            checks.append(Check(f"Network: {name}", OK, url))
        else:
            checks.append(Check(f"Network: {name}", FAIL, f"{url} unreachable: {error}",
                                "Check your internet connection, VPN or proxy."))
    return checks


def check_spotify_login(config: ConfigManager) -> Check:
    """Ask Spotify for a token, which proves the Client ID and Secret are valid."""
    try:
        from spotipy.cache_handler import MemoryCacheHandler
        from spotipy.oauth2 import SpotifyClientCredentials, SpotifyOauthError

        SpotifyClientCredentials(
            client_id=config.get("client_id"),
            client_secret=config.get("client_secret"),
            cache_handler=MemoryCacheHandler(),
            requests_timeout=10,
        ).get_access_token(as_dict=False)
    except SpotifyOauthError as e:
        return Check("Spotify login", FAIL, f"rejected: {e}",
                     "Check the Client ID and Secret at developer.spotify.com, then run 'grovegrab auth'.")
    except Exception as e:
        return Check("Spotify login", WARN, f"could not check: {e}", "Check your internet connection.")
    return Check("Spotify login", OK, "credentials accepted")


def run_checks(config: ConfigManager, network: bool = True) -> List[Check]:
    checks = [
        check_python(),
        check_spotdl(),
        check_ffmpeg(),
        check_credentials(config),
        check_config_permissions(config),
        check_download_folder(config),
    ]
    if network:
        network_checks = check_network()
        checks.extend(network_checks)
        spotify_up = network_checks[0].status == OK
        if config.has_credentials() and spotify_up:
            checks.append(check_spotify_login(config))
    return checks
