"""
Task persistence and management
"""
import json
import logging
from datetime import datetime
from pathlib import Path
from threading import RLock
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

class TaskManager:
    def __init__(self, config_dir: Path):
        self.tasks_dir = config_dir / "tasks"
        self.tasks_dir.mkdir(parents=True, exist_ok=True)
        
        self.tasks: Dict[str, dict] = {}
        self.tasks_lock = RLock()
        self._load_tasks()

    def _load_tasks(self):
        """Load tasks from disk"""
        try:
            for task_file in self.tasks_dir.glob("*.json"):
                try:
                    with open(task_file, 'r', encoding='utf-8') as f:
                        task = json.load(f)
                        self.tasks[task['id']] = task
                except Exception as e:
                    logger.error(f"Failed to load task file {task_file}: {e}")
        except Exception as e:
            logger.error(f"Failed to load tasks directory: {e}")

    def save_task(self, task: dict):
        """Save a single task to disk and memory"""
        task_id = task['id']
        try:
            with self.tasks_lock:
                self.tasks[task_id] = task
                task_file = self.tasks_dir / f"{task_id}.json"
                with open(task_file, 'w', encoding='utf-8') as f:
                    json.dump(task, f, indent=2)
        except Exception as e:
            logger.error(f"Failed to save task {task_id}: {e}")

    def create_task(self, task_id: str, url: str, download_path: str) -> dict:
        """Initialize a new task structure"""
        with self.tasks_lock:
            task = {
                'id': task_id,
                'url': url,
                'type': 'download',
                'status': 'running',
                'progress': 0,
                'total_tracks': 0,
                'completed_tracks': 0,
                'failed_tracks': 0,
                'current_track': '',
                'tracks': [],
                'download_path': str(download_path),
                'logs': [],
                'failed_track_list': [],
                'created_at': datetime.now().isoformat(),
                'updated_at': datetime.now().isoformat(),
                'cancelled': False,
            }
            self.save_task(task)
            return task

    def get_all(self) -> List[dict]:
        with self.tasks_lock:
            return list(self.tasks.values())

    def get(self, task_id: str) -> Optional[dict]:
        with self.tasks_lock:
            return self.tasks.get(task_id)

    def delete(self, task_id: str) -> bool:
        with self.tasks_lock:
            if task_id in self.tasks:
                self.tasks.pop(task_id)
                task_file = self.tasks_dir / f"{task_id}.json"
                if task_file.exists():
                    try:
                        task_file.unlink()
                    except OSError:
                        pass
                return True
            return False

    def update_from_event(self, task_id: str, updates: dict):
        """Update task state based on downloader event"""
        with self.tasks_lock:
            task = self.tasks.get(task_id)
            if not task: return

            if 'total_tracks' in updates:
                task['total_tracks'] = updates['total_tracks']
            
            if 'current_track' in updates:
                task['current_track'] = updates['current_track']

            if 'track_update' in updates:
                t_update = updates['track_update']
                title = t_update.get('title')
                
                # Find or create track
                track = None
                for t in task['tracks']:
                    if t.get('title') == title:
                        track = t
                        break
                
                if not track:
                    track = {'title': title, 'status': 'queued', 'progress': 0}
                    task['tracks'].append(track)
                    # If total tracks is still 0 (e.g. single download or unknown), update it
                    if task['total_tracks'] == 0:
                        task['total_tracks'] = len(task['tracks'])

                # Apply updates
                if 'status' in t_update:
                    track['status'] = t_update['status']
                if 'progress' in t_update:
                    track['progress'] = t_update['progress']

            if 'track_error' in updates:
                 task['failed_tracks'] = task.get('failed_tracks', 0) + 1
                 task['failed_track_list'].append(updates['track_error'])

            # Recalculate component stats
            tracks = task.get('tracks', [])
            if tracks:
                total_p = sum(t.get('progress', 0) for t in tracks)
                task['progress'] = int(total_p / len(tracks))
                task['total_tracks'] = max(len(tracks), task.get('total_tracks', 0))
                task['completed_tracks'] = len([t for t in tracks if t['status'] == 'completed'])

            task['updated_at'] = datetime.now().isoformat()
            self.save_task(task)

    def add_log(self, task_id: str, message: str):
        """Add a log entry to a task"""
        timestamp = datetime.now().strftime('%H:%M:%S')
        entry = f"[{timestamp}] {message}"
        with self.tasks_lock:
            task = self.tasks.get(task_id)
            if task:
                task.setdefault('logs', []).append(entry)
                # We typically save on status change, but saving on every log might be too much I/O.
                # Use a strategy or just save. For now, we save to ensure persistence.
                self.save_task(task)
        logger.info(f"Task {task_id}: {message}")
