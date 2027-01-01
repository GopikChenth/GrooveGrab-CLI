"""
Core download manager - Orchestration of Config, Tasks, and Downloader
"""
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
import logging
from pathlib import Path
from threading import Thread
from typing import Callable, List, Optional, Tuple
import uuid

from ._process import pid_alive, terminate_pid
from .config import ConfigManager
from .downloader import SpotDLDownloader, SpotifyAccessError, validate_url
from .states import InvalidTransition, TaskStatus, TrackStatus, task_status
from .tasks import TaskManager

logger = logging.getLogger(__name__)


def _is_within(path: Path, base: Path) -> bool:
    """True when `path` resolves to a location inside `base`."""
    try:
        path.resolve().relative_to(base.resolve())
        return True
    except (ValueError, OSError):
        return False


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

    # -------------------------------------------------------------- queries

    def get_all_tasks(self) -> List[dict]:
        return self.tasks.get_all()

    def get_task(self, task_id: str, refresh: bool = False) -> Optional[dict]:
        """Get a task. ``refresh`` re-reads it from disk, for tasks another
        GroveGrab process is running."""
        return self.tasks.refresh(task_id) if refresh else self.tasks.get(task_id)

    def get_task_logs(self, task_id: str, refresh: bool = False) -> List[str]:
        task = self.get_task(task_id, refresh=refresh)
        return task.get("logs", []) if task else []

    def resolve_task_by_prefix(self, prefix: str) -> Tuple[Optional[dict], List[dict]]:
        matches = self.tasks.find_by_prefix(prefix)
        if len(matches) == 1:
            return matches[0], matches
        return None, matches

    def _status(self, task_id: str) -> Optional[TaskStatus]:
        task = self.tasks.get(task_id)
        return task_status(task.get("status")) if task else None

    # ------------------------------------------------------------- download

    def start_download(
        self,
        task_id: str,
        url: str,
        download_path: Optional[str] = None,
        audio_format: Optional[str] = None,
        quality: Optional[str] = None,
    ) -> Optional[dict]:
        """Run one download to the end. Always leaves the task in a final state."""
        if self._status(task_id) == TaskStatus.CANCELLED:
            # Cancelled while it was still queued.
            return self.tasks.get(task_id)

        final_path = download_path or self.config.get("default_download_path")
        try:
            audio_format = audio_format or self.config.get("audio_format")
            quality = quality or self.config.get("audio_quality")
            self.tasks.create_task(task_id, url, final_path, audio_format, quality)
        except InvalidTransition as e:
            logger.warning(f"Not starting task {task_id}: {e}")
            return self.tasks.get(task_id)

        try:
            self._run_download(task_id, url, final_path, audio_format, quality)
        except Exception as e:
            logger.exception(f"Unexpected error in task {task_id}")
            self.tasks.mark_failed(task_id, f"Unexpected error: {e}")
        return self.tasks.get(task_id)

    def _run_download(self, task_id, url, final_path, audio_format, quality):
        if not self.config.has_credentials():
            self.tasks.mark_failed(task_id, "Spotify credentials not configured.")
            return

        # Validate here too, so batch files and retried tasks are checked,
        # and only the canonical URL is used from now on.
        validation = validate_url(url)
        if not validation["valid"]:
            self.tasks.mark_failed(task_id, validation["error"])
            return
        url = validation["url"]

        self.tasks.add_log(task_id, f"Initializing download for {url}")

        try:
            name = self.downloader.get_collection_name(url)
            if name:
                if Path(final_path).name != name:
                    candidate = Path(final_path) / name
                    if _is_within(candidate, Path(final_path)):
                        final_path = str(candidate)
                    else:
                        logger.warning(f"Ignoring unsafe folder name: {name!r}")
                self.tasks.add_log(task_id, f"Detected name: {name}")
                self.tasks.set_path(task_id, final_path)
        except SpotifyAccessError as e:
            self.tasks.mark_failed(task_id, str(e))
            return
        except Exception as e:
            logger.warning(f"Could not resolve collection name: {e}")

        try:
            Path(final_path).mkdir(parents=True, exist_ok=True)
        except OSError as e:
            self.tasks.mark_failed(task_id, f"Cannot create download folder {final_path}: {e}")
            return

        if self._status(task_id) != TaskStatus.RUNNING:
            return  # Cancelled while preparing.

        self.tasks.add_log(task_id, "Starting SpotDL...")

        def on_progress(tid, updates):
            self.tasks.update_from_event(tid, updates)

        def on_log(msg):
            self.tasks.add_log(task_id, msg)

        def on_process(pid):
            self.tasks.set_process(task_id, pid)
            # Cancelled between the status check above and spotdl starting.
            if pid and self._status(task_id) == TaskStatus.CANCELLED:
                self.downloader.cancel(task_id)

        result = self.downloader.download(
            task_id=task_id,
            url=url,
            download_path=final_path,
            progress_callback=on_progress,
            log_callback=on_log,
            audio_format=audio_format,
            quality=quality,
            process_callback=on_process,
        )
        self._finish(task_id, result)

    def _finish(self, task_id: str, result: dict):
        task = self.tasks.get(task_id)
        if not task:
            return

        cancel_requested = self.tasks.consume_cancel_request(task_id)
        if cancel_requested or task_status(task.get("status")) == TaskStatus.CANCELLED:
            self.tasks.mark_cancelled(task_id)
        elif result.get("success"):
            tracks = task.get("tracks", [])
            all_failed = bool(tracks) and all(t.get("status") == TrackStatus.FAILED for t in tracks)
            if all_failed:
                self.tasks.mark_failed(task_id, "No tracks could be downloaded.")
            else:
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
    ) -> List[dict]:
        """Download several URLs. Every URL gets a queued task up front, so
        ``grovegrab list`` shows the whole batch. Returns the final tasks."""
        base_path = self.config.get("default_download_path")
        task_ids = []
        for url in urls:
            task_id = str(uuid.uuid4())
            self.tasks.queue_task(task_id, url, base_path)
            task_ids.append(task_id)

        def download_one(task_id: str, url: str):
            self.start_download(task_id, url)
            if on_progress:
                on_progress()

        executor = ThreadPoolExecutor(max_workers=max(1, workers))
        try:
            futures = [executor.submit(download_one, tid, url) for tid, url in zip(task_ids, urls, strict=True)]
            pending = set(futures)
            while pending:
                # Short timeouts keep Ctrl+C responsive on every platform.
                done, pending = wait(pending, timeout=0.5, return_when=FIRST_EXCEPTION)
                for future in done:
                    future.result()
        except KeyboardInterrupt:
            for task_id in task_ids:
                self.cancel_task(task_id)
            executor.shutdown(wait=True, cancel_futures=True)
            raise
        executor.shutdown(wait=True)
        results = [self.tasks.get(task_id) for task_id in task_ids]
        if any(task is None for task in results):
            raise RuntimeError("A batch task disappeared during download")
        return [task for task in results if task is not None]

    # ------------------------------------------------------ cancel and retry

    def cancel_task(self, task_id: str) -> bool:
        """Cancel a queued or running task, including one running in another
        terminal. Returns False when the task is not active."""
        with self.tasks.transaction(task_id) as task:
            return self._cancel_current(task_id, task)

    def _cancel_current(self, task_id: str, task: Optional[dict]) -> bool:
        if not task:
            return False

        status = task_status(task.get("status"))
        if status == TaskStatus.QUEUED:
            return self.tasks.mark_cancelled(task_id)
        if status != TaskStatus.RUNNING:
            return False

        if not self.downloader.cancel(task_id):
            # Another GroveGrab process owns this download: leave it a note so
            # it records "cancelled", then stop its spotdl process.
            self.tasks.request_cancel(task_id)
            if pid_alive(task.get("owner_pid")):
                terminate_pid(task.get("spotdl_pid"))
        return self.tasks.mark_cancelled(task_id)

    def retry_failed(self, task_id: str) -> Optional[Thread]:
        """Retry a failed or cancelled task, or a completed one with failed
        tracks. Returns the worker thread, or None when it can't be retried."""
        task = self.tasks.reset_for_retry(task_id)
        if not task:
            return None
        return self.start_download_async(
            task_id, task["url"], task.get("download_path"), task.get("audio_format"), task.get("quality")
        )
