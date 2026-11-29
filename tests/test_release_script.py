import datetime
import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("release_script", ROOT / "scripts" / "release.py")
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)

CHANGELOG = """# Changelog

## [Unreleased]

### Fixed
- Something important.

## [1.0.7] - 2026-11-22

### Fixed
- Older fix.

## [1.0.6] - 2025-11-29
- Ancient.
"""


class ReleaseScriptTestCase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        (self.root / "grovegrab").mkdir()
        (self.root / "pyproject.toml").write_text('[project]\nname = "GroveGrabCLI"\nversion = "1.0.7"\n')
        (self.root / "grovegrab" / "__init__.py").write_text('__version__ = "1.0.7"\n__author__ = "x"\n')
        (self.root / "CHANGELOG.md").write_text(CHANGELOG)
        (self.root / "README.md").write_text("[![PyPI](https://img.shields.io/badge/pypi-v1.0.7-blue.svg)]\n")

    def tearDown(self):
        self.temp_dir.cleanup()

    def read(self, name):
        return (self.root / name).read_text()


class TestVersions(ReleaseScriptTestCase):
    def test_ordering(self):
        order = ["1.0.7", "1.0.8a1", "1.0.8b2", "1.0.8rc1", "1.0.8", "1.1.0", "2.0.0"]
        self.assertEqual(sorted(order, key=release.parse_version), order)

    def test_invalid_versions(self):
        for bad in ("1.0", "v1.0.8", "1.0.8-beta", "1.0.8.post1", ""):
            with self.assertRaises(release.ReleaseError):
                release.parse_version(bad)

    def test_prerelease(self):
        self.assertTrue(release.is_prerelease("1.0.8rc1"))
        self.assertFalse(release.is_prerelease("1.0.8"))


class TestBump(ReleaseScriptTestCase):
    def test_bump_updates_every_file(self):
        changed = release.bump("1.0.8", self.root, today=datetime.date(2026, 12, 1))
        self.assertEqual(changed, ["pyproject.toml", "grovegrab/__init__.py", "CHANGELOG.md", "README.md"])
        self.assertIn('version = "1.0.8"', self.read("pyproject.toml"))
        self.assertIn('__version__ = "1.0.8"', self.read("grovegrab/__init__.py"))
        self.assertIn("pypi-v1.0.8-blue", self.read("README.md"))
        changelog = self.read("CHANGELOG.md")
        self.assertIn("## [Unreleased]\n\n## [1.0.8] - 2026-12-01\n\n### Fixed\n- Something important.", changelog)
        self.assertEqual(release.changelog_section(changelog, "Unreleased"), "")
        # The result passes the release check straight away.
        self.assertEqual(release.check("v1.0.8", self.root)["version"], "1.0.8")

    def test_bump_refuses_older_or_same_version(self):
        for version in ("1.0.7", "1.0.6", "1.0.7rc1"):
            with self.assertRaises(release.ReleaseError):
                release.bump(version, self.root)

    def test_bump_needs_unreleased_notes(self):
        (self.root / "CHANGELOG.md").write_text("# Changelog\n\n## [Unreleased]\n\n## [1.0.7] - x\n- a\n")
        with self.assertRaisesRegex(release.ReleaseError, "Add release notes"):
            release.bump("1.0.8", self.root)
        self.assertIn('version = "1.0.7"', self.read("pyproject.toml"))

    def test_bump_refuses_mismatched_files(self):
        (self.root / "grovegrab" / "__init__.py").write_text('__version__ = "1.0.5"\n')
        with self.assertRaisesRegex(release.ReleaseError, "disagree"):
            release.bump("1.0.8", self.root)


class TestCheck(ReleaseScriptTestCase):
    def test_matching_release(self):
        self.assertEqual(release.check("v1.0.7", self.root),
                         {"version": "1.0.7", "tag": "v1.0.7", "prerelease": "false"})

    def test_mismatch_lists_every_problem(self):
        with self.assertRaises(release.ReleaseError) as ctx:
            release.check("v1.0.9", self.root)
        message = str(ctx.exception)
        self.assertIn("pyproject.toml has version 1.0.7", message)
        self.assertIn("__init__.py has version 1.0.7", message)
        self.assertIn("no notes under '## [1.0.9]'", message)
        self.assertIn("bump 1.0.9", message)

    def test_bad_tags(self):
        for tag in ("1.0.7", "release-1.0.7", "v1.0"):
            with self.assertRaises(release.ReleaseError):
                release.check(tag, self.root)

    def test_prerelease_output(self):
        release.bump("1.0.8rc1", self.root)
        self.assertEqual(release.check("v1.0.8rc1", self.root)["prerelease"], "true")


class TestNotes(ReleaseScriptTestCase):
    def test_notes_contain_only_that_section(self):
        text = release.notes("1.0.7", self.root, repository="owner/repo")
        self.assertIn("- Older fix.", text)
        self.assertNotIn("Something important", text)
        self.assertNotIn("Ancient", text)
        self.assertIn("pip install -U GroveGrabCLI==1.0.7", text)
        self.assertIn("gh attestation verify grovegrabcli-1.0.7-py3-none-any.whl --repo owner/repo", text)

    def test_missing_version(self):
        with self.assertRaises(release.ReleaseError):
            release.notes("9.9.9", self.root)


class TestCommandLine(ReleaseScriptTestCase):
    def test_exit_codes_and_output(self):
        import contextlib
        import io

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(release.main(["--root", str(self.root), "check", "v1.0.7"]), 0)
        self.assertEqual(out.getvalue(), "version=1.0.7\ntag=v1.0.7\nprerelease=false\n")

        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(release.main(["--root", str(self.root), "check", "v2.0.0"]), 1)
        self.assertIn("pyproject.toml has version 1.0.7", err.getvalue())


class TestRealRepository(unittest.TestCase):
    """The repository itself must always be releasable at its current version."""

    def test_current_version_passes_check(self):
        project_version, init_version = release.read_versions(ROOT)
        self.assertEqual(project_version, init_version)
        release.check(f"v{project_version}", ROOT)
        release.notes(project_version, ROOT)


if __name__ == "__main__":
    unittest.main()
