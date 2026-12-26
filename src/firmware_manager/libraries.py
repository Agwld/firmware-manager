"""Tools and libraries: shared repos that aren't boards (rtcan, can-defs, ...).

Kept as libraries.json, locally and in the shared state repo, like the board list.
"Used by" is worked out from each board repo's .gitmodules, at the commit that is on the car
(else the board's newest build, else its default branch), so it matches what is actually running.

For a library with DBC files (can-defs), the app also compares the DBCs each board was built
with, message by message, and checks that the generated code is newer than the DBC.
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
    ahead: int = 0       # commits not on the default branch (pinned to an unmerged branch)
    where: str = ""      # which board commit was read: "on the car", "newest build" or ""


@dataclass
class Mismatch:
    """Two boards built with different DBCs: the messages that would decode differently."""
    boards: tuple[list[str], list[str]]   # board ids on one DBC, board ids on the other
    messages: list[str]   # "Wheel_RPM (CAN-S): signals differ", "VCU_Launch_Ctrl (CAN-S): only in VCU"


@dataclass
class LibraryInfo:
    latest_commit: str = ""
    latest_message: str = ""
    latest_date: str = ""
    used_by: list[Usage] = field(default_factory=list)
    mismatches: list[Mismatch] = field(default_factory=list)
    stale_generated: bool = False   # DBC changed after the generated code (out/) was last made


@dataclass
class Scan:
    infos: dict[str, LibraryInfo] = field(default_factory=dict)
    # submodules found in board repos that aren't listed: repo -> board ids
    unlisted: dict[str, list[str]] = field(default_factory=dict)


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


_SG = re.compile(r"^\s*SG_\s+(\S+)\s*(\S*)\s*:\s*(\d+)\|(\d+)@([01])([+-])\s*\(([^,]+),([^)]+)\)")


def parse_dbc(text: str) -> dict[str, tuple]:
    """{message name: (id, length, {signal: layout})}. The layout is what decoding depends on
    (start bit, length, byte order, sign, factor, offset, multiplexing), not units or ranges."""
    msgs: dict[str, tuple] = {}
    cur = None
    for line in text.splitlines():
        if line.startswith("BO_ "):
            parts = line.split()
            if len(parts) >= 4:
                cur = parts[2].rstrip(":")
                msgs[cur] = (int(parts[1]), int(parts[3]), {})
            continue
        m = _SG.match(line)
        if m and cur:
            name, mux, start, length, order, sign, factor, offset = m.groups()
            msgs[cur][2][name] = (mux, int(start), int(length), order, sign, float(factor), float(offset))
        elif not line.strip():
            cur = None
    msgs.pop("VECTOR__INDEPENDENT_SIG_MSG", None)
    return msgs


def dbc_diff(a: dict, b: dict, a_name: str, b_name: str) -> list[str]:
    """Messages that two parsed DBCs would encode or decode differently."""
    out = []
    for name in sorted(set(a) | set(b)):
        if name not in b:
            out.append(f"{name}: only in {a_name}")
        elif name not in a:
            out.append(f"{name}: only in {b_name}")
        elif a[name][0] != b[name][0]:
            out.append(f"{name}: different ID")
        elif a[name][1] != b[name][1]:
            out.append(f"{name}: different length")
        elif a[name][2] != b[name][2]:
            sa, sb = a[name][2], b[name][2]
            changed = sorted(n for n in set(sa) | set(sb) if sa.get(n) != sb.get(n))
            out.append(f"{name}: {', '.join(changed[:4])}{'…' if len(changed) > 4 else ''} differ")
    return out


def _board_name(boards, board_id: str) -> str:
    return next((b.name for b in boards if b.id == board_id), board_id)


def fetch_dbcs(gh, repo: str, commit: str) -> dict[str, dict]:
    """{bus label: parsed DBC} for the dbc/ folder of a library at a commit (top level only, so
    manufacturer DBCs in subfolders are left out). Empty if there is no dbc/ folder."""
    from .github import API

    s, t = gh.session, gh.timeout
    r = s.get(f"{API}/repos/{repo}/contents/dbc?ref={commit}", timeout=t)
    if not r.ok or not isinstance(r.json(), list):
        return {}
    out = {}
    for f in r.json():
        if f.get("type") == "file" and f["name"].lower().endswith(".dbc"):
            raw = s.get(f"{API}/repos/{repo}/contents/{f['path']}?ref={commit}",
                        headers={"Accept": "application/vnd.github.raw"}, timeout=t)
            if raw.ok:
                out[f["name"][:-4]] = parse_dbc(raw.text)
    return out


def _stale_generated(gh, repo: str) -> bool:
    """Whether dbc/ changed after out/ on the default branch (generated code not remade)."""
    from .github import API

    s, t = gh.session, gh.timeout
    when = {}
    for folder in ("dbc", "out"):
        r = s.get(f"{API}/repos/{repo}/commits?path={folder}&per_page=1", timeout=t)
        if not r.ok or not r.json():
            return False
        when[folder] = r.json()[0]["commit"]["committer"]["date"]
    return when["dbc"] > when["out"]


def fetch_info(gh, libraries: list[Library], boards, refs: dict | None = None) -> Scan:
    """Latest commit of each library, which boards use it and at which commit, and for DBC
    libraries, where boards disagree. refs: board id -> (commit, label) to read each board
    repo at (see AppState.library_refs); missing = its default branch. gh is a GitHubClient."""
    import base64

    from .github import API

    s, t = gh.session, gh.timeout
    refs = refs or {}
    scan = Scan({lib.id: LibraryInfo() for lib in libraries})
    infos = scan.infos
    by_repo = {lib.repo.lower(): lib for lib in libraries}
    board_repos = {b.repo.lower() for b in boards}
    for lib in libraries:
        r = s.get(f"{API}/repos/{lib.repo}/commits?per_page=1", timeout=t)
        if r.ok and r.json():
            c = r.json()[0]
            infos[lib.id].latest_commit = c["sha"]
            infos[lib.id].latest_message = c["commit"]["message"].splitlines()[0]
            infos[lib.id].latest_date = c["commit"]["committer"]["date"][:10]
    for b in boards:
        ref, where = refs.get(b.id, ("", ""))
        q = f"?ref={ref}" if ref else ""
        r = s.get(f"{API}/repos/{b.repo}/contents/.gitmodules{q}", timeout=t)
        if not r.ok:
            continue
        text = base64.b64decode(r.json().get("content", "")).decode("utf-8", "replace")
        for path, url in parse_gitmodules(text):
            repo = repo_of_url(url)
            lib = by_repo.get(repo)
            if not lib:
                if repo and repo not in board_repos:
                    scan.unlisted.setdefault(repo, []).append(b.id)
                continue
            u = Usage(b.id, path, where=where)
            pr = s.get(f"{API}/repos/{b.repo}/contents/{path}{q}", timeout=t)
            if pr.ok and pr.json().get("type") == "submodule":
                u.pinned = pr.json().get("sha", "")
            latest = infos[lib.id].latest_commit
            if u.pinned and latest:
                cr = s.get(f"{API}/repos/{lib.repo}/compare/{u.pinned}...{latest}", timeout=t)
                if cr.ok:
                    u.behind = cr.json().get("ahead_by")
                    u.ahead = cr.json().get("behind_by", 0) or 0
            infos[lib.id].used_by.append(u)
    for lib in libraries:
        info = infos[lib.id]
        pins = sorted({u.pinned for u in info.used_by if u.pinned})
        if not pins:
            continue
        dbcs = {p: fetch_dbcs(gh, lib.repo, p) for p in pins}
        if not any(dbcs.values()):
            continue   # not a DBC library
        info.stale_generated = _stale_generated(gh, lib.repo)
        on = {}   # pin -> boards using it
        for u in info.used_by:
            if u.pinned:
                on.setdefault(u.pinned, []).append(u.board_id)
        users = [(p, on[p]) for p in pins]
        for i, (pa, ba) in enumerate(users):
            for pb, bb in users[i + 1:]:
                na = " and ".join(_board_name(boards, x) for x in ba)
                nb = " and ".join(_board_name(boards, x) for x in bb)
                diffs = []
                for bus in sorted(set(dbcs[pa]) | set(dbcs[pb])):
                    for d in dbc_diff(dbcs[pa].get(bus, {}), dbcs[pb].get(bus, {}), na, nb):
                        name, rest = d.split(": ", 1)
                        diffs.append(f"{name} ({bus}): {rest}")
                if diffs:
                    info.mismatches.append(Mismatch((ba, bb), diffs))
    return scan
