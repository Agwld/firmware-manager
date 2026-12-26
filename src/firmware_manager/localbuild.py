"""Where a flashed image came from, and what to call it.

Every flash stores a small provenance record (JSON in the history's `build` column):

* ``ci``      a CI build of a commit, picked from the list or recognised by its image hash
* ``local``   built on someone's laptop: base commit, branch, and if the tree had
              uncommitted changes, the exact diff so anyone can see what was on the car
* ``unknown`` a file with no repo next to it that matches no CI build (e.g. sent on
              WhatsApp); the file itself is saved to the shared repo, plus an optional note

A local build of a clean commit takes the CI build's name once CI has built that commit,
but only if the two images are byte-for-byte the same. If they differ it stays a local
build, marked untrackable. A build with uncommitted changes is always a local build.
"""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .image import FORMATS, hash_file

IMAGE_SUFFIXES = FORMATS
DIFF_LIMIT = 400_000   # characters of diff kept in the shared history


@dataclass
class LocalBuild:
    source: str = "local"   # ci / local / unknown
    commit: str = ""
    branch: str = ""
    dirty: bool = False     # uncommitted changes to tracked files when flashed
    image: str = ""         # image hash (image.py)
    diff: str = ""          # `git diff HEAD` when dirty
    untracked: list[str] = field(default_factory=list)
    note: str = ""

    @property
    def short(self) -> str:
        return self.commit[:7]

    @property
    def tag(self) -> str:
        """History tag at flash time: local:<sha7>, local:<sha7>+modified or local:unknown."""
        if self.commit:
            return f"local:{self.short}{'+modified' if self.dirty else ''}"
        return "local:unknown"

    def dumps(self) -> str:
        d = {k: v for k, v in asdict(self).items() if v not in ("", [], False)}
        return json.dumps(d, separators=(",", ":"))

    @staticmethod
    def loads(text: str) -> "LocalBuild | None":
        if not text:
            return None
        try:
            d = json.loads(text)
            if d.get("source") == "bootloader":   # a bootloader install, not an application build
                return None
            return LocalBuild(
                source=str(d.get("source", "local")), commit=str(d.get("commit", "")),
                branch=str(d.get("branch", "")), dirty=bool(d.get("dirty")), image=str(d.get("image", "")),
                diff=str(d.get("diff", "")), untracked=[str(x) for x in d.get("untracked", [])],
                note=str(d.get("note", "")),
            )
        except (ValueError, AttributeError, TypeError):
            return None

    def describe(self) -> str:
        """For the log: 'local build of a1b2c3d (main, uncommitted changes)'."""
        if not self.commit:
            return "a file of unknown source"
        extra = ", ".join(x for x in (self.branch, "uncommitted changes" if self.dirty else "") if x)
        return f"local build of {self.short}" + (f" ({extra})" if extra else "")


def find_image(path: Path) -> Path | None:
    """The image to flash: the file itself, or the newest firmware file anywhere in a build folder."""
    path = Path(path)
    if path.is_file():
        return path
    if path.is_dir():
        found = [p for p in path.rglob("*") if p.suffix.lower() in IMAGE_SUFFIXES and p.is_file()]
        return max(found, key=lambda p: p.stat().st_mtime) if found else None
    return None


BUILD_DIRS = ("build", "Build", "Debug", "Release", "out", "cmake-build-debug", "cmake-build-release")


def latest_build(workspace: str | Path | None) -> Path | None:
    """The newest firmware file a board's workspace has built (looks in its build folders only,
    so a vendored example .hex elsewhere in the repo is never picked)."""
    if not workspace:
        return None
    ws = Path(workspace)
    found = []
    for d in BUILD_DIRS:
        folder = ws / d
        if folder.is_dir():
            try:
                found += [p for p in folder.rglob("*") if p.suffix.lower() in IMAGE_SUFFIXES and p.is_file()]
            except OSError:
                continue
    if not found:
        return None
    newest = max(found, key=lambda p: p.stat().st_mtime)
    # make writes .elf and .srec together: program the .srec the bootloader takes as-is
    twin = newest.with_suffix(".srec")
    if newest.suffix.lower() != ".srec" and twin.exists() and abs(twin.stat().st_mtime - newest.stat().st_mtime) < 60:
        return twin
    return newest


