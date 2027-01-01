# Changelog

All notable changes to GroveGrab CLI will be documented in this file.
Add notes for the next release under "Unreleased"; `python scripts/release.py bump X.Y.Z` dates them.

## [Unreleased]

### Added
- Automated release checks, trusted publishing, dependency updates and pinned development constraints.
- Optional JSON lifecycle events with `GROVEGRAB_LOG_JSON=1`, an opt-in live audio test and a parallel playlist benchmark.

### Changed
- Workers check saved task state before starting. Late writes from a cancelled download cannot replace a newer retry.
- Retries preserve the original audio format and quality. Spotify Premium access errors now report a failure even when spotDL exits successfully.

### Fixed
- **Windows: crash when output is redirected or piped** (`grovegrab doctor > report.txt`, CI logs, Git Bash): output is now always UTF-8, so `✓`/`✗`, the banner and non-English titles can't raise `UnicodeEncodeError`.
- **Windows: a download's final status could be lost** when another program (`grovegrab logs -f`, antivirus, backup tools) had the task file open. Saves now retry briefly instead of failing.
- `grovegrab list | head` and similar pipes exit quietly instead of printing a traceback.
- More Windows-reserved folder names are handled (`CONIN$`, `CONOUT$`, `COM¹`–`COM³`, `LPT¹`–`LPT³`, `CON .mp3`).
- The last line of spotdl output is no longer dropped when it doesn't end with a newline.

### Changed
- spotdl output is read in chunks instead of one byte per system call.

### Added
- GitHub Actions CI: lint, tests on Windows, macOS and Linux × Python 3.11–3.14, dependency audit, package build checks, and a clean-install smoke test on every OS.

## [1.0.7] - 2026-11-22

### Fixed
- **Downloads failed on fresh installs**: spotdl 3.9.6 imports `pkg_resources`, which current setuptools no longer ships. Moved to spotdl 4.6+ (requires Python 3.11+).
- **`--bitrate` rejected by spotdl**: command rebuilt for the spotdl 4.x CLI and output format.
- `--detach` and `retry` exited before anything downloaded; both now run in the foreground with live progress.
- `cancel` from another terminal now stops the spotdl process and is recorded as cancelled.
- Tasks interrupted by Ctrl+C, a crash or a closed terminal no longer stay "running" forever.
- Completion count no longer reports failed tracks as downloaded.
- `dl`, `retry` and `batch` return exit code 1 when a download or any track fails.
- Task files are written atomically, and stored logs are capped at 1,000 lines.
- Song titles, playlist names and errors containing `[...]` no longer get mangled or crash the progress screen.

### Security
- `config.json` (holds the Client Secret) is written with owner-only permissions.
- Spotify access tokens are kept in memory instead of a `.cache` file in the current folder.
- URLs must be real Spotify links and are passed to spotdl after `--`, so they can't inject options.
- Playlist/album names are sanitized before becoming folder names and can't escape the download folder.
- spotdl is started as `python -m spotdl`, never by searching PATH or the current folder.

### Changed
- Task and track states are explicit state machines (`grovegrab/states.py`).
- New `queued` state: `batch` shows every URL in `grovegrab list` from the start.
- `retry` also works on cancelled tasks and on finished tasks with failed tracks.
- New `list --json` output, and `GROVEGRAB_CLIENT_ID` / `GROVEGRAB_CLIENT_SECRET` environment variables.
- `--watch`, `--detach` and `auth --no-interactive` are deprecated (still accepted).
- Live progress stays compact on big playlists: at most 6 active tracks are shown, and finished tracks are listed above.

### Added
- `grovegrab doctor` (and `doctor --json`): checks Python, spotDL, FFmpeg, credentials, config permissions,
  download folder, network and Spotify login, with a fix for each problem.
- GitHub Actions: tests on Windows, macOS and Linux with Python 3.11–3.14, lint, dependency audit,
  build checks, and PyPI publishing via trusted publishing. Dependabot keeps dependencies current.
- `SECURITY.md` with private vulnerability reporting.
- Release pipeline: one click (or a tag) runs the full test suite, builds and signs the package, publishes
  to PyPI and creates a GitHub Release with notes and checksums. `scripts/release.py bump` prepares versions.

## [1.0.6] - 2025-11-29

### Fixed
- **CRITICAL: Fixed SpotDL command structure** - Removed incorrect "download" subcommand that was causing "unrecognized arguments" errors
- **Fixed path template syntax** - Changed `{output-ext}` to `{ext}` for compatibility with SpotDL 3.9.6
- **Fixed download verification** - Added proper null checks and file verification after download completes
- Downloads now work correctly with SpotDL 3.9.6+ syntax

### Changed
- Simplified SpotDL command building to use `spotdl [url] [options]` format
- Uses YouTube Music by default (more reliable than direct YouTube)
- Better error handling for missing download paths
- Added success verification with actual file count

## [1.0.5] - 2025-11-21

### Added
- **New ASCII banner** with "GROVEGRAB" text and tagline "Your music — no limits, no loading"
- **First-run experience** - interactive setup prompt on first use
- Welcome message with quick setup guide
- Option to run setup wizard immediately or later

### Changed
- Improved banner gradient colors (cyan to magenta)
- Better onboarding flow for new users
- More user-friendly error messages

## [1.0.4] - 2025-11-21

### Added
- Comprehensive Android/Termux installation guide in README
- Platform-specific tips during auth setup wizard for Android users
- Detailed instructions for changing download directory
- SD card path detection guide for Android

### Changed
- Improved setup wizard with Android-specific path suggestions
- Enhanced documentation with three methods to change download directory

## [1.0.3] - 2025-11-21

### Added
- **Android/Termux support** - Automatic platform detection for default download paths
- Platform-specific defaults: `/storage/emulated/0/Music/GroveGrab` for Android, `~/Music/GroveGrab` for Windows/Mac/Linux

### Changed
- Improved default path logic to automatically detect Termux environment

## [1.0.2] - 2025-11-21

### Changed
- **Improved error message** when Spotify credentials are not configured
- Added clearer setup instructions in error output
- Updated README with prominent first-time setup warning
- Added troubleshooting section for common "No client_id" error
- Better documentation about where config files are stored

### Fixed
- Users now get clear guidance when trying to download without credentials

## [1.0.1] - 2025-11-21

### Added
- Initial PyPI release
- Support for downloading tracks, playlists, albums, and artists
- Interactive auth setup wizard
- Real-time progress tracking
- Task management (list, cancel, retry)
- Batch downloads
- Beautiful ASCII art banner
- Comprehensive documentation

## [1.0.0] - 2025-11-21

### Added
- Initial release
- Core download functionality
- Configuration management
- CLI interface with Typer
