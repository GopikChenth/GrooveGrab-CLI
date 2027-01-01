"""
Task persistence and management.

All status changes go through ``_transition`` (tasks) and
``_update_track`` (tracks), which enforce the tables in ``states.py``.
"""
from contextlib import contextmanager
from datetime import datetime
import json
import logging
import os
from pathlib import Path
from threading import RLock
import time
from typing import Dict, List, Optional, TypedDict
from uuid import uuid4

from filelock import FileLock

from ._fs import replace_file
from ._process import pid_alive
from .states import (
    InvalidTransition,
    TaskStatus,
    TrackStatus,
    can_transition_task,
    can_transition_track,
    is_retryable,
    task_status,
    track_status,
)

logger = logging.getLogger(__name__)

MAX_LOG_LINES = 1000
SAVE_INTERVAL_SECONDS = 0.5
INTERRUPTED_ERROR = "Interrupted: GroveGrab stopped before the download finished."


def _now() -> str:
    return datetime.now().isoformat()


class TaskRecord(TypedDict):
    id: str
    attempt: str
    url: str
    status: TaskStatus | None
    progress: int
    total_tracks: int
    completed_tracks: int
    failed_tracks: int
    current_track: str
    tracks: list[dict]
    download_path: str
    audio_format: str | None
    quality: str | None
    logs: list[str]
    failed_track_list: list[str]
    error: str | None
    owner_pid: int
    spotdl_pid: int | None
    created_at: str
    updated_at: str
    cancelled: bool


