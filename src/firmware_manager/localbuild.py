"""Trackside local builds: work out which commit a locally built image came from.

When someone builds on their laptop and flashes the result, we record the git commit,
branch and whether the working tree had uncommitted changes. A build from a clean commit
is shown as that release once the commit is tagged; a modified build never is, because
nobody can prove which code it came from.
"""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

IMAGE_SUFFIXES = (".srec", ".s19", ".s37", ".mot")


@dataclass
class LocalBuild:
    commit: str = ""     # full sha, "" when not in a git repo
    branch: str = ""
    dirty: bool = False  # uncommitted changes to tracked files when flashed

    @property
    def short(self) -> str:
        return self.commit[:7]

    @property
    def tag(self) -> str:
        """History tag: local:<sha7> or local:<sha7>+modified."""
        return f"local:{self.short}{'+modified' if self.dirty else ''}"

    def dumps(self) -> str:
        return json.dumps(asdict(self), separators=(",", ":"))

    @staticmethod
    def loads(text: str) -> "LocalBuild | None":
        if not text:
            return None
        try:
            d = json.loads(text)
            return LocalBuild(str(d.get("commit", "")), str(d.get("branch", "")), bool(d.get("dirty")))
        except (ValueError, AttributeError):
            return None

    def describe(self) -> str:
        """'local build a1b2c3d (main, modified)'."""
        extra = ", ".join(x for x in (self.branch, "modified" if self.dirty else "") if x)
        return f"local build {self.short}" + (f" ({extra})" if extra else "")


def find_image(path: Path) -> Path | None:
    """The image to flash: the file itself, or the newest S-record anywhere in a build folder."""
    path = Path(path)
    if path.is_file():
        return path
    if path.is_dir():
        found = [p for p in path.rglob("*") if p.suffix.lower() in IMAGE_SUFFIXES and p.is_file()]
        return max(found, key=lambda p: p.stat().st_mtime) if found else None
    return None


def _git(cwd: Path, *args: str) -> str:
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    out = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=10,
                         creationflags=flags)
    if out.returncode:
        raise RuntimeError(out.stderr.strip())
    return out.stdout.strip()


def git_info(image: Path) -> LocalBuild | None:
    """Commit, branch and modified state of the repo the image was built in, or None."""
    folder = Path(image).resolve().parent
    try:
        commit = _git(folder, "rev-parse", "HEAD")
        branch = _git(folder, "rev-parse", "--abbrev-ref", "HEAD")
        dirty = bool(_git(folder, "status", "--porcelain", "--untracked-files=no"))
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return None
    return LocalBuild(commit, "" if branch == "HEAD" else branch, dirty)


def promotes_to(build: LocalBuild | None, releases) -> object | None:
    """The release whose tag points at this build's commit; never for a modified build."""
    if not build or build.dirty or not build.commit or not releases:
        return None
    for rel in releases:
        c = getattr(rel, "commit", "")
        if c and (c.startswith(build.commit) or build.commit.startswith(c)):
            return rel
    return None


def display_tag(tag: str, build_json: str = "") -> str:
    """How a recorded tag reads in the UI: 'v1.2.0', 'local build a1b2c3d (modified)', 'file x.srec'."""
    if not tag.startswith("local:"):
        return tag
    build = LocalBuild.loads(build_json)
    if build and build.commit:
        return f"local build {build.short}" + (" (modified)" if build.dirty else "")
    return "file " + tag[len("local:"):]


def flashed_locally_note(tag: str, build_json: str) -> str:
    """' · built locally from a1b2c3d' when a local build was promoted to a release."""
    build = LocalBuild.loads(build_json)
    if build and build.commit and not tag.startswith("local:"):
        return f" · built locally from {build.short}"
    return ""
