"""
Core download manager - Orchestration of Config, Tasks, and Downloader
"""
from concurrent.futures import ThreadPoolExecutor
import logging
from pathlib import Path
from threading import Thread
from typing import Callable, List, Optional, Tuple
import uuid

from .config import ConfigManager
from .downloader import SpotDLDownloader, validate_url
from .tasks import TaskManager

logger = logging.getLogger(__name__)


class DownloadManager:
    def __init__(
        self,
        config: Optional[ConfigManager] = None,
        tasks: Optional[TaskManager] = None,
        downloader: Optional[SpotDLDownloader] = None,
    ):
        self.config = config or ConfigManager()
        self.tasks = tasks or TaskManager(self.config.config_dir)
        self.downloader = downloader or SpotDLDownloader(self.config)

    def get_all_tasks(self) -> List[dict]:
        return self.tasks.get_all()

    def get_task(self, task_id: str) -> Optional[dict]:
        return self.tasks.get(task_id)

    def get_task_logs(self, task_id: str) -> List[str]:
        task = self.tasks.get(task_id)
        return task.get("logs", []) if task else []

    def resolve_task_by_prefix(self, prefix: str) -> Tuple[Optional[dict], List[dict]]:
        matches = self.tasks.find_by_prefix(prefix)
        if len(matches) == 1:
            return matches[0], matches
        return None, matches

    def start_download(
        self,
        task_id: str,
        url: str,
        download_path: Optional[str] = None,
        audio_format: Optional[str] = None,
        quality: Optional[str] = None,
    ):
        final_path = download_path or self.config.get("default_download_path")
        self.tasks.create_task(task_id, url, final_path)

        if not self.config.has_credentials():
            self.tasks.mark_failed(task_id, "Spotify credentials not configured.")
            return

        self.tasks.add_log(task_id, f"Initializing download for {url}")

        try:
            name = self.downloader.get_collection_name(url)
            if name:
                if Path(final_path).name != name:
                    final_path = str(Path(final_path) / name)
                self.tasks.add_log(task_id, f"Detected name: {name}")
                self.tasks.set_path(task_id, final_path)
        except Exception as e:
            logger.warning(f"Could not resolve collection name: {e}")

        Path(final_path).mkdir(parents=True, exist_ok=True)
        self.tasks.add_log(task_id, "Starting SpotDL...")

        def on_progress(tid, updates):
            self.tasks.update_from_event(tid, updates)

        def on_log(msg):
            self.tasks.add_log(task_id, msg)

        result = self.downloader.download(
            task_id=task_id,
            url=url,
            download_path=final_path,
            progress_callback=on_progress,
            log_callback=on_log,
            audio_format=audio_format,
            quality=quality,
        )

        task = self.tasks.get(task_id)
        if not task:
            return

        if task.get("cancelled"):
            self.tasks.mark_cancelled(task_id)
        elif result.get("success"):
            self.tasks.mark_completed(task_id)
        else:
            self.tasks.mark_failed(task_id, result.get("error"))

    def start_download_async(
        self,
        task_id: str,
        url: str,
        download_path: Optional[str] = None,
        audio_format: Optional[str] = None,
        quality: Optional[str] = None,
    ) -> Thread:
        thread = Thread(
            target=self.start_download,
            args=(task_id, url, download_path, audio_format, quality),
            daemon=True,
        )
        thread.start()
        return thread

    def batch_download(
        self,
        urls: List[str],
        workers: int,
        on_progress: Optional[Callable[[], None]] = None,
    ):
        def download_one(url: str):
            task_id = str(uuid.uuid4())
            self.start_download(task_id, url)
            if on_progress:
                on_progress()

        with ThreadPoolExecutor(max_workers=workers) as executor:
            list(executor.map(download_one, urls))

    def cancel_task(self, task_id: str) -> bool:
        task = self.tasks.get(task_id)
        if not task or task.get("status") != "running":
            return False

        self.downloader.cancel(task_id)
        self.tasks.mark_cancelled(task_id)
        return True

    def retry_failed(self, task_id: str) -> bool:
        task = self.tasks.reset_for_retry(task_id)
        if not task:
            return False

        self.start_download_async(task_id, task["url"], task.get("download_path"))
        return True
