"""
GroveGrab CLI - Main Command Line Interface
"""
import errno
import json
import logging
import os
from pathlib import Path
import sys
from typing import Iterable, Optional
import uuid

from rich.console import Console
from rich.prompt import Confirm
import typer

from .config import ConfigManager
from .core import DownloadManager
from .downloader import validate_url
from .states import TaskStatus, task_status
from .ui import UIManager

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_INTERRUPTED = 130

app = typer.Typer(
    name="grovegrab",
    help="Download Spotify tracks, playlists, albums, and artists",
    add_completion=False,
)
console = Console()
config_manager = ConfigManager()
download_manager = DownloadManager(config=config_manager)
ui = UIManager(console, download_manager=download_manager, config_manager=config_manager)


def show_ascii_banner():
    try:
        current_dir = Path(__file__).parent
        ascii_file = current_dir / "ascii-art.txt"

        if ascii_file.exists():
            ascii_art = ascii_file.read_text(encoding="utf-8")
            lines = ascii_art.rstrip().split("\n")

            colors = [
                "#00d4ff",
                "#00c8f0",
                "#00bce0",
                "#00b0d0",
                "#00a4c0",
                "#7b68ee",
                "#9370db",
                "#ba55d3",
                "#da70d6",
                "#ff00ff",
            ]

            for i, line in enumerate(lines):
                color = colors[min(i, len(colors) - 1)]
                console.print(f"[{color}]{line}[/{color}]")

            console.print()
    except Exception:
        pass


def _is_interactive() -> bool:
    """True when a person can answer prompts (stdin is a terminal)."""
    try:
        return sys.stdin.isatty()
    except (AttributeError, ValueError):
        return False


def check_first_run() -> bool:
    if not config_manager.has_credentials():
        if not _is_interactive():
            # Scripts, CI and agents can't answer the setup prompt.
            console.print("[red]Error:[/red] Spotify credentials are not configured.")
            console.print(
                "Run [cyan]grovegrab auth[/cyan] in a terminal, or set "
                "GROVEGRAB_CLIENT_ID and GROVEGRAB_CLIENT_SECRET."
            )
            raise typer.Exit(EXIT_FAILED)
        show_ascii_banner()
        console.print()
        console.print("[yellow]👋 Welcome to GroveGrab![/yellow]")
        console.print()
        console.print("Before you can download music, you need to set up your Spotify API credentials.")
        console.print("This is [green]FREE[/green] and takes just 2 minutes!")
        console.print()
        console.print("📋 Quick Setup:")
        console.print("   1. Get credentials from [link]https://developer.spotify.com/dashboard[/link]")
        console.print("   2. Run: [cyan]grovegrab auth[/cyan]")
        console.print("   3. Start downloading!")
        console.print()

        if Confirm.ask("Would you like to set up now?", default=True):
            ui.run_setup_wizard()
            console.print()
            console.print("[green]✓[/green] Setup complete! You can now download music.")
            console.print()
            return True

        console.print()
        console.print(
            "[yellow]Remember to run[/yellow] [cyan]grovegrab auth[/cyan] [yellow]before downloading![/yellow]"
        )
        console.print()
        raise typer.Exit(EXIT_FAILED)
    return False


def exit_code_for(tasks: Iterable[Optional[dict]]) -> int:
    """0 only when every task completed with no failed tracks (see states.py)."""
    for task in tasks:
        if not task or task_status(task.get("status")) != TaskStatus.COMPLETED or task.get("failed_tracks"):
            return EXIT_FAILED
    return EXIT_OK


def watch_task(task_id: str, worker_thread) -> int:
    """Show live progress; Ctrl+C cancels the download instead of orphaning it."""
    try:
        ui.show_live_progress(task_id, worker_thread=worker_thread)
    except KeyboardInterrupt:
        download_manager.cancel_task(task_id)
        if worker_thread is not None:
            worker_thread.join(timeout=10)
        console.print("\n[yellow]Download cancelled[/yellow]")
        return EXIT_INTERRUPTED
    return exit_code_for([download_manager.get_task(task_id)])


def resolve_target_task(task_id: str) -> dict:
    target, matches = download_manager.resolve_task_by_prefix(task_id)
    if not matches:
        console.print(f"[red]Error:[/red] Task not found: {task_id}")
        raise typer.Exit(1)
    if len(matches) > 1:
        console.print(f"[yellow]Warning:[/yellow] Multiple tasks match: {task_id}")
        for t in matches:
            console.print(f"  - {t['id'][:8]}")
        raise typer.Exit(1)
    assert target is not None
    return target


