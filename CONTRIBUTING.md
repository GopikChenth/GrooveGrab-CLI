# Contributing to GroveGrab

Use Python 3.11–3.14. Create a clean virtual environment and activate it before installing the development dependencies.

```sh
python -m venv .venv
# Windows PowerShell
.\.venv\Scripts\Activate.ps1
# macOS or Linux
# source .venv/bin/activate

python -m pip install -c constraints.txt -e ".[dev]"
python -m pip check
ruff check .
python -m mypy
python -m pytest --cov
```

The ordinary suite uses no live Spotify downloads. Add regression tests for observable behavior, including exit codes and persisted state. Check the 85% coverage threshold. For task changes run `python -m pytest -s tests/test_stress.py` to compare event throughput on the same machine. The test checks the final state of four simultaneous playlists without a timing threshold.

## Live smoke test

Configure Spotify with `grovegrab auth` and install FFmpeg. Set `GROVEGRAB_TEST_URL` to a Spotify track you have permission to download, or a playlist whose first available track you can download. Run `python -m pytest tests/test_live.py` and unset the variable afterwards. This downloads one MP3 and checks that FFmpeg can decode it. Pytest may retain its temporary output between runs. Keep credentials out of commits and test reports.

## Dependency changes

Edit runtime dependency ranges in both `pyproject.toml` and `requirements.txt`. Refresh the tested versions with the following command and review the diff.

```sh
uv pip compile pyproject.toml --extra dev --universal --upgrade --output-file constraints.txt
```

CI uses constraints for development and build tools. The wheel installation and audit jobs resolve public dependencies independently to catch upstream changes. Run `pip-audit` before a release. See [the release guide](RELEASE.md) for publishing and [the security policy](SECURITY.md) for private reports.
