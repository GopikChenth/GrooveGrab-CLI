"""
Configuration management for GroveGrab CLI
"""
from pathlib import Path
import json
import logging
import os
import platformdirs

logger = logging.getLogger(__name__)


class ConfigManager:
    def __init__(self, config_dir: Path = None):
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
        try:
            self.config_dir.mkdir(parents=True, exist_ok=True)
            self.config_file.write_text(json.dumps(self.config, indent=2), encoding="utf-8")
        except OSError as e:
            logger.warning(f"Could not save configuration: {e}")

    def has_credentials(self) -> bool:
        return bool(self.config.get("client_id") and self.config.get("client_secret"))

    def update(self, **kwargs):
        self.config.update(kwargs)
        self.save()

    def reset(self):
        self.config = self._default_config()
        self.save()

    def get(self, key: str, default=None):
        return self.config.get(key, default)
