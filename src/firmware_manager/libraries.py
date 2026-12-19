"""Tools and libraries: shared repos that aren't boards (rtcan, can-defs, ...).

Kept as libraries.json, locally and in the shared state repo, like the board list.
"Used by" is worked out from each board repo's .gitmodules.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .config import user_data_dir

LIBRARIES_PATH = "libraries.json"

DEFAULTS = [
    {"id": "rtcan", "name": "rtcan", "repo": "sufst/rtcan", "description": "Real-time CAN service"},
    {"id": "can-defs", "name": "can-defs", "repo": "sufst/can-defs", "description": "CAN message definitions"},
]


@dataclass
class Library:
    id: str
    name: str
    repo: str
    description: str = ""


@dataclass
class Usage:
    """How one board uses one library (a git submodule)."""
    board_id: str
    path: str            # submodule path in the board repo
    pinned: str = ""     # commit the board repo points at
    behind: int | None = None  # commits behind the library's default branch, None = unknown


@dataclass
class LibraryInfo:
    latest_commit: str = ""
    latest_message: str = ""
    latest_date: str = ""
    used_by: list[Usage] = field(default_factory=list)


class LibraryStore:
    def __init__(self, path: Path | None = None):
        self.path = path or user_data_dir() / LIBRARIES_PATH
        self.libraries: list[Library] = []
        self.load()

    def load(self) -> None:
        try:
            self.loads(self.path.read_text(encoding="utf-8"))
        except OSError:
            self.libraries = [Library(**d) for d in DEFAULTS]

    def loads(self, text: str) -> None:
        data = json.loads(text)
        self.libraries = [Library(**{k: v for k, v in d.items() if k in Library.__dataclass_fields__})
                          for d in data.get("libraries", [])]

    def dumps(self) -> str:
        return json.dumps({"libraries": [asdict(x) for x in self.libraries]}, indent=2)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(self.dumps(), encoding="utf-8")

    def get(self, lib_id: str) -> Library | None:
        return next((x for x in self.libraries if x.id == lib_id), None)

    def upsert(self, lib: Library) -> Library:
        if not lib.id:
            lib.id = re.sub(r"[^a-z0-9_-]", "-", lib.name.lower()) or "library"
        self.libraries = [x for x in self.libraries if x.id != lib.id] + [lib]
        return lib

    def delete(self, lib_id: str) -> None:
        self.libraries = [x for x in self.libraries if x.id != lib_id]


def parse_gitmodules(text: str) -> list[tuple[str, str]]:
    """[(path, url)] from a .gitmodules file."""
    out, path = [], None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("[submodule"):
            path = None
        elif line.startswith("path"):
            path = line.split("=", 1)[1].strip()
        elif line.startswith("url") and path:
            out.append((path, line.split("=", 1)[1].strip()))
    return out


def repo_of_url(url: str) -> str:
    m = re.search(r"github\.com[/:]([^/]+/[^/]+?)(?:\.git)?/?$", url.strip())
    return m.group(1).lower() if m else ""


def fetch_info(gh, libraries: list[Library], boards) -> dict[str, LibraryInfo]:
    """Latest commit of each library and which boards use it. gh is a GitHubClient."""
    from .github import API

    s, t = gh.session, gh.timeout
    infos = {lib.id: LibraryInfo() for lib in libraries}
    by_repo = {lib.repo.lower(): lib for lib in libraries}
    for lib in libraries:
        r = s.get(f"{API}/repos/{lib.repo}/commits?per_page=1", timeout=t)
        if r.ok and r.json():
            c = r.json()[0]
            infos[lib.id].latest_commit = c["sha"]
            infos[lib.id].latest_message = c["commit"]["message"].splitlines()[0]
            infos[lib.id].latest_date = c["commit"]["committer"]["date"][:10]
    for b in boards:
        r = s.get(f"{API}/repos/{b.repo}/contents/.gitmodules", timeout=t)
        if not r.ok:
            continue
        import base64

        text = base64.b64decode(r.json().get("content", "")).decode("utf-8", "replace")
        for path, url in parse_gitmodules(text):
            lib = by_repo.get(repo_of_url(url))
            if not lib:
                continue
            u = Usage(b.id, path)
            pr = s.get(f"{API}/repos/{b.repo}/contents/{path}", timeout=t)
            if pr.ok and pr.json().get("type") == "submodule":
                u.pinned = pr.json().get("sha", "")
            latest = infos[lib.id].latest_commit
            if u.pinned and latest:
                cr = s.get(f"{API}/repos/{lib.repo}/compare/{u.pinned}...{latest}", timeout=t)
                if cr.ok:
                    u.behind = cr.json().get("ahead_by")
            infos[lib.id].used_by.append(u)
    return infos