class TaskManager:
    def __init__(self, config_dir: Path):
        self.tasks_dir = Path(config_dir) / "tasks"
        try:
            self.tasks_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            logger.debug(f"Tasks directory note: {e}")
        self.tasks: Dict[str, dict] = {}
        self.tasks_lock = RLock()
        self._disk_lock = FileLock(str(self.tasks_dir.parent / "tasks.lock"), timeout=10)
        self._last_save: Dict[str, float] = {}
        self._pending_retries: dict[str, str] = {}
        self._load_tasks()

    # ------------------------------------------------------------------ I/O

    def _task_file(self, task_id: str) -> Path:
        return self.tasks_dir / f"{task_id}.json"

    def _cancel_file(self, task_id: str) -> Path:
        return self.tasks_dir / f"{task_id}.cancel"

    def _read_file(self, task_file: Path) -> Optional[dict]:
        try:
            with open(task_file, "r", encoding="utf-8") as f:
                task = json.load(f)
            if isinstance(task, dict) and task.get("id") == task_file.stem:
                return task
        except FileNotFoundError:
            return None
        except Exception as e:
            logger.error(f"Failed to load task file {task_file}: {e}")
        return None

    def _load_tasks(self):
        try:
            task_files = list(self.tasks_dir.glob("*.json"))
        except Exception as e:
            logger.error(f"Failed to load tasks directory: {e}")
            return
        for task_file in task_files:
            task = self._read_file(task_file)
            if task:
                self.tasks[task["id"]] = task
                self._recover_if_orphaned(task)

    def _recover_if_orphaned(self, task: dict):
        """An active task whose owner process is gone can never finish."""
        status = task_status(task.get("status"))
        if not status or not status.is_active:
            return
        if pid_alive(task.get("owner_pid")):
            return
        self._transition(task, TaskStatus.FAILED, error=INTERRUPTED_ERROR)
        self._append_log(task, f"Download failed: {INTERRUPTED_ERROR}")
        self.save_task(task, force=True)

    @contextmanager
    def transaction(self, task_id: str):
        """Serialize lifecycle changes. Keep unsaved progress if disk hasn't changed."""
        with self.tasks_lock, self._disk_lock:
            current = self._read_file(self._task_file(task_id))
            cached = self.tasks.get(task_id)
            if current and (not cached or current.get("revision") != cached.get("revision")):
                self.tasks[task_id] = current
            elif not current and cached and cached.get("revision"):
                self.tasks.pop(task_id)
            yield self.tasks.get(task_id)

    def save_task(self, task: dict, force: bool = False):
        task_id = task.get("id")
        if not task_id:
            return
        with self.tasks_lock:
            self.tasks[task_id] = task
            now = time.monotonic()
            if not force and (now - self._last_save.get(task_id, 0.0) < SAVE_INTERVAL_SECONDS):
                return
            self._last_save[task_id] = now
            task_file = self._task_file(task_id)
            self._persist(task, task_file)

    def _persist(self, task: dict, task_file: Path):
        task_id = task["id"]
        with self._disk_lock:
            current = self._read_file(task_file)
            if (current or {}).get("revision") != task.get("revision"):
                # A different process cancelled or retried this task. An old
                # worker must never adopt a new attempt's write permission.
                if current and current.get("attempt") == task.get("attempt"):
                    self.tasks[task_id] = current
                else:
                    task.update(status=TaskStatus.CANCELLED, cancelled=True, spotdl_pid=None)
                return
            revision = uuid4().hex
            tmp_file = task_file.with_name(task_file.name + ".tmp")
            try:
                self.tasks_dir.mkdir(parents=True, exist_ok=True)
                # Write then rename, so a crash never leaves half a JSON file.
                with open(tmp_file, "w", encoding="utf-8") as f:
                    json.dump({**task, "revision": revision}, f, indent=2)
                replace_file(tmp_file, task_file)
                task["revision"] = revision
                if (current or {}).get("status") != task["status"]:
                    logging.getLogger("grovegrab.lifecycle").info(json.dumps({
                        "time": task["updated_at"], "task_id": task_id, "status": task["status"],
                        "attempt": task.get("attempt"), "failed_tracks": task.get("failed_tracks", 0),
                    }))
            except Exception as e:
                logger.error(f"Failed to save task {task_id}: {e}")
                # Let the next update try again instead of waiting out the throttle.
                self._last_save.pop(task_id, None)

    def refresh(self, task_id: str) -> Optional[dict]:
        """Re-read a task from disk (for tasks run by another process)."""
        with self.tasks_lock:
            task = self._read_file(self._task_file(task_id))
            if task:
                self.tasks[task_id] = task
            return self.tasks.get(task_id)

    # ----------------------------------------------------- state machine core

    def _transition(self, task: dict, new_status: TaskStatus, error: Optional[str] = None) -> bool:
        current = task_status(task.get("status"))
        if not can_transition_task(current, new_status):
            return False
        task["status"] = new_status
        task["cancelled"] = new_status == TaskStatus.CANCELLED
        task["error"] = error if new_status == TaskStatus.FAILED else None
        if new_status.is_terminal:
            task["spotdl_pid"] = None
        task["updated_at"] = _now()
        return True

    def _new_task(self, task_id: str, url: str, download_path: str) -> TaskRecord:
        now = _now()
        return {
            "id": task_id,
            "attempt": uuid4().hex,
            "audio_format": None,
            "quality": None,
            "url": url,
            "status": None,
            "progress": 0,
            "total_tracks": 0,
            "completed_tracks": 0,
            "failed_tracks": 0,
            "current_track": "",
            "tracks": [],
            "download_path": str(download_path),
            "logs": [],
            "failed_track_list": [],
            "error": None,
            "owner_pid": os.getpid(),
            "spotdl_pid": None,
            "created_at": now,
            "updated_at": now,
            "cancelled": False,
        }

    # ------------------------------------------------------------ lifecycle

    def queue_task(self, task_id: str, url: str, download_path: str) -> dict:
        """Create a task that waits for a worker (new → queued)."""
        with self.transaction(task_id):
            if task_id in self.tasks:
                raise InvalidTransition("task", self.tasks[task_id].get("status"), TaskStatus.QUEUED)
            task = dict(self._new_task(task_id, url, download_path))
            self._transition(task, TaskStatus.QUEUED)
            self.save_task(task, force=True)
            return task

    def create_task(self, task_id: str, url: str, download_path: str,
                    audio_format: str | None = None, quality: str | None = None) -> dict:
        """Only the worker that reserved a retry can start an existing running task."""
        with self.transaction(task_id) as current:
            task = current or dict(self._new_task(task_id, url, download_path))
            status = task_status(task.get("status"))
            reserved = self._pending_retries.pop(task_id, None)
            if status in (None, TaskStatus.QUEUED):
                self._transition(task, TaskStatus.RUNNING)
            elif status != TaskStatus.RUNNING or not reserved or reserved != task.get("attempt"):
                raise InvalidTransition("task", status, TaskStatus.RUNNING)
            task.update(audio_format=audio_format, quality=quality, url=url, download_path=str(download_path),
                        owner_pid=os.getpid(), updated_at=_now())
            self.save_task(task, force=True)
            return task

    def mark_completed(self, task_id: str) -> bool:
        with self.tasks_lock:
            task = self.tasks.get(task_id)
            if not task or not self._transition(task, TaskStatus.COMPLETED):
                return False
            task["progress"] = 100
            tracks = task.get("tracks", [])
            for t in tracks:
                if t.get("status") != TrackStatus.FAILED:
                    t["status"] = TrackStatus.COMPLETED
                    t["progress"] = 100
            if tracks:
                task["completed_tracks"] = sum(1 for t in tracks if t.get("status") == TrackStatus.COMPLETED)
                task["failed_tracks"] = max(task.get("failed_tracks", 0), len(tracks) - task["completed_tracks"])
            else:
                # spotdl gave no per-track output; infer from the counts it did give.
                task["completed_tracks"] = max(task.get("total_tracks", 0) - task.get("failed_tracks", 0), 0)
            message = "Download completed successfully."
            if task.get("failed_tracks"):
                message = "Download completed with failures."
            self.add_log(task_id, message, force_save=True)
            return True

    def mark_failed(self, task_id: str, error: Optional[str] = None) -> bool:
        with self.tasks_lock:
            task = self.tasks.get(task_id)
            if not task or not self._transition(task, TaskStatus.FAILED, error=error or "Download failed."):
                return False
            msg = f"Download failed: {error}" if error else "Download failed."
            self.add_log(task_id, msg, force_save=True)
            return True

    def mark_cancelled(self, task_id: str) -> bool:
        with self.tasks_lock:
            task = self.tasks.get(task_id)
            if not task or not self._transition(task, TaskStatus.CANCELLED):
                return False
            self.add_log(task_id, "Download cancelled.", force_save=True)
            return True

    def reset_for_retry(self, task_id: str) -> Optional[dict]:
        """Move a retryable task back to running; failed tracks go back to queued."""
        with self.transaction(task_id) as task:
            if not task or not is_retryable(task):
                return None
            if not self._transition(task, TaskStatus.RUNNING):
                return None
            for t in task.get("tracks", []):
                if t.get("status") == TrackStatus.FAILED:
                    t["status"] = TrackStatus.QUEUED
                    t["progress"] = 0
            task["attempt"] = uuid4().hex
            self._pending_retries[task_id] = task["attempt"]
            task["failed_tracks"] = 0
            task["failed_track_list"] = []
            task["progress"] = 0
            task["owner_pid"] = os.getpid()
            self.clear_cancel_request(task_id)
            self.add_log(task_id, "Retrying task...", force_save=True)
            return task

    def set_process(self, task_id: str, pid: Optional[int]):
        with self.tasks_lock:
            task = self.tasks.get(task_id)
            if task:
                task["spotdl_pid"] = pid
                self.save_task(task, force=True)

    # Cancel requests from another terminal are passed through a marker file,
    # so the process that owns the download records "cancelled", not "failed".

    def request_cancel(self, task_id: str):
        try:
            self._cancel_file(task_id).touch()
        except OSError as e:
            logger.debug(f"Could not write cancel marker: {e}")

    def consume_cancel_request(self, task_id: str) -> bool:
        marker = self._cancel_file(task_id)
        if not marker.exists():
            return False
        self.clear_cancel_request(task_id)
        return True

    def clear_cancel_request(self, task_id: str):
        try:
            self._cancel_file(task_id).unlink()
        except FileNotFoundError:
            pass
        except OSError as e:
            logger.debug(f"Could not remove cancel marker: {e}")

    # -------------------------------------------------------------- queries

    def get_all(self) -> List[dict]:
        with self.tasks_lock:
            return list(self.tasks.values())

    def get(self, task_id: str) -> Optional[dict]:
        with self.tasks_lock:
            return self.tasks.get(task_id)

    def find_by_prefix(self, prefix: str) -> List[dict]:
        if not prefix:
            return []
        with self.tasks_lock:
            return [t for t in self.tasks.values() if t.get("id", "").startswith(prefix)]

    def delete(self, task_id: str) -> bool:
        with self.transaction(task_id):
            if task_id not in self.tasks:
                return False
            self.tasks.pop(task_id)
            self._last_save.pop(task_id, None)
            for path in (self._task_file(task_id), self._cancel_file(task_id)):
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
                except OSError as e:
                    logger.debug(f"File unlink note: {e}")
            return True

    def set_path(self, task_id: str, download_path: str):
        with self.tasks_lock:
            task = self.tasks.get(task_id)
            if not task:
                return
            task["download_path"] = str(download_path)
            task["updated_at"] = _now()
            self.save_task(task, force=True)

    # ------------------------------------------------------- progress events

    def _update_track(self, task: dict, t_update: dict):
        title = t_update.get("title")
        if not title:
            return
        track = next((t for t in task["tracks"] if t.get("title") == title), None)
        if not track:
            track = {"title": title, "status": TrackStatus.QUEUED, "progress": 0}
            task["tracks"].append(track)

        new_status = t_update.get("status")
        if new_status:
            if not can_transition_track(track.get("status"), new_status):
                return
            track["status"] = track_status(new_status)

        if "progress" in t_update:
            # Progress never goes backwards.
            track["progress"] = max(track.get("progress", 0), int(t_update["progress"]))

    def update_from_event(self, task_id: str, updates: dict):
        with self.tasks_lock:
            task = self.tasks.get(task_id)
            if not task:
                return

            if "total_tracks" in updates:
                task["total_tracks"] = updates["total_tracks"]

            if "current_track" in updates:
                task["current_track"] = updates["current_track"]

            if "track_update" in updates:
                self._update_track(task, updates["track_update"])

            # Errors before spotdl has listed any songs are a crash of the whole
            # run (kept in the logs), not failed tracks.
            if "track_error" in updates and (task.get("tracks") or task.get("total_tracks")):
                task["failed_tracks"] = task.get("failed_tracks", 0) + 1
                task.setdefault("failed_track_list", []).append(updates["track_error"])

            tracks = task.get("tracks", [])
            if tracks:
                total_p = sum(t.get("progress", 0) for t in tracks)
                task["progress"] = int(total_p / len(tracks))
                task["total_tracks"] = max(len(tracks), task.get("total_tracks", 0))
                task["completed_tracks"] = sum(1 for t in tracks if t.get("status") == TrackStatus.COMPLETED)

            task["updated_at"] = _now()
            self.save_task(task, force=False)

    def _append_log(self, task: dict, message: str):
        timestamp = datetime.now().strftime("%H:%M:%S")
        logs = task.setdefault("logs", [])
        logs.append(f"[{timestamp}] {message}")
        if len(logs) > MAX_LOG_LINES:
            del logs[: len(logs) - MAX_LOG_LINES]

    def add_log(self, task_id: str, message: str, force_save: bool = False):
        with self.tasks_lock:
            task = self.tasks.get(task_id)
            if task:
                self._append_log(task, message)
                self.save_task(task, force=force_save)
        logger.info(f"Task {task_id}: {message}")
