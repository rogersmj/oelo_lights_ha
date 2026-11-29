"""Exercise release preparation against disposable Git repositories."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / ".github/scripts/prepare_release.py"
MANIFEST = Path("custom_components/oelo_lights/manifest.json")


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name) / "repo"
        self.repo.mkdir()
        self.output = Path(self.temp.name) / "output"
        self.git("init", "-b", "main")
        self.git("config", "user.name", "Release test")
        self.git("config", "user.email", "test@example.com")
        manifest = self.repo / MANIFEST
        manifest.parent.mkdir(parents=True)
        manifest.write_text(json.dumps({"domain": "oelo_lights", "version": "2.0.2"}))
        self.commit("Initial integration")

    def git(self, *args):
        return subprocess.run(
            ["git", *args], cwd=self.repo, check=True, capture_output=True, text=True
        ).stdout.strip()

    def commit(self, message):
        self.git("add", ".")
        self.git("commit", "-m", message)
        return self.git("rev-parse", "HEAD")

    def merge_change(self, version=None):
        self.git("switch", "main")
        if version:
            manifest = json.loads((self.repo / MANIFEST).read_text())
            manifest["version"] = version
            (self.repo / MANIFEST).write_text(json.dumps(manifest))
        changes = self.repo / "changes.txt"
        changes.write_text(changes.read_text() + "change\n" if changes.exists() else "change\n")
        return self.commit("Merge a change")

    def prepare(self, *, succeeds=True):
        self.output.write_text("")
        result = subprocess.run(
            [sys.executable, str(SCRIPT)],
            cwd=self.repo,
            env={**os.environ, "GITHUB_OUTPUT": str(self.output)},
            capture_output=True,
            text=True,
        )
        if not succeeds:
            self.assertNotEqual(result.returncode, 0)
            return result
        self.assertEqual(result.returncode, 0, result.stderr)
        return self.output.read_text().strip().removeprefix("tag=")

    def version_at(self, ref):
        return json.loads(self.git("show", f"{ref}:{MANIFEST}"))["version"]

    def test_first_release_uses_manifest_and_records_source(self):
        source = self.git("rev-parse", "HEAD")
        self.assertEqual(self.prepare(), "v2.0.2")
        self.assertEqual(self.version_at("v2.0.2"), "2.0.2")
        self.assertEqual(self.git("rev-parse", "v2.0.2^{commit}"), source)
        self.assertIn(source, self.git("tag", "-l", "v2.0.2", "--format=%(contents)"))

    def test_each_merge_gets_patch_bump_with_its_own_code(self):
        self.prepare()
        for expected in ("2.0.3", "2.0.4"):
            source = self.merge_change()
            self.assertEqual(self.prepare(), f"v{expected}")
            self.assertEqual(self.version_at(f"v{expected}"), expected)
            self.assertEqual(self.git("rev-parse", f"v{expected}^"), source)
            self.assertEqual(
                self.git("show", f"v{expected}:changes.txt"),
                self.git("show", f"{source}:changes.txt"),
            )
            self.assertEqual(self.git("rev-parse", "main"), source)
            self.assertEqual(self.version_at("main"), "2.0.2")

    def test_rerun_reuses_tag_without_an_extra_bump(self):
        self.prepare()
        source = self.merge_change()
        self.prepare()
        release_commit = self.git("rev-parse", "v2.0.3^{commit}")
        self.git("switch", "--detach", source)
        self.assertEqual(self.prepare(), "v2.0.3")
        self.assertEqual(self.git("tag", "--list"), "v2.0.2\nv2.0.3")
        self.assertEqual(self.git("rev-parse", "v2.0.3^{commit}"), release_commit)

    def test_remote_tags_allow_recovery_on_a_fresh_runner(self):
        self.prepare()
        self.merge_change()
        self.prepare()
        remote = Path(self.temp.name) / "remote.git"
        self.git("init", "--bare", str(remote))
        self.git("remote", "add", "origin", str(remote))
        self.git("push", "origin", "main", "--tags")
        clone = Path(self.temp.name) / "clone"
        self.git("clone", "--branch", "main", str(remote), str(clone))
        self.repo = clone
        self.assertEqual(self.prepare(), "v2.0.3")
        self.assertEqual(self.version_at("v2.0.3"), "2.0.3")

    def test_explicit_minor_or_major_version_is_respected(self):
        self.prepare()
        self.merge_change(version="3.0.0")
        self.assertEqual(self.prepare(), "v3.0.0")
        self.assertEqual(self.version_at("v3.0.0"), "3.0.0")

    def test_compares_versions_numerically_and_ignores_prereleases(self):
        self.git("tag", "v2.0.9")
        self.git("tag", "v2.0.10")
        self.git("tag", "v4.0.0-beta.1")
        self.assertEqual(self.prepare(), "v2.0.11")
        self.assertEqual(self.version_at("v2.0.11"), "2.0.11")

    def test_old_run_cannot_publish_older_code_as_a_new_release(self):
        old_source = self.git("rev-parse", "HEAD")
        self.merge_change()
        self.prepare()
        self.git("switch", "--detach", old_source)
        result = self.prepare(succeeds=False)
        self.assertIn("Refusing to release older", result.stderr)
        self.assertEqual(self.git("tag", "--list"), "v2.0.2")

    def test_old_tag_cannot_be_republished_as_latest_after_a_newer_release(self):
        old_source = self.git("rev-parse", "HEAD")
        self.prepare()
        self.merge_change()
        self.prepare()
        self.git("switch", "--detach", old_source)
        result = self.prepare(succeeds=False)
        self.assertIn("Refusing to release older", result.stderr)
        self.assertEqual(self.git("tag", "--list"), "v2.0.2\nv2.0.3")

    def test_dirty_checkout_is_rejected_without_a_tag(self):
        (self.repo / "uncommitted.txt").write_text("work in progress")
        result = self.prepare(succeeds=False)
        self.assertIn("clean checkout", result.stderr)
        self.assertEqual(self.git("tag", "--list"), "")

    def test_invalid_manifest_version_is_rejected_without_a_tag(self):
        self.merge_change(version="not-a-version")
        result = self.prepare(succeeds=False)
        self.assertIn("major.minor.patch", result.stderr)
        self.assertEqual(self.git("tag", "--list"), "")


if __name__ == "__main__":
    unittest.main()
