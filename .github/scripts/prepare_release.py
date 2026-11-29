"""Tag the checked-out main commit with a matching Home Assistant version.

Version changes live in the tagged release commit. The workflow pushes only the
tag, so it never writes back to main or triggers a second release for a merge.
"""

import json
import os
from pathlib import Path
import re
import subprocess


MANIFEST = Path("custom_components/oelo_lights/manifest.json")
VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
BOT_NAME = "github-actions[bot]"
BOT_EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"


def git(*args):
    """Run git without a shell and stop on any failure."""
    return subprocess.run(
        ["git", *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def parse_version(value):
    match = VERSION.fullmatch(value)
    if match is None:
        raise ValueError(f"Expected a stable major.minor.patch version, got {value!r}")
    return tuple(map(int, match.groups()))


def prepare_release():
    if git("status", "--porcelain"):
        raise RuntimeError("Release preparation requires a clean checkout.")

    source = git("rev-parse", "HEAD")
    versions = {}
    sources = {}
    for tag in git("tag", "--list", "v*").splitlines():
        if VERSION.fullmatch(tag[1:]) is None:
            continue
        versions[tag] = parse_version(tag[1:])
        annotation = git("tag", "--list", tag, "--format=%(contents)")
        for line in annotation.splitlines():
            if line.startswith("Source-Commit: "):
                sources[tag] = line.removeprefix("Source-Commit: ")

    manifest = json.loads(MANIFEST.read_text())
    version = parse_version(manifest["version"])
    if versions:
        latest = max(versions, key=versions.get)
        latest_source = sources.get(latest)
        if latest_source:
            ancestry = subprocess.run(
                ["git", "merge-base", "--is-ancestor", latest_source, source],
                check=False,
            )
            if ancestry.returncode != 0:
                raise RuntimeError(
                    "The latest release is not an ancestor of this commit. "
                    "Refusing to release older or unrelated code."
                )
        major, minor, patch = versions[latest]
        version = max(version, (major, minor, patch + 1))

    # Recover only after checking that a newer source has not been released.
    for tag, tagged_source in sources.items():
        if tagged_source == source:
            return tag

    version_text = ".".join(map(str, version))
    tag = f"v{version_text}"
    git("switch", "--detach", source)
    if manifest["version"] != version_text:
        manifest["version"] = version_text
        MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n")
        git("add", str(MANIFEST))
        git(
            "-c", f"user.name={BOT_NAME}", "-c", f"user.email={BOT_EMAIL}",
            "commit", "-m", f"Release {tag}\n\nSource-Commit: {source}",
        )

    git(
        "-c", f"user.name={BOT_NAME}", "-c", f"user.email={BOT_EMAIL}",
        "tag", "-a", tag, "-m", f"Release {tag}\n\nSource-Commit: {source}",
    )
    return tag


if __name__ == "__main__":
    release_tag = prepare_release()
    print(f"Prepared {release_tag}")
    if output := os.environ.get("GITHUB_OUTPUT"):
        with open(output, "a") as stream:
            stream.write(f"tag={release_tag}\n")
