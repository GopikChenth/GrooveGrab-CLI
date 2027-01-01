# Releasing GroveGrab CLI

Releases are automated by `.github/workflows/release.yml`. Nothing reaches PyPI or GitHub
Releases unless the version checks, the full CI suite (Windows, macOS, Linux × Python 3.11–3.14)
and the build all pass.

## One-time setup

1. **PyPI trusted publisher** (no API token needed): on
   [pypi.org → GroveGrabCLI → Settings → Publishing](https://pypi.org/manage/project/GroveGrabCLI/settings/publishing/),
   add a GitHub publisher with:
   - Owner: `GopikChenth`, Repository: `GrooveGrab-CLI`
   - Workflow: `release.yml`
   - Environment: `pypi`
2. **GitHub environment**: in the repository, Settings → Environments → New environment → `pypi`.
   Optionally add yourself as a required reviewer, so every PyPI upload waits for your approval.
3. You can now delete any old PyPI API token from your machine and `~/.pypirc`.

## Making a release

1. **Write the notes.** Under `## [Unreleased]` in `CHANGELOG.md`, list what changed.
2. **Set the version.**
   ```bash
   python scripts/release.py bump 1.0.8
   ```
   This updates `pyproject.toml`, `grovegrab/__init__.py`, the README badge, and turns
   `## [Unreleased]` into `## [1.0.8] - <today>`. It refuses a version that isn't newer.
3. **Commit and push to main.**
   ```bash
   git commit -am "Release v1.0.8"
   git push
   ```
4. **Start the release**, either:
   - GitHub → Actions → **Release** → Run workflow (branch `main`) → version `1.0.8`, or
   - push a tag: `git tag v1.0.8 && git push origin v1.0.8`
5. **Watch the run.** It finishes with the PyPI page and the GitHub Release linked in the summary.

Pre-releases work the same way: use `1.0.8rc1` (or `a1`, `b1`). They are marked as pre-release
on GitHub, and pip only installs them when asked (`pip install --pre GroveGrabCLI`).

## What the pipeline does

| Step | Checks or produces |
| --- | --- |
| Check | Tag, `pyproject.toml`, `__init__.py` and `CHANGELOG.md` agree; commit is on `main`; manual runs require an unused tag and all runs require an unpublished PyPI version |
| CI | The full `ci.yml`: lint, tests on every OS and Python version, dependency audit, build checks |
| Build and sign | Wheel and sdist, `twine check --strict`, clean-install test, signed build provenance |
| Publish to PyPI | Trusted publishing; PyPI stores its own signed attestations |
| GitHub Release | Notes from the changelog, the wheel, sdist and generated `SHA256SUMS.txt` attached |

## If something fails

- **Before "Publish to PyPI"**: nothing was published. Fix the problem, commit, and start again
  (delete the tag first if you pushed one: `git push --delete origin v1.0.8 && git tag -d v1.0.8`).
- **"Create GitHub Release" failed after PyPI succeeded**: use **Re-run failed jobs** on the run.
  Don't start a new release; PyPI never accepts the same version twice.
- **"Version must not be on PyPI yet"**: that version was already published. Bump to the next one.

## Testing the helper

```bash
python scripts/release.py check v1.0.8   # what the pipeline checks first
python scripts/release.py notes 1.0.8    # the release notes it will publish
python -m pytest tests/test_release_script.py
```
