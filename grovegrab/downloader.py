"""
SpotDL integration and download handling
"""
import logging
import re
import subprocess
import os
import sys
from pathlib import Path
from typing import List, Optional, Callable
import spotipy
from spotipy.oauth2 import SpotifyClientCredentials

logger = logging.getLogger(__name__)

class SpotDLDownloader:
    def __init__(self, config_manager):
        self.config_manager = config_manager
        self.processes = {}  # task_id -> subprocess.Popen

    def _get_start_options(self):
        """Get subprocess creation flags/env"""
        creationflags = 0
        if sys.platform == 'win32':
             # CREATE_NO_WINDOW
            creationflags = 0x08000000 
        
        env = os.environ.copy()
        env['PYTHONWARNINGS'] = 'ignore'
        return creationflags, env

    def validate_url(self, url: str) -> dict:
        patterns = {
            'track': r'spotify\.com/track/([a-zA-Z0-9]+)',
            'playlist': r'spotify\.com/playlist/([a-zA-Z0-9]+)',
            'album': r'spotify\.com/album/([a-zA-Z0-9]+)',
            'artist': r'spotify\.com/artist/([a-zA-Z0-9]+)',
        }
        for url_type, pattern in patterns.items():
            m = re.search(pattern, url)
            if m:
                return {'valid': True, 'type': url_type, 'id': m.group(1), 'url': url}
        return {
            'valid': False,
            'error': 'Invalid Spotify URL. Please provide a valid track, playlist, album, or artist URL.',
        }

    def get_playlist_name(self, url: str) -> Optional[str]:
        """Extract playlist/album name from Spotify metadata"""
        try:
            validation = self.validate_url(url)
            if not validation.get('valid'):
                return None
            
            url_type = validation.get('type')
            spotify_id = validation.get('id')
            
            # Using spotipy
            client_id = self.config_manager.get('client_id')
            client_secret = self.config_manager.get('client_secret')
            
            if not client_id or not client_secret:
                return None

            # Suppress Spotipy cache warnings
            old_stderr = sys.stderr
            try:
                sys.stderr = open(os.devnull, 'w')
                sp = spotipy.Spotify(auth_manager=SpotifyClientCredentials(
                    client_id=client_id,
                    client_secret=client_secret
                ))
                
                name = None
                if url_type == 'album':
                    result = sp.album(spotify_id)
                    name = result.get('name')
                elif url_type == 'playlist':
                    result = sp.playlist(spotify_id)
                    name = result.get('name')
            finally:
                sys.stderr.close()
                sys.stderr = old_stderr
            
            if name:
                name = name.strip('"\'')
                name = re.sub(r'[<>:"/\\|?*]', '_', name)
                if len(name) > 100: name = name[:100]
                return name
            
            return f"{url_type}_{spotify_id[:8]}"
            
        except Exception as e:
            logger.error(f"Failed to get playlist name: {e}")
            try:
                validation = self.validate_url(url)
                if validation.get('valid'):
                    return f"{validation.get('type')}_{validation.get('id')[:8]}"
            except:
                pass
            return None

    def _build_command(self, url: str, download_path: str) -> List[str]:
        cmd = ['spotdl', url]
        if download_path:
            cmd.extend(['--output', download_path])
        
        audio_format = self.config_manager.get('audio_format', 'mp3')
        cmd.extend(['--output-format', audio_format])
        cmd.extend(['--path-template', '{artists}/{album}/{title}.{ext}'])
        return cmd

    def download(self, task_id: str, url: str, download_path: str, 
                 progress_callback: Callable[[str, dict], None],
                 log_callback: Callable[[str], None]) -> dict:
        
        cmd = self._build_command(url, download_path)
        flags, env = self._get_start_options()

        try:
            log_callback(f"Executing: {' '.join(cmd[:2])}...")
            
            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,  # Merge stderr into stdout
                text=False,
                bufsize=0,
                creationflags=flags,
                env=env
            )
            self.processes[task_id] = process

            buffer = b''
            dns_error_count = 0
            
            while True:
                char = process.stdout.read(1)
                if not char:
                    break
                
                buffer += char
                if char == b'\n' or char == b'\r':
                    line = buffer.decode('utf-8', errors='replace').strip()
                    buffer = b''
                    
                    if not line: continue

                    if 'getaddrinfo failed' in line or 'Failed to resolve' in line:
                        dns_error_count += 1
                        continue

                    # Filter noise
                    if any(x in line for x in ["pkg_resources", "UserWarning", "search-query"]):
                        continue

                    log_callback(line)
                    updates = self._parse_line(line)
                    if updates:
                        progress_callback(task_id, updates)

            process.wait()
            self.processes.pop(task_id, None)

            if process.returncode == 0:
                return {'success': True}
            else:
                return {'success': False, 'error': f"Exit code {process.returncode}"}

        except Exception as e:
            logger.error(f"SpotDL error: {e}")
            return {'success': False, 'error': str(e)}

    def cancel(self, task_id: str):
        proc = self.processes.get(task_id)
        if proc:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                proc.kill()
    
    def _parse_line(self, line: str) -> dict:
        """Parse a line of SpotDL output and return state updates"""
        updates = {}
        
        # Found X songs
        m_total = re.search(r"Found\s+(\d+)\s+(songs?|tracks?)", line, re.IGNORECASE)
        if m_total:
            updates['total_tracks'] = int(m_total.group(1))

        # Extract Title
        title = None
        m_title = re.search(r'"([^"\n]+)"', line)
        if m_title: title = m_title.group(1)
        
        if not title:
             m_searching = re.search(r'Searching YouTube Music for "([^"]+)"', line)
             if m_searching: title = m_searching.group(1)

        if not title:
            m_processing = re.search(r"(?:Downloading|Processing)[:\s]+(.+)$", line, re.IGNORECASE)
            if m_processing: title = m_processing.group(1).strip()
            
        if title:
            updates['current_track'] = title
            updates['track_update'] = {'title': title} # specialized key for track logic

            lowered = line.lower()
            if 'searching' in lowered:
                updates['track_update']['status'] = 'searching'
            elif 'downloading' in lowered or 'processing' in lowered:
                updates['track_update']['status'] = 'downloading'
                m_pct = re.search(r"(\d{1,3})%", line)
                if m_pct:
                    updates['track_update']['progress'] = int(m_pct.group(1))
            elif 'downloaded' in lowered or 'completed' in lowered:
                updates['track_update']['status'] = 'completed'
                updates['track_update']['progress'] = 100
            elif 'failed' in lowered or 'error' in lowered:
                updates['track_update']['status'] = 'failed'
                updates['track_error'] = line

        return updates
