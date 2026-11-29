#!/usr/bin/env python3
"""Release helper for GroveGrab CLI.

    python scripts/release.py bump 1.0.8      Set the version everywhere and date the changelog
    python scripts/release.py check v1.0.8    Check tag, pyproject.toml, __init__.py and changelog agree
    python scripts/release.py notes 1.0.8     Print the release notes for a version

The release workflow (.github/workflows/release.yml) runs `check` and `notes`;
you only run `bump` yourself. See RELEASE.md for the whole process.
"""
from __future__ import annotations

import argparse
import datetime
import os
from pathlib import Path
import re
import sys
import tomllib

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "GroveGrabCLI"
VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:(a|b|rc)(\d+))?$")
UNRELEASED = "## [Unreleased]"


class ReleaseError(Exception):
    pass


# --------------------------------------------------------------------- versions

def parse_version(version: str) -> tuple:
    """Sort key for X.Y.Z with an optional aN / bN / rcN pre-release suffix."""
    match = VERSION_RE.match(version)
    if not match:
        raise ReleaseError(f"'{version}' is not a valid version. Use X.Y.Z, or X.Y.ZaN / bN / rcN for pre-releases.")
    major, minor, patch, pre, pre_num = match.groups()
    pre_rank = {"a": 0, "b": 1, "rc": 2, None: 3}[pre]
    return int(major), int(minor), int(patch), pre_rank, int(pre_num or 0)


def is_prerelease(version: str) -> bool:
    return parse_version(version)[3] < 3


# ------------------------------------------------------------------------ files

def _paths(root: Path) -> dict:
    return {
        "pyproject": root / "pyproject.toml",
        "init": root / "grovegrab" / "__init__.py",
        "changelog": root / "CHANGELOG.md",
        "readme": root / "README.md",
    }


def read_versions(root: Path) -> tuple[str, str]:
    paths = _paths(root)
    with open(paths["pyproject"], "rb") as f:
        project_version = tomllib.load(f)["project"]["version"]
    match = re.search(r'^__version__ = "([^"]+)"', paths["init"].read_text(encoding="utf-8"), re.M)
    if not match:
        raise ReleaseError("grovegrab/__init__.py has no __version__")
    return project_version, match.group(1)


def changelog_section(changelog: str, heading_version: str) -> str | None:
    """Body of '## [version]' up to the next '## [' heading, or None if missing."""
    pattern = re.compile(rf"^## \[{re.escape(heading_version)}\][^\n]*\n(.*?)(?=^## \[|\Z)", re.M | re.S)
    match = pattern.search(changelog)
    return match.group(1).strip() if match else None


# --------------------------------------------------------------------- commands

def bump(new_version: str, root: Path = ROOT, today: datetime.date | None = None) -> list[str]:
    """Set the new version in every file and turn '## [Unreleased]' into a dated section."""
    new_key = parse_version(new_version)
    current, init_version = read_versions(root)
    if current != init_version:
        raise ReleaseError(f"pyproject.toml ({current}) and __init__.py ({init_version}) disagree; fix that first.")
    if new_key <= parse_version(current):
        raise ReleaseError(f"New version {new_version} must be greater than the current {current}.")

    paths = _paths(root)
    changelog = paths["changelog"].read_text(encoding="utf-8")
    notes = changelog_section(changelog, "Unreleased")
    if not notes:
        raise ReleaseError(f"Add release notes under '{UNRELEASED}' in CHANGELOG.md first.")

    date = (today or datetime.date.today()).isoformat()
    changelog = changelog.replace(UNRELEASED, f"{UNRELEASED}\n\n## [{new_version}] - {date}", 1)
    paths["changelog"].write_text(changelog, encoding="utf-8")

    pyproject = paths["pyproject"].read_text(encoding="utf-8")
    pyproject = re.sub(r'^version = "[^"]+"', f'version = "{new_version}"', pyproject, count=1, flags=re.M)
    paths["pyproject"].write_text(pyproject, encoding="utf-8")

    init = paths["init"].read_text(encoding="utf-8")
    init = re.sub(r'^__version__ = "[^"]+"', f'__version__ = "{new_version}"', init, count=1, flags=re.M)
    paths["init"].write_text(init, encoding="utf-8")

    changed = ["pyproject.toml", "grovegrab/__init__.py", "CHANGELOG.md"]
    if paths["readme"].exists():
        readme = paths["readme"].read_text(encoding="utf-8")
        updated = re.sub(r"pypi-v[0-9][0-9a-z.]*-blue", f"pypi-v{new_version}-blue", readme)
        if updated != readme:
            paths["readme"].write_text(updated, encoding="utf-8")
            changed.append("README.md")
    return changed