def _git(cwd: Path, *args: str) -> str:
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    out = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=15,
                         creationflags=flags, encoding="utf-8", errors="replace")
    if out.returncode:
        raise RuntimeError(out.stderr.strip())
    return out.stdout


def git_info(image: Path) -> LocalBuild | None:
    """Base commit, branch and uncommitted changes of the repo the image was built in, or None."""
    folder = Path(image).resolve().parent
    try:
        commit = _git(folder, "rev-parse", "HEAD").strip()
        branch = _git(folder, "rev-parse", "--abbrev-ref", "HEAD").strip()
        status = _git(folder, "status", "--porcelain", "--untracked-files=no").strip()
        diff = _git(folder, "diff", "HEAD") if status else ""
        untracked = _git(folder, "ls-files", "--others", "--exclude-standard", "--full-name", ":/").split("\n") if status else []
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return None
    if len(diff) > DIFF_LIMIT:
        diff = diff[:DIFF_LIMIT] + "\n… diff cut short, it was too long to keep\n"
    return LocalBuild("local", commit, "" if branch == "HEAD" else branch, bool(status),
                      diff=diff, untracked=[u for u in untracked if u][:200])


def by_image(digest: str, releases) -> object | None:
    for rel in releases or []:
        if digest and digest in (getattr(rel, "hashes", {}) or {}).values():
            return rel
    return None


def owner_board(image: Path, digest: str, board, boards, releases: dict):
    """Another board this file clearly belongs to, or None: its git repo is that board's repo
    and not `board`'s, or its image is one of that board's GitHub builds and none of `board`'s."""
    from .handoff import repo_of

    found = repo_of(Path(image).parent)
    if found and found[1].lower() != (board.repo or "").lower():
        return next((b for b in boards if b.id != board.id and (b.repo or "").lower() == found[1].lower()), None)
    if found or by_image(digest, releases.get(board.id)):
        return None
    return next((b for b in boards if b.id != board.id and by_image(digest, releases.get(b.id))), None)


def inspect(image: Path, releases=None) -> LocalBuild:
    """Provenance of a file about to be flashed. A file with no repo is matched to a CI build
    by its image hash; with a repo it's a local build (resolved against CI later)."""
    digest = hash_file(image)
    build = git_info(image)
    if build:
        build.image = digest
        return build
    rel = by_image(digest, releases)
    if rel:
        return LocalBuild("ci", rel.commit, rel.branch, image=digest)
    return LocalBuild("unknown", image=digest)


def resolve(build: LocalBuild | None, releases) -> tuple[str, object | None]:
    """(state, release) for a recorded flash.

    state is one of: "ci" (it is that build/release), "modified" (uncommitted changes),
    "pending" (clean commit CI hasn't built yet), "untrackable" (CI built that commit but the
    image differs), "unknown" (no repo, no match), "" (no provenance recorded).
    """
    if not build:
        return "", None
    rels = releases or []
    if build.source == "ci":
        rel = next((r for r in rels if r.commit and r.commit == build.commit), None) or by_image(build.image, rels)
        return "ci", rel
    if build.source == "unknown":
        rel = by_image(build.image, rels)
        return ("ci", rel) if rel else ("unknown", None)
    if build.dirty or not build.commit:
        return "modified", None
    same = [r for r in rels if r.commit and (r.commit.startswith(build.commit) or build.commit.startswith(r.commit))]
    if not same:
        return "pending", None
    for r in same:
        if build.image and build.image in (r.hashes or {}).values():
            return "ci", r
    return "untrackable", None


LABELS = {
    "modified": "Local build",
    "pending": "Local build",
    "untrackable": "Untrackable build",
    "unknown": "Unknown source",
}


def explain(state: str, build: LocalBuild | None) -> str:
    """Hover text for a local / unknown flash."""
    if not build:
        return ""
    base = f"{build.short}" + (f" on {build.branch}" if build.branch else "")
    text = {
        "modified": f"Uncommitted changes on {base}. Double-click in History to view.",
        "pending": f"Built from {base}. Waiting for GitHub's build of this commit to compare.",
        "untrackable": f"Built from {base}. Differs from GitHub's build of this commit, "
                       "so it cannot be traced to source.",
        "unknown": "Source unknown. The file is stored in the shared history.",
    }.get(state, "")
    return text + (f"\nNote: {build.note}" if build.note else "")
