"""
Configuration management for GroveGrab CLI
"""
from pathlib import Path
import json
import logging
import os
import platformdirs

from ._fs import replace_file

logger = logging.getLogger(__name__)

# Environment variables take precedence over config.json, so scripts, CI and
# agents can supply credentials without the interactive wizard.
ENV_OVERRIDES = {
    "client_id": "GROVEGRAB_CLIENT_ID",
    "client_secret": "GROVEGRAB_CLIENT_SECRET",
}


def _restrict_permissions(path: Path, mode: int):
    """Best-effort chmod on POSIX; Windows relies on per-user folder ACLs."""
    if os.name != "posix":
        return
    try:
        os.chmod(path, mode)
    except OSError as e:
        logger.debug(f"Could not set permissions on {path}: {e}")


class ConfigManager:
    def __init__(self, config_dir: Path | None = None):
        self.config_dir = Path(config_dir) if config_dir else Path(platformdirs.user_config_dir("grovegrab"))
        self.config_file = self.config_dir / "config.json"
        try:
            self.config_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        self.config = self._load()

    @property
    def is_android(self) -> bool:
        return "com.termux" in os.environ.get("PREFIX", "")

    @property
    def default_download_path(self) -> str:
        if self.is_android:
            return "/storage/emulated/0/Music/GroveGrab"
        return str(Path.home() / "Music" / "GroveGrab")

    def _default_config(self) -> dict:
        return {
            "client_id": "",
            "client_secret": "",
            "default_download_path": self.default_download_path,
            "audio_format": "mp3",
            "audio_quality": "320k",
        }

    def _load(self) -> dict:
        if self.config_file.exists():
            # Tighten files saved by older versions with default permissions.
            _restrict_permissions(self.config_file, 0o600)
            try:
                data = json.loads(self.config_file.read_text(encoding="utf-8"))
                defaults = self._default_config()
                defaults.update(data)
                return defaults
            except Exception as e:
                logger.warning(f"Failed to parse config file: {e}. Using defaults.")
                return self._default_config()
        return self._default_config()

    def save(self):
        """Write the config atomically, readable only by the current user.

        The file holds the Spotify Client Secret. On Windows the per-user
        config folder is already private; on Linux/macOS/Termux the file is
        created with mode 0600 and the folder with 0700.
        """
        tmp_file = self.config_file.with_name(self.config_file.name + ".tmp")
        try:
            self.config_dir.mkdir(parents=True, exist_ok=True)
            _restrict_permissions(self.config_dir, 0o700)
            fd = os.open(tmp_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(self.config, f, indent=2)
            _restrict_permissions(tmp_file, 0o600)
            replace_file(tmp_file, self.config_file)
        except OSError as e:
            logger.warning(f"Could not save configuration: {e}")
            try:
                tmp_file.unlink()
            except OSError:
                pass

    def has_credentials(self) -> bool:
        return bool(self.get("client_id") and self.get("client_secret"))

    def update(self, **kwargs):
        self.config.update(kwargs)
        self.save()

    def reset(self):
        self.config = self._default_config()
        self.save()

    def get(self, key: str, default=None):
        env_name = ENV_OVERRIDES.get(key)
        if env_name and os.environ.get(env_name):
            return os.environ[env_name]
        return self.config.get(key, default)