@app.command(name="dl")
def download(
    url: str = typer.Argument(..., help="Spotify URL to download"),
    output: str = typer.Option(None, "--output", "-o", help="Download directory"),
    format: str = typer.Option(None, "--format", "-f", help="Audio format (mp3, flac, etc.)"),
    quality: str = typer.Option(None, "--quality", "-q", help="Audio quality (128k, 192k, 256k, 320k)"),
    # Kept only so existing commands and scripts keep working; progress is always shown.
    watch: bool = typer.Option(True, "--watch/--no-watch", "-w", hidden=True),
    detach: bool = typer.Option(False, "--detach", "-d", hidden=True),
):
    """
    Download from a Spotify URL

    Examples:
        grovegrab dl "https://open.spotify.com/track/..."
        grovegrab dl "url" --format flac --quality 320k
        grovegrab dl "url" --output ~/Music
    """
    check_first_run()

    if detach:
        console.print("[yellow]Note:[/yellow] --detach is no longer supported; downloading in the foreground.")

    validation = validate_url(url)
    if not validation["valid"]:
        console.print(f"[red]Error:[/red] Invalid URL: {validation['error']}")
        raise typer.Exit(1)

    task_id = str(uuid.uuid4())
    console.print(f"[cyan]Starting download:[/cyan] {validation['type']} [dim](task {task_id[:8]})[/dim]")

    thread = download_manager.start_download_async(
        task_id=task_id,
        url=validation["url"],
        download_path=output,
        audio_format=format,
        quality=quality,
    )
    raise typer.Exit(watch_task(task_id, thread))


@app.command(name="auth")
def setup(
    interactive: bool = typer.Option(True, "--interactive/--no-interactive", hidden=True),
):
    """
    Configure Spotify API credentials

    Get credentials from: https://developer.spotify.com/dashboard
    """
    if not interactive:
        console.print("Set GROVEGRAB_CLIENT_ID and GROVEGRAB_CLIENT_SECRET, or run [cyan]grovegrab auth[/cyan].")
        return
    show_ascii_banner()
    ui.run_setup_wizard()


@app.command()
def config(
    show: bool = typer.Option(False, "--show", help="Show current configuration"),
    reset: bool = typer.Option(False, "--reset", help="Reset configuration"),
):
    """
    Manage configuration
    """
    if reset:
        if Confirm.ask("Reset all configuration?"):
            config_manager.reset()
            console.print("[green]OK:[/green] Configuration reset")
        return

    if show:
        ui.show_config()
    else:
        console.print("Use --show to view or run 'grovegrab auth' to configure")


@app.command(name="list")
def list_tasks(
    show_all: bool = typer.Option(False, "--all", "-a", help="Show all tasks including finished ones"),
    as_json: bool = typer.Option(False, "--json", help="Print tasks as JSON (for scripts and agents)"),
):
    """
    List download tasks (queued and running by default)
    """
    tasks = download_manager.get_all_tasks()
    if not show_all:
        tasks = [t for t in tasks if (task_status(t.get("status")) or TaskStatus.FAILED).is_active]
    tasks = sorted(tasks, key=lambda t: t.get("created_at", ""), reverse=True)

    if as_json:
        fields = (
            "id", "url", "status", "error", "progress", "total_tracks", "completed_tracks",
            "failed_tracks", "download_path", "created_at", "updated_at",
        )
        print(json.dumps([{k: t.get(k) for k in fields} for t in tasks], indent=2))
        return
    ui.show_tasks_table(tasks)


@app.command()
def cancel(task_id: str = typer.Argument(..., help="Task ID to cancel")):
    """
    Cancel a running download task
    """
    target = resolve_target_task(task_id)
    if download_manager.cancel_task(target["id"]):
        console.print(f"[green]OK:[/green] Task {task_id} cancelled")
    else:
        status = target.get("status") or "unknown"
        console.print(f"[red]Error:[/red] Task is not queued or running (status: {status})")
        raise typer.Exit(1)


@app.command()
def retry(task_id: str = typer.Argument(..., help="Task ID to retry")):
    """
    Retry a failed or cancelled task, or download a finished task's failed tracks
    """
    target = resolve_target_task(task_id)
    thread = download_manager.retry_failed(target["id"])
    if not thread:
        status = target.get("status") or "unknown"
        console.print(f"[red]Error:[/red] Nothing to retry (status: {status}, no failed tracks)")
        raise typer.Exit(1)
    console.print(f"[green]OK:[/green] Task {task_id} restarted")
    raise typer.Exit(watch_task(target["id"], thread))


