"""
Task persistence and management
"""
from datetime import datetime
import json
import logging
from pathlib import Path
from threading import RLock
import time
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

STATUS_RUNNING = "running"
STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"


class TaskManager:
    def __init__(self, config_dir: Path):
        self.tasks_dir = config_dir / "tasks"
        try:
            self.tasks_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            logger.debug(f"Tasks directory note: {e}")
        self.tasks: Dict[str, dict] = {}
        self.tasks_lock = RLock()
        self._last_save: Dict[str, float] = {}
        self._load_tasks()

    def _load_tasks(self):
        try:
            for task_file in self.tasks_dir.glob("*.json"):
                try:
                    with open(task_file, "r", encoding="utf-8") as f:
                        task = json.load(f)
                        self.tasks[task["id"]] = task
                except Exception as e:
                    logger.error(f"Failed to load task file {task_file}: {e}")
        except Exception as e:
            logger.error(f"Failed to load tasks directory: {e}")

    def save_task(self, task: dict, force: bool = False):
        task_id = task.get("id")
        if not task_id:
            return
        with self.tasks_lock:
            self.tasks[task_id] = task
            now = time.monotonic()
            if not force and (now - self._last_save.get(task_id, 0.0) < 0.25):
                return
            self._last_save[task_id] = now
            task_file = self.tasks_dir / f"{task_id}.json"
            try:
                self.tasks_dir.mkdir(parents=True, exist_ok=True)
                with open(task_file, "w", encoding="utf-8") as f:
                    json.dump(task, f, indent=2)
            except Exception as e:
                logger.error(f"Failed to save task {task_id}: {e}")

    def create_task(self, task_id: str, url: str, download_path: str) -> dict:
        with self.tasks_lock:
            existing = self.tasks.get(task_id)
            if existing:
                existing["url"] = url
                existing["download_path"] = str(download_path)
                existing["status"] = STATUS_RUNNING
                existing["progress"] = 0
                existing["cancelled"] = False
                existing["updated_at"] = datetime.now().isoformat()
                self.save_task(existing, force=True)
                return existing

            task = {
                "id": task_id,
                "url": url,
                "type": "download",
                "status": STATUS_RUNNING,
                "progress": 0,
                "total_tracks": 0,
                "completed_tracks": 0,
                "failed_tracks": 0,
                "current_track": "",
                "tracks": [],
                "download_path": str(download_path),
                "logs": [],
                "failed_track_list": [],
                "created_at": datetime.now().isoformat(),
                "updated_at": datetime.now().isoformat(),
                "cancelled": False,
            }
            self.save_task(task, force=True)
            return task

    def get_all(self) -> List[dict]:
        with self.tasks_lock:
            return list(self.tasks.values())

    def get(self, task_id: str) -> Optional[dict]:
        with self.tasks_lock:
            return self.tasks.get(task_id)

    def find_by_prefix(self, prefix: str) -> List[dict]:
        with self.tasks_lock:
            return [t for t in self.tasks.values() if t.get("id", "").startswith(prefix)]

    def delete(self, task_id: str) -> bool:
        with self.tasks_lock:
            if task_id in self.tasks:
                self.tasks.pop(task_id)
                self._last_save.pop(task_id, None)
                task_file = self.tasks_dir / f"{task_id}.json"
                if task_file.exists():
                    try:
                        task_file.unlink()
                    except OSError as e:
                        logger.debug(f"File unlink note: {e}")
                return True
            return False

    def set_path(self, task_id: str, download_path: str):
        with self.tasks_lock:
            task = self.tasks.get(task_id)
            if not task:
                return
            task["download_path"] = str(download_path)
            task["updated_at"] = datetime.now().isoformat()
            self.save_task(task, force=True)

    def mark_completed(self, task_id: str):
        with self.tasks_lock:
            task = self.tasks.get(task_id)
            if not task:
                return
            task["status"] = STATUS_COMPLETED
            task["progress"] = 100
            for t in task.get("tracks", []):
                if t.get("status") != "failed":
                    t["status"] = "completed"
                    t["progress"] = 100
            completed_count = len([t for t in task.get("tracks", []) if t.get("status") == "completed"])
            task["completed_tracks"] = max(completed_count, task.get("total_tracks", 0))
            task["updated_at"] = datetime.now().isoformat()
            self.add_log(task_id, "Download completed successfully.", force_save=True)

    def mark_failed(self, task_id: str, error: str = None):
        with self.tasks_lock:
            task = self.tasks.get(task_id)
            if not task:
                return
            task["status"] = STATUS_FAILED
            task["updated_at"] = datetime.now().isoformat()
            msg = f"Download failed: {error}" if error else "Download failed."
            self.add_log(task_id, msg, force_save=True)

    def mark_cancelled(self, task_id: str):
        with self.tasks_lock:
            task = self.tasks.get(task_id)
            if not task:
                return
            task["cancelled"] = True
            task["status"] = STATUS_CANCELLED
            task["updated_at"] = datetime.now().isoformat()
            self.add_log(task_id, "Download cancelled.", force_save=True)

    def reset_for_retry(self, task_id: str) -> Optional[dict]:
        with self.tasks_lock:
            task = self.tasks.get(task_id)
            if not task or task.get("status") != STATUS_FAILED:
                return None
            task["failed_tracks"] = 0
            task["failed_track_list"] = []
            task["status"] = STATUS_RUNNING
            task["progress"] = 0
            task["cancelled"] = False
            task["updated_at"] = datetime.now().isoformat()
            self.add_log(task_id, "Retrying task...", force_save=True)
            return task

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
                t_update = updates["track_update"]
                title = t_update.get("title")

                track = None
                for t in task["tracks"]:
                    if t.get("title") == title:
                        track = t
                        break

                if not track:
                    track = {"title": title, "status": "queued", "progress": 0}
                    task["tracks"].append(track)
                    if task["total_tracks"] == 0:
                        task["total_tracks"] = len(task["tracks"])

                if "status" in t_update:
                    track["status"] = t_update["status"]
                if "progress" in t_update:
                    track["progress"] = t_update["progress"]

            if "track_error" in updates:
                task["failed_tracks"] = task.get("failed_tracks", 0) + 1
                task["failed_track_list"].append(updates["track_error"])

            tracks = task.get("tracks", [])
            if tracks:
                total_p = sum(t.get("progress", 0) for t in tracks)
                task["progress"] = int(total_p / len(tracks))
                task["total_tracks"] = max(len(tracks), task.get("total_tracks", 0))
                task["completed_tracks"] = len([t for t in tracks if t["status"] == "completed"])

            task["updated_at"] = datetime.now().isoformat()
            self.save_task(task, force=False)

    def add_log(self, task_id: str, message: str, force_save: bool = False):
        timestamp = datetime.now().strftime("%H:%M:%S")
        entry = f"[{timestamp}] {message}"
        with self.tasks_lock:
            task = self.tasks.get(task_id)
            if task:
                task.setdefault("logs", []).append(entry)
                self.save_task(task, force=force_save)
        logger.info(f"Task {task_id}: {message}")
