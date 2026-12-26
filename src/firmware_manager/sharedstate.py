"""Share boards, packages and flash history between every PC through a GitHub repo.

Layout of the state repo (a dedicated private repo, e.g. Agwld/sufst-car-state):

    boards.yaml                              board list (same format as the built-in file)
    packages.json                            firmware packages and which one is active
    flashes/2026/12/<uid>__<board>.json      one file per flash attempt, never edited

Flash records are new files, so two people flashing at the same time can never conflict.
boards.yaml and packages.json are written with the blob sha we last saw; if someone else
changed them in the meantime GitHub refuses the write and we pull their version first.

Everything goes through the REST contents/trees API, so no git install is needed.
Offline, flashes stay queued in the local database and upload on the next sync.
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from pathlib import Path

import requests

from .config import user_data_dir
from .github import API
from .history import FlashRecord, History

BOARDS_PATH = "boards.yaml"
PACKAGES_PATH = "packages.json"
OLD_PACKAGES_PATH = "suites.json"   # its name before packages were renamed from "suites"
LIBRARIES_PATH = "libraries.json"
BOOTLOADERS_PATH = "bootloaders.json"
TEAM_PATH = "team.json"
FLASH_DIR = "flashes"


class SyncError(RuntimeError):
    pass


class ConflictError(SyncError):
    pass


@dataclass
class SyncResult:
    imported: int = 0
    uploaded: int = 0
    boards_text: str | None = None   # new remote boards.yaml, if it changed
    packages_text: str | None = None   # new remote packages.json, if it changed
    libraries_text: str | None = None  # new remote libraries.json, if it changed
    bootloaders_text: str | None = None  # new remote bootloaders.json, if it changed
    team_text: str | None = None  # new remote team.json, if it changed
    errors: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)  # shared files not in the repo yet


class _ShaCache:
    """Remembers the blob sha of the shared files we last pulled/pushed."""

    def __init__(self, path: Path | None = None):
        self.path = path or user_data_dir() / "sync_state.json"
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            self.data = {}

    def get(self, repo: str, key: str) -> str | None:
        return self.data.get(repo, {}).get(key)

    def set(self, repo: str, key: str, sha: str | None) -> None:
        self.data.setdefault(repo, {})[key] = sha
        self.path.write_text(json.dumps(self.data, indent=2), encoding="utf-8")


class StateRepo:
    def __init__(self, repo: str, token: str, branch: str = "main",
                 session: requests.Session | None = None, sha_cache: _ShaCache | None = None,
                 timeout: float = 15):
        if "/" not in repo:
            raise SyncError("State repo must look like owner/name")
        self.repo, self.branch, self.timeout = repo, branch, timeout
        self.s = session or requests.Session()
        self.s.headers.update({
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "SUFST-FirmwareManager",
        })
        if token:
            self.s.headers["Authorization"] = f"Bearer {token}"
        self.shas = sha_cache or _ShaCache()

    # ------------------------------------------------------------------ low level
    def _url(self, path: str) -> str:
        # no trailing slash for the repo itself: GitHub answers ".../repos/o/r/" with 404
        return f"{API}/repos/{self.repo}" + (f"/{path}" if path else "")

    def _who(self) -> tuple[str, str]:
        """(login, OAuth scopes header) of the token, for saying what access is missing."""
        if "Authorization" not in self.s.headers:
            return "", ""
        try:
            r = self.s.get(f"{API}/user", timeout=self.timeout)
        except requests.RequestException:
            return "", ""
        login = r.json().get("login", "") if r.ok else ""
        return login, r.headers.get("X-OAuth-Scopes", "") if r.ok else ""

    def _access_error(self, what: str, status: int) -> SyncError:
        """Which account is signed in and what it lacks. A private repo the account can't see
        answers 404, the same as one that doesn't exist."""
        if "Authorization" not in self.s.headers:
            return SyncError(f"{what}: not signed in to GitHub. {self.repo} is private.")
        login, scopes = self._who()
        if not login:
            return SyncError(f"{what}: GitHub rejected the sign-in (expired or revoked). Sign out in "
                             "Settings and sign in again.")
        granted = {s.strip() for s in scopes.split(",") if s.strip()}
        if scopes and "repo" not in granted:   # a classic/OAuth token without private repo access
            return SyncError(f"{what}: signed in as {login}, but the sign-in has no private repo access "
                             f"(scopes: {scopes}). Sign out in Settings and sign in again.")
        try:
            repo = self.s.get(self._url(""), timeout=self.timeout)
        except requests.RequestException:
            repo = None
        if repo is not None and repo.status_code == 404:
            return SyncError(f"{what}: signed in as {login}, who can't see {self.repo}. The repo owner "
                             f"must add {login} as a collaborator (Settings > Collaborators), then "
                             f"{login} accepts the invite.")
        if repo is not None and repo.ok and (repo.json().get("permissions") or {}).get("push"):
            return SyncError(f"{what}: GitHub returned {status} for {self.repo} ({login} has write access).")
        return SyncError(f"{what}: signed in as {login}, who can read {self.repo} but not write to it. "
                         f"The repo owner must give {login} write access.")

    def _check(self, resp: requests.Response, what: str) -> None:
        if resp.status_code == 401:
            raise self._access_error(what, 401)
        if resp.status_code == 403 and "rate limit" not in resp.text.lower():
            raise self._access_error(what, 403)
        if resp.status_code == 404:
            raise self._access_error(what, 404)
        if resp.status_code in (409, 422) and "sha" in resp.text:
            raise ConflictError(f"{what}: changed on another PC")
        if not resp.ok:
            raise SyncError(f"{what}: GitHub returned {resp.status_code}: {resp.text[:200]}")

    def tree(self) -> dict[str, str]:
        """path -> blob sha for every file in the repo. Empty for an empty repo."""
        r = self.s.get(self._url(f"git/trees/{self.branch}?recursive=1"), timeout=self.timeout)
        if r.status_code in (404, 409):  # 409 = repo has no commits yet
            probe = self.s.get(self._url(""), timeout=self.timeout)
            self._check(probe, "Reading state repo")
            return {}
        self._check(r, "Reading state repo")
        return {e["path"]: e["sha"] for e in r.json().get("tree", []) if e.get("type") == "blob"}

    def blob(self, sha: str) -> bytes:
        r = self.s.get(self._url(f"git/blobs/{sha}"), timeout=self.timeout)
        self._check(r, "Downloading state file")
        return base64.b64decode(r.json()["content"])

    def put(self, path: str, content: bytes, message: str, sha: str | None) -> str:
        body = {"message": message, "content": base64.b64encode(content).decode(), "branch": self.branch}
        if sha:
            body["sha"] = sha
        r = self.s.put(self._url(f"contents/{path}"), json=body, timeout=self.timeout)
        self._check(r, f"Writing {path}")
        return r.json()["content"]["sha"]

    # ------------------------------------------------------------------ high level
    @staticmethod
    def flash_path(rec: FlashRecord) -> str:
        t = rec.finished_at
        return f"{FLASH_DIR}/{t:%Y}/{t:%m}/{rec.uid}__{rec.board_id}.json"

    @staticmethod
    def uid_from_path(path: str) -> str | None:
        if not path.startswith(FLASH_DIR + "/") or not path.endswith(".json"):
            return None
        return Path(path).stem.split("__")[0]

    def sync(self, history: History, board_names: dict[str, str] | None = None) -> SyncResult:
        """Pull everything new, then upload queued flashes."""
        res = SyncResult()
        tree = self.tree()
        known = history.uids()

        for path, sha in tree.items():
            uid = self.uid_from_path(path)
            if uid is None or uid in known:
                continue
            try:
                rec = FlashRecord.from_json(json.loads(self.blob(sha)), synced=True)
                if history.insert(rec):
                    res.imported += 1
            except (ValueError, KeyError) as exc:
                res.errors.append(f"Skipped bad record {path}: {exc}")

        for key, path in (("boards", BOARDS_PATH), ("packages", PACKAGES_PATH), ("libraries", LIBRARIES_PATH),
                          ("bootloaders", BOOTLOADERS_PATH), ("team", TEAM_PATH)):
            sha = tree.get(path)
            if sha is None and key == "packages" and OLD_PACKAGES_PATH in tree:
                # written before the rename: read it; it is then saved as packages.json
                res.missing.append(path)
                self.shas.set(self.repo, key, None)
                res.packages_text = self.blob(tree[OLD_PACKAGES_PATH]).decode("utf-8")
                continue
            if sha is None:
                res.missing.append(path)
                self.shas.set(self.repo, key, None)
            if sha and sha != self.shas.get(self.repo, key):
                text = self.blob(sha).decode("utf-8")
                setattr(res, f"{key}_text", text)
                self.shas.set(self.repo, key, sha)

        remote_uids = {self.uid_from_path(p) for p in tree}
        for rec in history.unsynced():
            if rec.uid in remote_uids:
                history.mark_synced(rec.uid)
                continue
            name = (board_names or {}).get(rec.board_id, rec.board_id)
            verdict = "→" if rec.success else "✗ failed"
            msg = f"{name} {verdict} {rec.tag} by {rec.user or '?'} via {rec.transport.upper()}"
            self.put(self.flash_path(rec), json.dumps(rec.to_json(), indent=2).encode(), msg, None)
            history.mark_synced(rec.uid)
            res.uploaded += 1
        return res

    def save_binary(self, image_hash: str, path) -> str:
        """Store a firmware file under binaries/<image hash><suffix> (once)."""
        target = f"binaries/{image_hash}{Path(path).suffix.lower()}"
        if target not in self.tree():
            self.put(target, Path(path).read_bytes(), f"Keep firmware file {Path(path).name}", None)
        return target

    def fetch_binary(self, image_hash: str, dest_dir) -> Path:
        """Download binaries/<image hash>.* (kept by save_binary) into dest_dir."""
        tree = self.tree()
        path = next((p for p in tree if p.startswith(f"binaries/{image_hash}")), None)
        if path is None:
            raise SyncError(f"The firmware file {image_hash[:12]} isn't in the shared repo")
        out = Path(dest_dir) / Path(path).name
        if not out.exists():
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(self.blob(tree[path]))
        return out

    def push_file(self, key: str, path: str, text: str, message: str) -> None:
        """Write boards.yaml / packages.json. Raises ConflictError if changed remotely."""
        sha = self.shas.get(self.repo, key)
        if sha is None:
            # First write from this PC: the file may already exist remotely.
            sha = self.tree().get(path)
            if sha is not None:
                raise ConflictError(f"{path} already exists in the state repo; pull it first")
        new_sha = self.put(path, text.encode("utf-8"), message, sha)
        self.shas.set(self.repo, key, new_sha)
