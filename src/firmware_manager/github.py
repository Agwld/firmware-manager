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
BUILD_WORKFLOW = "firmware.yml"   # the per-commit CI workflow (see docs/ci/)
# What GitHub says about a commit (Release.checks). "" = built and every check passed.
BUILD_FAILED = "build_failed"     # the firmware workflow failed: nothing to program
BUILDING = "building"             # the firmware workflow hasn't finished
CHECKS_FAILED = "checks_failed"   # it built, but another workflow (tests, lint, ...) failed
CHECKS_RUNNING = "checks_running" # it built; other workflows are still going
NOT_BUILT = "not_built"           # a commit in a repo without the firmware workflow: no file
CHECKS_TEXT = {BUILD_FAILED: "Build failed", BUILDING: "Building", CHECKS_FAILED: "Checks failed",
               CHECKS_RUNNING: "Checks running", NOT_BUILT: "Not built on GitHub"}
_FAILED = {"failure", "timed_out", "startup_failure", "action_required"}
HASH_SEP = "--"                   # artifact name: "<file>--<image hash>", e.g. "VCU.srec--3fa2…"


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
    kind: str = "release"            # "release" (a GitHub release) or "build" (a CI build of a commit)
    date_name: str = ""              # "19/12/26-2": the 2nd CI build that day (not shown; kept for old packages)
    message: str = ""                # commit message (first line)
    author: str = ""
    branch: str = ""
    hashes: dict = field(default_factory=dict)   # file name -> image hash (see image.py), from CI
    built_at: datetime | None = None   # when CI built the commit: the list is in build order
    checks: str = ""                   # GitHub's verdict on the commit, one of CHECKS ("" = passed or unknown)

    @property
    def usable(self) -> bool:
        """Whether there's a build to program: not a failed or unfinished build."""
        return self.checks not in (BUILD_FAILED, BUILDING, NOT_BUILT)

    @property
    def taggable(self) -> bool:
        """Only a commit that built and passed every check on GitHub can become a release."""
        return self.kind == "build" and self.checks == ""

    @property
    def tooltip(self) -> str:
        bits = [x for x in (self.commit[:7] if self.commit[:7] != self.tag else "", self.message) if x]
        who = " · ".join(x for x in (self.author, self.branch) if x)
        return "  ".join(bits) + (f"\n{who}" if who else "")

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
                f"{repo}: not found. Private repos require GitHub sign-in (Settings)."
            )
        if resp.status_code == 403 and "rate limit" in resp.text.lower():
            raise GitHubError("GitHub rate limit reached. Sign in to GitHub in Settings.")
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

    def _get_json(self, url: str):
        resp = self.session.get(url, timeout=self.timeout)
        if not resp.ok:
            raise GitHubError(f"GitHub returned {resp.status_code}: {resp.text[:200]}")
        return resp.json()

    def list_builds(self, repo: str, workflow: str = BUILD_WORKFLOW, pages: int = 5) -> list[Release]:
        """CI builds of every commit, plus commits whose build failed or is still going (see
        parse_builds). Every workflow's runs are read so failed tests or checks show too.
        [] if the repo has no such workflow yet."""
        runs, complete = [], True
        for page in range(1, pages + 1):
            resp = self.session.get(f"{API}/repos/{repo}/actions/runs?per_page=100&page={page}",
                                    timeout=self.timeout)
            if resp.status_code == 404:
                return []
            if not resp.ok:
                raise GitHubError(f"{repo}: GitHub returned {resp.status_code} for builds")
            batch = resp.json().get("workflow_runs", [])
            runs += batch
            if len(batch) < 100:
                break
        else:
            complete = False
        if not any(_is_build(r, workflow) for r in runs):
            return []
        artifacts = []
        for page in range(1, pages + 1):
            batch = self._get_json(f"{API}/repos/{repo}/actions/artifacts?per_page=100&page={page}").get(
                "artifacts", [])
            artifacts += batch
            if len(batch) < 100:
                break
        return parse_builds(runs, artifacts, complete, workflow)

    def list_commits(self, repo: str, branches: int = 15, per_branch: int = 15) -> list[Release]:
        """Recent commits on each branch, for a repo GitHub doesn't build (no firmware workflow):
        the versions list still shows every branch's work, marked "Not built on GitHub". Each
        commit is listed once, under the first branch it is found on (the default branch first)."""
        info = self._get_json(f"{API}/repos/{repo}")
        default = info.get("default_branch", "")
        names = [b["name"] for b in self._get_json(f"{API}/repos/{repo}/branches?per_page=100")]
        names.sort(key=lambda n: n != default)
        names = names[:25]   # one request per branch: keep the cost bounded on repos with many
        heads = []   # (newest commit date, name): the most recently active branches first
        commits: dict[str, list] = {}
        for n in names:
            from urllib.parse import quote
            try:
                batch = self._get_json(f"{API}/repos/{repo}/commits?sha={quote(n, safe='')}&per_page={per_branch}")
            except GitHubError:
                continue   # e.g. a branch deleted while reading
            if batch:
                commits[n] = batch
                heads.append((batch[0]["commit"]["committer"]["date"], n))
        keep = {default} | {n for _d, n in sorted(heads, reverse=True)[:branches]}
        out, seen = [], set()
        for n in names:
            for c in commits.get(n, []) if n in keep else []:
                if c["sha"] in seen:
                    continue
                seen.add(c["sha"])
                msg = (c["commit"]["message"] or "").splitlines()[0] if c["commit"]["message"] else ""
                when = _parse_time(c["commit"]["committer"]["date"])
                out.append(Release(
                    tag=c["sha"][:7], name=c["sha"][:7], published_at=when, prerelease=False, draft=False,
                    body=msg, html_url=c.get("html_url", ""), commit=c["sha"], kind="build", message=msg,
                    branch=n, author=(c["commit"].get("author") or {}).get("name", ""), checks=NOT_BUILT))
        out.sort(key=lambda r: r.published_at or _EPOCH, reverse=True)
        return out

    def create_release(self, repo: str, build: Release, tag: str, files: list[tuple[str, Path]]) -> dict:
        """Tag a CI build's commit as a release and attach its firmware files."""
        resp = self.session.post(f"{API}/repos/{repo}/releases", timeout=self.timeout, json={
            "tag_name": tag, "target_commitish": build.commit, "name": tag,
            "body": build.message, "prerelease": False,
            "generate_release_notes": True,   # GitHub adds what changed since the last release
        })
        if resp.status_code == 422:
            raise GitHubError(f"{tag} already exists in {repo}.")
        if resp.status_code in (401, 403, 404):
            raise GitHubError(f"No permission to create releases in {repo}.")
        if not resp.ok:
            raise GitHubError(f"GitHub returned {resp.status_code}: {resp.text[:200]}")
        rel = resp.json()
        upload = rel["upload_url"].split("{")[0]
        for name, path in files:
            up = self.session.post(upload, params={"name": name}, data=Path(path).read_bytes(),
                                   headers={"Content-Type": "application/octet-stream"}, timeout=60)
            if not up.ok:
                raise GitHubError(f"Release {tag} was created but uploading {name} failed ({up.status_code}).")
        return rel

    def download(self, repo: str, release: Release, asset: Asset, progress=None) -> Path:
        """Download an asset into the cache (once) and return a path to a flashable file.

        Zip assets are unpacked and the first .srec inside is returned.
        """
        target, artifact = _cache_target(repo, release, asset)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not is_cached(repo, release, asset):
            resp = self.session.get(
                asset.download_url,
                headers={"Accept": "application/vnd.github+json" if artifact else "application/octet-stream"},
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


def _london(dt: datetime) -> datetime:
    try:
        from zoneinfo import ZoneInfo
        return dt.astimezone(ZoneInfo("Europe/London"))
    except Exception:  # no tz database: UTC is close enough and the same on every PC
        return dt.astimezone(timezone.utc)


def _is_build(run: dict, workflow: str = BUILD_WORKFLOW) -> bool:
    """Whether a run is the firmware workflow's (runs without a path are, for older payloads)."""
    path = run.get("path")
    return path is None or path.split("@")[0].rsplit("/", 1)[-1] == workflow


def _verdicts(runs: list[dict], workflow: str) -> dict[str, str]:
    """Per commit: what the other workflows say (CHECKS_FAILED, CHECKS_RUNNING or "")."""
    latest: dict[tuple, dict] = {}   # (commit, workflow) -> its newest run (re-runs replace old ones)
    for r in runs:
        if _is_build(r, workflow) or r.get("conclusion") in ("cancelled", "skipped"):
            continue
        key = (r.get("head_sha"), r.get("workflow_id") or r.get("path") or r.get("name"))
        if key not in latest or r.get("run_number", 0) >= latest[key].get("run_number", 0):
            latest[key] = r
    out: dict[str, str] = {}
    for (sha, _wf), r in latest.items():
        if r.get("status", "completed") != "completed":
            out.setdefault(sha, CHECKS_RUNNING)
        elif r.get("conclusion") in _FAILED:
            out[sha] = CHECKS_FAILED
    return out


def parse_builds(runs: list[dict], artifacts: list[dict], complete: bool = True,
                 workflow: str = BUILD_WORKFLOW) -> list[Release]:
    """One entry per commit, named by its short commit hash: a build to program when the
    firmware workflow succeeded, else one marked BUILD_FAILED or BUILDING (no files). Other
    workflows' runs mark a built commit CHECKS_FAILED or CHECKS_RUNNING. (Each build also
    keeps a date name, "19/12/26-2" = second build that day, UK time, in run order.)"""
    verdicts = _verdicts(runs, workflow)
    runs = [r for r in runs if _is_build(r, workflow) and r.get("conclusion") not in ("cancelled", "skipped")]
    files: dict[int, list[tuple[str, str, int, int]]] = {}
    for a in artifacts:
        name, run_id = a.get("name", ""), (a.get("workflow_run") or {}).get("id")
        if a.get("expired") or HASH_SEP not in name or run_id is None:
            continue
        fname, digest = name.rsplit(HASH_SEP, 1)
        files.setdefault(run_id, []).append((fname, digest, int(a.get("id", 0)), int(a.get("size_in_bytes", 0))))
    seen, ordered, newest = set(), [], {}
    for r in sorted(runs, key=lambda r: r.get("run_number", 0)):
        newest[r.get("head_sha")] = r
        if r.get("conclusion") != "success" or r.get("head_sha") in seen:
            continue
        seen.add(r.get("head_sha"))
        ordered.append(r)
    # A commit that never built: its newest run failed or is still going
    unbuilt = [r for sha, r in newest.items() if sha not in seen]
    per_day: dict[str, int] = {}
    builds = []
    for r in sorted(ordered + unbuilt, key=lambda r: r.get("run_number", 0)):
        built = r.get("head_sha") in seen
        when = _parse_time(r.get("created_at")) or _EPOCH
        day = _london(when).strftime("%d/%m/%y")
        if built:   # date names count real builds only, so they don't shift
            per_day[day] = per_day.get(day, 0) + 1
        head = r.get("head_commit") or {}
        message = (head.get("message") or r.get("display_title") or "").splitlines()[0] if (
            head.get("message") or r.get("display_title")) else ""
        date_name = f"{day}-{per_day[day]}" if built else ""
        name = (r.get("head_sha") or "")[:7] or date_name   # untagged builds go by their commit
        repo = (r.get("repository") or {}).get("full_name", "")
        assets = [Asset(f, size, f"{API}/repos/{repo}/actions/artifacts/{aid}/zip", "")
                  for f, _d, aid, size in files.get(r.get("id"), [])]
        builds.append(Release(
            tag=name, name=name, published_at=when, prerelease=False, draft=False, body=message,
            html_url=r.get("html_url", ""), assets=assets, commit=r.get("head_sha", ""), kind="build",
            date_name=date_name, message=message, branch=r.get("head_branch", ""),
            author=(head.get("author") or {}).get("name", "") or (r.get("actor") or {}).get("login", ""),
            hashes={f: d for f, d, _a, _s in files.get(r.get("id"), [])} if built else {},
            checks=verdicts.get(r.get("head_sha"), "") if built else (
                BUILDING if r.get("status", "completed") != "completed" else BUILD_FAILED),
        ))
        if not built:
            builds[-1].assets = []
    if not complete and builds:   # the oldest day may be cut off by paging: its numbers can't be trusted
        oldest = next((b.date_name.split("-")[0] for b in builds if b.date_name), None)
        cut = next((i for i, b in enumerate(builds) if b.date_name and b.date_name.split("-")[0] != oldest),
                   len(builds))   # date names of a cut-off day would be wrong: drop up to the next day
        builds = builds[cut:]
    builds.reverse()   # newest first
    return builds


def merge_builds(releases: list[Release], builds: list[Release]) -> list[Release]:
    """Releases and CI builds in one list, newest first. A build whose commit has a release
    shows under the release's tag (with the build's hashes and details kept)."""
    by_commit = {b.commit: b for b in builds if b.commit}
    out = []
    used = set()
    for r in releases:
        b = by_commit.get(r.commit) if r.commit else None
        if b:
            used.add(b.commit)
            r.date_name, r.message, r.author, r.branch = b.date_name, b.message, b.author, b.branch
            r.built_at = b.published_at   # tagging later mustn't move it up the list
            r.hashes = {**b.hashes, **r.hashes}
            r.checks = b.checks
            if not r.pick_asset("*.srec"):
                r.assets = r.assets + b.assets
        out.append(r)
    out += [b for b in builds if b.commit not in used]
    out.sort(key=lambda r: r.built_at or r.published_at or _EPOCH, reverse=True)
    return out


def _cache_target(repo: str, release: Release, asset: Asset) -> tuple[Path, bool]:
    """Where a download is kept, and whether it's a CI artifact (always a zip)."""
    artifact = "/actions/artifacts/" in asset.download_url
    cache = cache_dir() / repo.replace("/", "__") / _safe(release.tag)
    return cache / (_safe(asset.name) + (".zip" if artifact else "")), artifact


def is_cached(repo: str, release: Release, asset: Asset) -> bool:
    """Whether the file is already on this PC (programs with no internet)."""
    target, artifact = _cache_target(repo, release, asset)
    try:
        return target.exists() and (artifact or target.stat().st_size == asset.size)
    except OSError:
        return False


def releases_to_json(releases: list[Release]) -> str:
    """The versions list as JSON, so it can be shown again with no internet (at the track)."""
    import json
    from dataclasses import asdict

    def enc(r: Release) -> dict:
        d = asdict(r)
        for k in ("published_at", "built_at"):
            d[k] = d[k].isoformat() if d[k] else None
        return d
    return json.dumps([enc(r) for r in releases])


def releases_from_json(text: str) -> list[Release]:
    import json

    out = []
    for d in json.loads(text):
        d = {k: v for k, v in d.items() if k in Release.__dataclass_fields__}
        d["assets"] = [Asset(**a) for a in d.get("assets", [])]
        for k in ("published_at", "built_at"):
            d[k] = datetime.fromisoformat(d[k]) if d.get(k) else None
        out.append(Release(**d))
    return out


def extract_srec(zip_path: Path) -> Path:
    with zipfile.ZipFile(zip_path) as z:
        names = [n for n in z.namelist() if n.lower().endswith((".srec", ".s19", ".s37", ".hex", ".elf"))]
        if not names:
            raise GitHubError(f"{zip_path.name} has no firmware file inside")
        kinds = (".srec", ".s19", ".s37", ".hex", ".elf")   # what the bootloader takes first
        name = min(names, key=lambda n: (kinds.index(Path(n).suffix.lower()), len(n)))
        out = zip_path.with_name(zip_path.stem + "__" + _safe(Path(name).name))
        out.write_bytes(z.read(name))
        return out


def _safe(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", s)


def cache_dir() -> Path:
    p = user_data_dir() / "cache"
    p.mkdir(parents=True, exist_ok=True)
    return p
