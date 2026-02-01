"""
Core download manager - Facade for Config, Tasks, and Downloader modules
"""
import logging
import socket
from datetime import datetime
from threading import Thread
from typing import List, Optional

from .config import ConfigManager
from .tasks import TaskManager
from .downloader import SpotDLDownloader

logger = logging.getLogger(__name__)

def check_internet_connection():
    try:
        socket.create_connection(("8.8.8.8", 53), timeout=3)
        return True
    except OSError:
        return False

class DownloadManager:
    def __init__(self):
        self.config = ConfigManager()
        self.tasks = TaskManager(self.config.config_dir)
        self.downloader = SpotDLDownloader(self.config)

    # ------------------ Config / Utils ------------------ #
    
    def validate_url(self, url: str) -> dict:
        return self.downloader.validate_url(url)
        
    def get_config(self) -> dict:
        return self.config.config.copy()

    def update_config(self, **kwargs):
        # Handle 'has_credentials' logic if needed, but config manager handles saves
        # We might need to map keys manually if they differ, but let's assume direct mapping
        self.config.update(**kwargs)
        return True

    # ------------------ Tasks Read/Write ------------------ #

    def get_all_tasks(self) -> List[dict]:
        return self.tasks.get_all()

    def get_task(self, task_id: str) -> Optional[dict]:
        return self.tasks.get(task_id)

    def get_task_logs(self, task_id: str) -> List[str]:
        task = self.tasks.get(task_id)
        return task['logs'] if task else []

    # ------------------ Actions ------------------ #

    def start_download(self, task_id: str, url: str, download_path: str = None):
        # 1. Check Credentials
        if not self.config.has_credentials():
            task = self.tasks.create_task(task_id, url, download_path or "")
            self.tasks.add_log(task_id, 'ERROR: Spotify credentials not configured.')
            # Mark failed
            task['status'] = 'failed'
            self.tasks.save_task(task)
            return

        # 2. Check Internet
        if not check_internet_connection():
            task = self.tasks.create_task(task_id, url, download_path or "")
            self.tasks.add_log(task_id, 'ERROR: No internet connection.')
            task['status'] = 'failed'
            self.tasks.save_task(task)
            return

        # 3. Determine Path (if playlist/album)
        final_path = download_path or self.config.get('default_download_path')
        
        # We need validation to know type before creating task ideally, or update it later.
        # Let's create the task first to show "starting..."
        self.tasks.create_task(task_id, url, final_path)
        self.tasks.add_log(task_id, f"Initializing download for {url}")

        try:
            name = self.downloader.get_playlist_name(url)
            if name:
                import os
                final_path = os.path.join(final_path, name)
                self.tasks.add_log(task_id, f"Detected name: {name}")
                # Update task path
                task = self.tasks.get(task_id)
                if task:
                    task['download_path'] = final_path
                    self.tasks.save_task(task)
        except Exception as e:
            logger.warning(f"Could not resolve name: {e}")

        # Ensure dir exists
        import os
        os.makedirs(final_path, exist_ok=True)

        # 4. Start Download Process (Synchronous call in a Thread usually, but here we are in a Thread?)
        # The CLI calls this in a Thread usually (ui.py).
        # We will assume this method is running in a worker thread or we should spawn one?
        # Usage in ui.py: 
        #   thread = threading.Thread(target=dm.start_download, ...)
        # So this runs in a thread. We can block.

        self.tasks.add_log(task_id, "Starting SpotDL...")
        
        def on_progress(tid, updates):
            self.tasks.update_from_event(tid, updates)
        
        def on_log(msg):
            self.tasks.add_log(task_id, msg)

        result = self.downloader.download(task_id, url, final_path, on_progress, on_log)

        # 5. Handle Completion
        task = self.tasks.get(task_id)
        if not task: return

        if task.get('cancelled'):
            task['status'] = 'cancelled'
            self.tasks.add_log(task_id, "Download cancelled.")
        elif result['success']:
            task['status'] = 'completed'
            task['progress'] = 100
            # Force all tracks to complete if success
            for t in task['tracks']:
                if t['status'] != 'failed':
                    t['status'] = 'completed' 
                    t['progress'] = 100
            self.tasks.add_log(task_id, "Download completed successfully.")
        else:
            task['status'] = 'failed'
            self.tasks.add_log(task_id, f"Download failed: {result.get('error')}")
        
        self.tasks.save_task(task)

    def cancel_task(self, task_id: str) -> bool:
        task = self.tasks.get(task_id)
        if not task or task['status'] != 'running':
            return False
        
        # Mark cancelled in DB
        task['cancelled'] = True
        task['status'] = 'cancelled'
        self.tasks.save_task(task)
        self.tasks.add_log(task_id, "Cancelling...")

        # Kill process
        self.downloader.cancel(task_id)
        return True

    def retry_failed(self, task_id: str) -> bool:
        task = self.tasks.get(task_id)
        if not task or task['status'] != 'failed':
            return False
        
        # Reset state
        task['failed_tracks'] = 0
        task['failed_track_list'] = []
        task['status'] = 'running'
        task['logs'].append(f"[{datetime.now().strftime('%H:%M:%S')}] Retrying task...")
        self.tasks.save_task(task)

        # Spawn new thread
        t = Thread(target=self.start_download, args=(task_id, task['url'], task.get('download_path')), daemon=True)
        t.start()
        return True

    def delete_task(self, task_id: str) -> bool:
        self.downloader.cancel(task_id) # Ensure stopped
        return self.tasks.delete(task_id)
