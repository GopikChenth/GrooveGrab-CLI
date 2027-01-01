"""
Terminal UI components using Rich
"""
import time

from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.progress import BarColumn, Progress, TaskID, TaskProgressColumn, TextColumn
from rich.prompt import Prompt
from rich.table import Table

from .states import TaskStatus, TrackStatus, is_retryable, task_status, track_status

# Live progress shows at most this many in-progress tracks at once; finished
# tracks are printed as lines above it, so big playlists don't flood the screen.
MAX_ACTIVE_ROWS = 6
TITLE_WIDTH = 50

TRACK_STATUS_COLORS = {
    TrackStatus.COMPLETED: "green",
    TrackStatus.FAILED: "red",
    TrackStatus.DOWNLOADING: "yellow",
    TrackStatus.SEARCHING: "cyan",
    TrackStatus.QUEUED: "dim",
}

TASK_STATUS_LABELS = {
    TaskStatus.QUEUED: "..",
    TaskStatus.RUNNING: ">",
    TaskStatus.COMPLETED: "OK",
    TaskStatus.FAILED: "ERR",
    TaskStatus.CANCELLED: "STOP",
}


def _is_finished(task: dict) -> bool:
    status = task_status(task.get("status"))
    return status is not None and status.is_terminal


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
        table.add_row("Download Path", escape(self.config.get("default_download_path", "")))
        table.add_row("Audio Format", escape(self.config.get("audio_format", "")))
        table.add_row("Audio Quality", escape(self.config.get("audio_quality", "")))
        table.add_row("Config File", escape(str(self.config.config_file)))

        self.console.print(table)

    @staticmethod
    def _overall_description(task: dict) -> str:
        total = task.get("total_tracks", 0)
        if total <= 0:
            current = task.get("current_track") or "Downloading..."
            return f"[cyan]{escape(current[:TITLE_WIDTH])}[/cyan]"
        desc = f"Overall: {task.get('completed_tracks', 0)}/{total} tracks"
        if task.get("failed_tracks", 0) > 0:
            desc += f" ({task['failed_tracks']} failed)"
        return f"[cyan]{desc}[/cyan]"

    def show_live_progress(self, task_id: str, worker_thread=None, poll_interval: float = 0.3):
        with Progress(
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            console=self.console,
        ) as progress:
            main_task = progress.add_task("[cyan]Downloading...", total=100)
            rows: dict[str, TaskID] = {}  # title -> progress row, for tracks still in progress
            announced = None  # titles already printed as finished

            while True:
                task = self.dm.get_task(task_id)
                if not task:
                    if worker_thread is not None and not worker_thread.is_alive():
                        break
                    time.sleep(0.1)
                    continue

                tracks = task.get("tracks", [])
                if announced is None:
                    # On a retry, tracks finished last time aren't news.
                    announced = {t.get("title") for t in tracks if track_status(t.get("status")).is_terminal}

                progress.update(main_task, completed=task.get("progress", 0),
                                description=self._overall_description(task))

                for track in tracks:
                    title = track.get("title") or "Unknown"
                    state = track_status(track.get("status"))
                    label = escape(title[:TITLE_WIDTH])

                    if state.is_terminal:
                        if title in rows:
                            progress.remove_task(rows.pop(title))
                        if title not in announced:
                            announced.add(title)
                            mark = "[green]✓[/green]" if state == TrackStatus.COMPLETED else "[red]✗[/red]"
                            progress.console.print(f"{mark} {escape(title)}")
                        continue
                    if state == TrackStatus.QUEUED:
                        continue

                    if title not in rows and len(rows) < MAX_ACTIVE_ROWS:
                        rows[title] = progress.add_task(label, total=100)
                    if title in rows:
                        color = TRACK_STATUS_COLORS.get(state, "dim")
                        progress.update(rows[title], completed=track.get("progress", 0),
                                        description=f"[{color}]{label}[/{color}]")

                if _is_finished(task):
                    break
                if worker_thread is not None and not worker_thread.is_alive():
                    break

                time.sleep(poll_interval)

        if worker_thread is not None:
            worker_thread.join(timeout=5)
        self.show_task_result(self.dm.get_task(task_id) or {"id": task_id})

    def show_task_result(self, task: dict):
        """Print how a finished task ended and what to do next."""
        short_id = task.get("id", "")[:8]
        status = task_status(task.get("status"))
        total = task.get("total_tracks", 0)
        completed = task.get("completed_tracks", 0)
        failed = task.get("failed_tracks", 0)

        if status == TaskStatus.COMPLETED:
            if failed:
                self.console.print("\n[yellow]Download finished with some failed tracks[/yellow]")
            else:
                self.console.print("\n[green]OK: Download complete![/green]")
            self.console.print(f"[dim]Location: {escape(task.get('download_path', ''))}[/dim]")
            if total > 0:
                msg = f"Downloaded: {completed}/{total} tracks"
                if failed:
                    msg += f" ({failed} failed)"
                self.console.print(f"[dim]{msg}[/dim]")
        elif status == TaskStatus.FAILED:
            self.console.print("\n[red]Error: Download failed[/red]")
            if task.get("error"):
                self.console.print(f"[red]{escape(task['error'])}[/red]")
            self.console.print(f"[dim]Run 'grovegrab logs {short_id}' for details, "
                               "or 'grovegrab doctor' to check your setup[/dim]")
        elif status == TaskStatus.CANCELLED:
            self.console.print("\n[yellow]Warning: Download cancelled[/yellow]")
        else:
            self.console.print(f"\n[yellow]Task {short_id} is still {status or 'unknown'}[/yellow]")

        if is_retryable(task):
            self.console.print(f"[dim]Retry with 'grovegrab retry {short_id}'[/dim]")

    def show_tasks_table(self, tasks: list):
        if not tasks:
            self.console.print("[yellow]No active tasks[/yellow] [dim](use --all to include finished ones)[/dim]")
            return

        table = Table(title="Download Tasks", show_header=True)
        table.add_column("ID", style="dim")
        table.add_column("Status", style="cyan")
        table.add_column("Progress", style="green")
        table.add_column("Current Track", style="white")
        table.add_column("Stats", style="blue")

        for task in tasks:
            status = task.get("status") or "unknown"
            state = task_status(status)
            emoji = TASK_STATUS_LABELS.get(state, "?") if state else "?"
            stats = f"{task.get('completed_tracks', 0)}/{task.get('total_tracks', 0)}"
            if task.get("failed_tracks", 0) > 0:
                stats += f" ({task['failed_tracks']} failed)"

            table.add_row(
                task.get("id", "")[:8],
                f"{emoji} {status}",
                f"{task.get('progress', 0)}%",
                escape((task.get("current_track") or task.get("error") or "-")[:40]),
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
            self.console.print(log, markup=False, highlight=False)

    def follow_logs(self, task_id: str):
        self.console.print(f"[cyan]Following logs for task {task_id[:8]}[/cyan]")
        self.console.print("[dim]Press Ctrl+C to stop[/dim]\n")

        last_count = 0
        try:
            while True:
                # Re-read from disk: the download usually runs in another terminal.
                task = self.dm.get_task(task_id, refresh=True)
                logs = task.get("logs", []) if task else []
                if len(logs) < last_count:
                    last_count = 0  # Old lines were trimmed; start from the top.
                if len(logs) > last_count:
                    for log in logs[last_count:]:
                        self.console.print(log, markup=False, highlight=False)
                    last_count = len(logs)

                if task and _is_finished(task):
                    self.console.print(f"\n[cyan]Task {task['status']}[/cyan]")
                    break

                time.sleep(0.5)
        except KeyboardInterrupt:
            self.console.print("\n[yellow]Stopped following logs[/yellow]")

    def show_doctor(self, checks: list):
        marks = {"ok": "[green]✓[/green]", "warn": "[yellow]![/yellow]", "fail": "[red]✗[/red]"}
        table = Table(title="GroveGrab doctor", show_header=False, box=None, padding=(0, 1))
        table.add_column(width=1)
        table.add_column(style="bold")
        table.add_column()
        for check in checks:
            detail = escape(check.detail)
            if check.fix:
                detail += f"\n[dim]→ {escape(check.fix)}[/dim]"
            table.add_row(marks.get(check.status, "?"), escape(check.name), detail)
        self.console.print(table)

        failed = sum(1 for c in checks if c.status == "fail")
        if failed:
            self.console.print(f"\n[red]{failed} problem(s) found.[/red] Fix them and run 'grovegrab doctor' again.")
        else:
            self.console.print("\n[green]Everything looks good.[/green]")

    def batch_download(self, urls: list, workers: int) -> list:
        self.console.print(f"[cyan]Starting batch download of {len(urls)} URLs[/cyan]")

        with Progress(console=self.console) as progress:
            task = progress.add_task("[cyan]Downloading...", total=len(urls))
            results = self.dm.batch_download(urls, workers, on_progress=lambda: progress.advance(task))

        results = [t for t in results if t]
        completed = [t for t in results if t.get("status") == TaskStatus.COMPLETED and not t.get("failed_tracks")]
        if len(completed) == len(results):
            self.console.print("[green]OK: Batch download complete![/green]")
        else:
            self.console.print(
                f"[yellow]Batch finished: {len(completed)}/{len(results)} downloads fully succeeded[/yellow]"
            )
            self.show_tasks_table([t for t in results if t not in completed])
        return results