@app.command()
def logs(
    task_id: str = typer.Argument(..., help="Task ID"),
    follow: bool = typer.Option(False, "--follow", "-f", help="Follow log output"),
):
    """
    View logs for a download task
    """
    target = resolve_target_task(task_id)
    if follow:
        ui.follow_logs(target["id"])
    else:
        ui.show_logs(target["id"])


@app.command()
def batch(
    file: Path = typer.Argument(..., help="File containing URLs (one per line)"),
    workers: int = typer.Option(3, "--workers", "-w", help="Concurrent downloads"),
):
    """
    Download multiple URLs from a file
    """
    if not file.exists():
        console.print(f"[red]Error:[/red] File not found: {file}")
        raise typer.Exit(1)

    urls = [line.strip() for line in file.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not urls:
        console.print("[red]Error:[/red] No URLs found in file")
        raise typer.Exit(1)

    console.print(f"[cyan]Found {len(urls)} URLs[/cyan]")
    try:
        results = ui.batch_download(urls, max(1, workers))
    except KeyboardInterrupt:
        console.print("\n[yellow]Batch cancelled[/yellow]")
        raise typer.Exit(EXIT_INTERRUPTED) from None
    raise typer.Exit(exit_code_for(results or []))


@app.command()
def doctor(
    as_json: bool = typer.Option(False, "--json", help="Print results as JSON (for scripts and agents)"),
    offline: bool = typer.Option(False, "--offline", help="Skip the network and Spotify login checks"),
):
    """
    Check that everything a download needs is in place
    """
    from .doctor import FAIL, run_checks

    checks = run_checks(config_manager, network=not offline)
    if as_json:
        print(json.dumps([c.to_dict() for c in checks], indent=2))
    else:
        ui.show_doctor(checks)
    raise typer.Exit(EXIT_FAILED if any(c.status == FAIL for c in checks) else EXIT_OK)


@app.command()
def version():
    """
    Show version information
    """
    show_ascii_banner()
    from . import __version__

    console.print(f"[cyan]GroveGrab CLI[/cyan] v{__version__}")
    console.print("Built for music lovers")


def _ensure_utf8_output():
    """Make stdout/stderr UTF-8 when they aren't already.

    A real Windows console is always UTF-8 in Python 3.6+, but output that is
    redirected to a file or pipe (``grovegrab doctor > report.txt``, CI logs,
    Git Bash) uses the ANSI code page, e.g. cp1252, which cannot encode the
    banner, ✓/✗ marks or many track titles. The same happens on Linux with a
    C/POSIX locale. errors="replace" means output can never crash the CLI.
    """
    for stream in (sys.stdout, sys.stderr):
        encoding = (getattr(stream, "encoding", None) or "").lower().replace("-", "").replace("_", "")
        if encoding == "utf8" or not hasattr(stream, "reconfigure"):
            continue
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            pass


def _is_closed_pipe(exc: BaseException) -> bool:
    """True when stdout's reader went away (``grovegrab list | head``).

    POSIX raises BrokenPipeError. Windows raises OSError EINVAL instead, so
    there we also check that stdout itself can no longer be written.
    """
    if isinstance(exc, BrokenPipeError):
        return True
    if sys.platform != "win32" or not isinstance(exc, OSError) or exc.errno != errno.EINVAL:
        return False
    try:
        sys.stdout.flush()
    except OSError:
        return True
    return False


def _discard_stdout():
    """Point stdout at devnull so the interpreter's final flush stays quiet."""
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
    except (OSError, ValueError, AttributeError):
        pass


def main():
    _ensure_utf8_output()
    if os.getenv("GROVEGRAB_LOG_JSON") == "1":
        lifecycle = logging.getLogger("grovegrab.lifecycle")
        lifecycle.setLevel(logging.INFO)
        lifecycle.propagate = False
        if not lifecycle.handlers:
            lifecycle.addHandler(logging.StreamHandler())
    try:
        try:
            app()
        finally:
            # Surface a closed pipe here rather than at interpreter shutdown.
            sys.stdout.flush()
    except Exception as e:
        if not _is_closed_pipe(e):
            console.print(f"[red]Error:[/red] {e}")
            sys.exit(EXIT_FAILED)
        _discard_stdout()
        sys.exit(EXIT_FAILED)
    except KeyboardInterrupt:
        console.print("\n[yellow]Warning: Interrupted by user[/yellow]")
        sys.exit(EXIT_INTERRUPTED)


if __name__ == "__main__":
    main()