def check(tag: str, root: Path = ROOT) -> dict:
    """Validate a release tag against the repository. Returns workflow outputs."""
    if not tag.startswith("v"):
        raise ReleaseError(f"Tag '{tag}' must look like v1.2.3.")
    version = tag[1:]
    parse_version(version)

    project_version, init_version = read_versions(root)
    problems = []
    if project_version != version:
        problems.append(f"pyproject.toml has version {project_version}")
    if init_version != version:
        problems.append(f"grovegrab/__init__.py has version {init_version}")
    changelog = _paths(root)["changelog"].read_text(encoding="utf-8")
    if not changelog_section(changelog, version):
        problems.append(f"CHANGELOG.md has no notes under '## [{version}]'")
    if problems:
        raise ReleaseError(
            f"Release {tag} doesn't match the repository: " + "; ".join(problems)
            + f". Run 'python scripts/release.py bump {version}', commit and push first."
        )
    return {"version": version, "tag": tag, "prerelease": str(is_prerelease(version)).lower()}


def notes(version: str, root: Path = ROOT, repository: str | None = None) -> str:
    """Release notes: the changelog section plus install and verify instructions."""
    changelog = _paths(root)["changelog"].read_text(encoding="utf-8")
    body = changelog_section(changelog, version)
    if not body:
        raise ReleaseError(f"CHANGELOG.md has no notes under '## [{version}]'.")
    footer = [
        "",
        "---",
        "",
        "**Install or upgrade**",
        "",
        "```bash",
        f"pip install -U {PACKAGE}=={version}",
        "grovegrab doctor",
        "```",
    ]
    if repository:
        footer += [
            "",
            "**Verify a download** (the files below are built and signed by GitHub Actions)",
            "",
            "```bash",
            f"gh attestation verify grovegrabcli-{version}-py3-none-any.whl --repo {repository}",
            "```",
        ]
    return body + "\n" + "\n".join(footer) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=ROOT, help=argparse.SUPPRESS)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("bump", help="set a new version and date the changelog").add_argument("version")
    sub.add_parser("check", help="check a release tag against the repository").add_argument("tag")
    notes_parser = sub.add_parser("notes", help="print release notes for a version")
    notes_parser.add_argument("version")
    notes_parser.add_argument("--repository", help="owner/repo, adds attestation verify instructions")
    args = parser.parse_args(argv)

    try:
        if args.command == "bump":
            changed = bump(args.version, args.root)
            print(f"Bumped to {args.version}: updated {', '.join(changed)}.")
            print("Next: review, then commit and push to main, e.g.")
            print(f'  git commit -am "Release v{args.version}" && git push')
            print("Then run the Release workflow on GitHub, or push the tag:")
            print(f"  git tag v{args.version} && git push origin v{args.version}")
        elif args.command == "check":
            for key, value in check(args.tag, args.root).items():
                print(f"{key}={value}")
        else:
            sys.stdout.write(notes(args.version, args.root, args.repository))
    except ReleaseError as e:
        # On GitHub Actions, "::error::" shows the message on the run's summary page.
        prefix = "::error::" if os.environ.get("GITHUB_ACTIONS") else "Error: "
        print(f"{prefix}{e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
