"""Fetch firmware releases from GitHub and download their assets."""

from __future__ import annotations

import fnmatch
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import requests

from .config import user_data_dir

API = "https://api.github.com"
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


@dataclass
class Asset:
    name: str
    size: int
    download_url: str  # API url, works for private repos with a token
    browser_url: str


@dataclass
class Release:
    tag: str
    name: str
    published_at: datetime | None
    prerelease: bool
    draft: bool
    body: str
    html_url: str
    assets: list[Asset] = field(default_factory=list)
    commit: str = ""   # sha the tag points at (filled from the tags API), for matching local builds

    def pick_asset(self, pattern: str) -> Asset | None:
        """The asset to flash: one matching `pattern`, else a .srec, else a .zip."""
        for pat in (pattern, "*.srec", "*.s19", "*.zip"):
            for a in self.assets:
                if fnmatch.fnmatch(a.name.lower(), pat.lower()):
                    return a
        return None


class GitHubError(RuntimeError):
    pass


def _parse_time(s: str | None) -> datetime | None:
    if not s:
        return None
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def parse_releases(payload: list[dict]) -> list[Release]:
    out = []
    for r in payload:
        out.append(
            Release(
                tag=r.get("tag_name", ""),
                name=r.get("name") or r.get("tag_name", ""),
                published_at=_parse_time(r.get("published_at") or r.get("created_at")),
                prerelease=bool(r.get("prerelease")),
                draft=bool(r.get("draft")),
                body=r.get("body") or "",
                html_url=r.get("html_url", ""),
                assets=[
                    Asset(
                        name=a["name"],
                        size=int(a.get("size", 0)),
                        download_url=a["url"],
                        browser_url=a.get("browser_download_url", ""),
                    )
                    for a in r.get("assets", [])
                ],
            )
        )
    out.sort(key=lambda r: r.published_at or _EPOCH, reverse=True)
    return out


_VERSION_RE = re.compile(r"(?<![A-Za-z0-9])v?(\d+)(?:\.(\d+))?(?:\.(\d+))?")


def version_key(tag: str) -> tuple:
    """Sortable key for tags like v1.2.3, stag13-v2.0, 1.4-rc1.

    Prefers a "v"-prefixed number, else the first standalone number.
    """
    tag = tag or ""
    matches = list(_VERSION_RE.finditer(tag))
    if not matches:
        return (-1,)
    m = next((m for m in matches if m.group(0).startswith("v")), matches[0])
    return tuple(int(g) if g else 0 for g in m.groups())


class GitHubClient:
    def __init__(self, token: str = "", session: requests.Session | None = None, timeout: float = 15):
        self.session = session or requests.Session()
        self.session.headers.update({
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "SUFST-FirmwareManager",
        })
        if token:
            self.session.headers["Authorization"] = f"Bearer {token}"
        self.timeout = timeout

    def list_releases(self, repo: str, include_prereleases: bool = True) -> list[Release]:
        url = f"{API}/repos/{repo}/releases?per_page=100"
        resp = self.session.get(url, timeout=self.timeout)
        if resp.status_code == 404:
            raise GitHubError(
                f"{repo}: not found. If the repo is private, add a GitHub token in Settings."
            )
        if resp.status_code == 403 and "rate limit" in resp.text.lower():
            raise GitHubError("GitHub rate limit hit. Add a GitHub token in Settings.")
        if not resp.ok:
            raise GitHubError(f"{repo}: GitHub returned {resp.status_code}: {resp.text[:200]}")
        releases = [r for r in parse_releases(resp.json()) if not r.draft]
        try:  # best effort: which commit each tag points at, so local builds can be matched up
            tags = self.session.get(f"{API}/repos/{repo}/tags?per_page=100", timeout=self.timeout)
            if tags.ok:
                shas = {t.get("name"): (t.get("commit") or {}).get("sha", "") for t in tags.json()}
                for r in releases:
                    r.commit = shas.get(r.tag, "")
        except Exception:
            pass
        if not include_prereleases:
            releases = [r for r in releases if not r.prerelease]
        return releases

    def download(self, repo: str, release: Release, asset: Asset, progress=None) -> Path:
        """Download an asset into the cache (once) and return a path to a flashable file.

        Zip assets are unpacked and the first .srec inside is returned.
        """
        cache = cache_dir() / repo.replace("/", "__") / _safe(release.tag)
        cache.mkdir(parents=True, exist_ok=True)
        target = cache / _safe(asset.name)
        if not (target.exists() and target.stat().st_size == asset.size):
            resp = self.session.get(
                asset.download_url,
                headers={"Accept": "application/octet-stream"},
                stream=True,
                timeout=self.timeout,
            )
            if not resp.ok:
                raise GitHubError(f"Download of {asset.name} failed: {resp.status_code}")
            tmp = target.with_suffix(target.suffix + ".part")
            done = 0
            with open(tmp, "wb") as f:
                for chunk in resp.iter_content(64 * 1024):
                    f.write(chunk)
                    done += len(chunk)
                    if progress and asset.size:
                        progress(int(done * 100 / asset.size))
            tmp.replace(target)
        if target.suffix.lower() == ".zip":
            return extract_srec(target)
        return target


def extract_srec(zip_path: Path) -> Path:
    with zipfile.ZipFile(zip_path) as z:
        names = [n for n in z.namelist() if n.lower().endswith((".srec", ".s19", ".s37"))]
        if not names:
            raise GitHubError(f"{zip_path.name} has no .srec file inside")
        name = sorted(names, key=len)[0]
        out = zip_path.with_name(zip_path.stem + "__" + _safe(Path(name).name))
        out.write_bytes(z.read(name))
        return out


def _safe(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", s)


def cache_dir() -> Path:
    p = user_data_dir() / "cache"
    p.mkdir(parents=True, exist_ok=True)
    return p
