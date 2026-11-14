"""
Terminal UI components using Rich
"""
import time
from typing import Optional

from rich.console import Console
from rich.panel import Panel
from rich.progress import BarColumn, Progress, TaskProgressColumn, TextColumn
from rich.prompt import Prompt
from rich.table import Table

TRACK_STATUS_COLORS = {
    "completed": "green",
    "failed": "red",
    "downloading": "yellow",
    "searching": "cyan",
    "queued": "dim",
}


class UIManager:
    def __init__(self, console: Console, download_manager, config_manager):
        self.console = console
        self.dm = download_manager
        self.config = config_manager

    def run_setup_wizard(self):
        self.console.print(
            Panel.fit(
                "[bold cyan]🎵 GroveGrab Setup Wizard[/bold cyan]\n\n"
                "Get your Spotify API credentials from:\n"
                "[link]https://developer.spotify.com/dashboard[/link]",
                border_style="cyan",
            )
        )

        client_id = Prompt.ask("\n[cyan]Spotify Client ID[/cyan]")
        client_secret = Prompt.ask("[cyan]Spotify Client Secret[/cyan]", password=True)

        if self.config.is_android:
            self.console.print("\n[yellow]Android/Termux Tips:[/yellow]")
            self.console.print(f"- Internal Storage: {self.config.default_download_path}")
            self.console.print("- SD Card: /storage/XXXX-XXXX/Music/GroveGrab")
            self.console.print("- Run 'termux-setup-storage' first for storage access")
            self.console.print("- Use 'ls /storage/' to find your SD card path\n")

        download_path = Prompt.ask(
            "[cyan]Default download path[/cyan]",
            default=self.config.default_download_path,
        )

        format_choice = Prompt.ask(
            "[cyan]Audio format[/cyan]",
            choices=["mp3", "flac", "ogg", "opus", "m4a"],
            default="mp3",
        )

        quality = Prompt.ask(
            "[cyan]Audio quality[/cyan]",
            choices=["128k", "192k", "256k", "320k"],
            default="320k",
        )

        self.config.update(
            client_id=client_id,
            client_secret=client_secret,
            default_download_path=download_path,
            audio_format=format_choice,
            audio_quality=quality,
        )

        self.console.print("\n[green]OK: Configuration saved![/green]")
        self.console.print(f"Config location: [dim]{self.config.config_file}[/dim]")

    def show_config(self):
        table = Table(title="Current Configuration", show_header=True)
        table.add_column("Setting", style="cyan")
        table.add_column("Value", style="green")

        client_id = self.config.get("client_id", "")
        client_secret = self.config.get("client_secret", "")

        table.add_row("Client ID", f"{client_id[:8]}..." if client_id else "[red]Not set[/red]")
        table.add_row("Client Secret", "***" if client_secret else "[red]Not set[/red]")
        table.add_row("Download Path", self.config.get("default_download_path", ""))
        table.add_row("Audio Format", self.config.get("audio_format", ""))
        table.add_row("Audio Quality", self.config.get("audio_quality", ""))
        table.add_row("Config File", str(self.config.config_file))

        self.console.print(table)

    def show_live_progress(self, task_id: str, worker_thread=None):
        with Progress(
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            console=self.console,
        ) as progress:
            main_task = progress.add_task("[cyan]Downloading...", total=100)
            track_tasks = {}

            while True:
                task = self.dm.get_task(task_id)
                if not task:
                    time.sleep(0.1)
                    continue

                total_tracks = task.get("total_tracks", 0)
                completed_tracks = task.get("completed_tracks", 0)
                failed_tracks = task.get("failed_tracks", 0)

                if total_tracks > 0:
                    desc = f"[cyan]Overall: {completed_tracks}/{total_tracks} tracks"
                    if failed_tracks > 0:
                        desc += f" ({failed_tracks} failed)"
                    desc += "[/cyan]"
                else:
                    desc = f"[cyan]{task.get('current_track', 'Downloading...')}[/cyan]"

                progress.update(main_task, completed=task.get("progress", 0), description=desc)

                for track in task.get("tracks", []):
                    track_title = track.get("title", "Unknown")
                    track_status = track.get("status", "queued")
                    track_progress = 100 if track_status == "completed" else track.get("progress", 0)
                    color = TRACK_STATUS_COLORS.get(track_status, "dim")

                    if track_title not in track_tasks:
                        track_tasks[track_title] = progress.add_task(
                            f"[{color}]{track_title[:50]}[/{color}]",
                            total=100,
                        )

                    progress.update(
                        track_tasks[track_title],
                        completed=track_progress,
                        description=f"[{color}]{track_title[:50]}[/{color}]",
                    )

                if task.get("status") in ["completed", "failed", "cancelled"]:
                    break

                time.sleep(0.3)

        task = self.dm.get_task(task_id) or {}
        status = task.get("status")
        if status == "completed":
            self.console.print("\n[green]OK: Download complete![/green]")
            self.console.print(f"[dim]Location: {task.get('download_path', '')}[/dim]")
            total = task.get("total_tracks", 0)
            completed = task.get("completed_tracks", 0)
            failed = task.get("failed_tracks", 0)
            if total > 0:
                msg = f"Downloaded: {completed}/{total} tracks"
                if failed > 0:
                    msg += f" ({failed} failed)"
                self.console.print(f"[dim]{msg}[/dim]")
        elif status == "failed":
            self.console.print("\n[red]Error: Download failed[/red]")
            self.console.print(f"[dim]Run 'grovegrab logs {task_id[:8]}' for details[/dim]")
        else:
            self.console.print("\n[yellow]Warning: Download cancelled[/yellow]")

        if worker_thread:
            worker_thread.join(timeout=2)

    def show_simple_status(self, task_id: str):
        self.console.print("[cyan]Starting download...[/cyan]")
        self.console.print(f"Task ID: [dim]{task_id[:8]}[/dim]")
        time.sleep(0.5)
        self.console.print("[green]OK:[/green] Download started")
        self.console.print("Watch progress: [cyan]grovegrab list[/cyan]")
        self.console.print(f"View logs: [cyan]grovegrab logs {task_id[:8]}[/cyan]")

    def show_tasks_table(self, tasks: list):
        if not tasks:
            self.console.print("[yellow]No active tasks[/yellow]")
            return

        table = Table(title="Download Tasks", show_header=True)
        table.add_column("ID", style="dim")
        table.add_column("Status", style="cyan")
        table.add_column("Progress", style="green")
        table.add_column("Current Track", style="white")
        table.add_column("Stats", style="blue")

        status_emojis = {
            "running": ">",
            "completed": "OK",
            "failed": "ERR",
            "cancelled": "STOP",
        }

        for task in tasks:
            status = task.get("status", "unknown")
            emoji = status_emojis.get(status, "?")
            stats = f"{task.get('completed_tracks', 0)}/{task.get('total_tracks', 0)}"
            if task.get("failed_tracks", 0) > 0:
                stats += f" ({task['failed_tracks']} failed)"

            table.add_row(
                task.get("id", "")[:8],
                f"{emoji} {status}",
                f"{task.get('progress', 0)}%",
                task.get("current_track", "-")[:40],
                stats,
            )

        self.console.print(table)

    def show_logs(self, task_id: str):
        logs = self.dm.get_task_logs(task_id)
        if not logs:
            self.console.print(f"[red]Error:[/red] No logs found for task {task_id[:8]}")
            return

        self.console.print(
            Panel.fit(
                f"[bold cyan]Logs for task {task_id[:8]}[/bold cyan]",
                border_style="cyan",
            )
        )
        for log in logs:
            self.console.print(log)

    def follow_logs(self, task_id: str):
        self.console.print(f"[cyan]Following logs for task {task_id[:8]}[/cyan]")
        self.console.print("[dim]Press Ctrl+C to stop[/dim]\n")

        last_count = 0
        try:
            while True:
                logs = self.dm.get_task_logs(task_id)
                if logs and len(logs) > last_count:
                    for log in logs[last_count:]:
                        self.console.print(log)
                    last_count = len(logs)

                task = self.dm.get_task(task_id)
                if task and task.get("status") in ["completed", "failed", "cancelled"]:
                    self.console.print(f"\n[cyan]Task {task['status']}[/cyan]")
                    break

                time.sleep(0.5)
        except KeyboardInterrupt:
            self.console.print("\n[yellow]Stopped following logs[/yellow]")

    def batch_download(self, urls: list, workers: int):
        self.console.print(f"[cyan]Starting batch download of {len(urls)} URLs[/cyan]")

        with Progress(console=self.console) as progress:
            task = progress.add_task("[cyan]Downloading...", total=len(urls))
            self.dm.batch_download(urls, workers, on_progress=lambda: progress.advance(task))

        self.console.print("[green]OK: Batch download complete![/green]")
