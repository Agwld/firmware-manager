"""In-memory stand-in for the bits of the GitHub REST API the state sync uses."""

from __future__ import annotations

import base64
import hashlib
import json
import re


class FakeResp:
    def __init__(self, status: int, payload=None):
        self.status_code = status
        self._payload = payload if payload is not None else {}
        self.text = json.dumps(self._payload)
        self.ok = 200 <= status < 300

    def json(self):
        return self._payload


class FakeGitHub:
    """Shared by several sessions (one per simulated PC)."""

    def __init__(self, repo="team/state"):
        self.repo = repo
        self.files: dict[str, bytes] = {}
        self.commits: list[str] = []
        self.offline = False
        self.login, self.scopes = "ann", "repo"   # who the token belongs to, and what it may do
        self.visible, self.push = True, True      # whether that account can see / write the repo

    def sha(self, data: bytes) -> str:
        return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()

    def session(self):
        return FakeSession(self)


class FakeSession:
    def __init__(self, gh: FakeGitHub):
        self.gh = gh
        self.headers: dict = {}

    def _path(self, url: str) -> str | None:
        base = f"https://api.github.com/repos/{self.gh.repo}"
        if url == base:
            return ""
        assert url.startswith(base + "/"), url
        return url[len(base) + 1:] or None   # like GitHub: ".../repos/o/r/" is not the repo

    def get(self, url, timeout=None, **kw):
        if self.gh.offline:
            raise ConnectionError("offline")
        if url == "https://api.github.com/user":
            r = FakeResp(200, {"login": self.gh.login})
            r.headers = {"X-OAuth-Scopes": self.gh.scopes}
            return r
        p = self._path(url)
        if p is None or not self.gh.visible or "repo" not in self.gh.scopes.split(", "):
            return FakeResp(404, {"message": "Not Found"})
        if p.startswith("git/trees/"):
            if not self.gh.files:
                return FakeResp(409, {"message": "Git Repository is empty."})
            tree = [{"path": k, "type": "blob", "sha": self.gh.sha(v)} for k, v in self.gh.files.items()]
            return FakeResp(200, {"tree": tree})
        if p == "":
            return FakeResp(200, {"full_name": self.gh.repo, "permissions": {"push": self.gh.push}})
        m = re.match(r"git/blobs/(\w+)", p)
        if m:
            for v in self.gh.files.values():
                if self.gh.sha(v) == m.group(1):
                    return FakeResp(200, {"content": base64.b64encode(v).decode()})
            return FakeResp(404)
        return FakeResp(404)

    def put(self, url, json=None, timeout=None):
        if self.gh.offline:
            raise ConnectionError("offline")
        if not self.gh.visible or "repo" not in self.gh.scopes.split(", "):
            return FakeResp(404, {"message": "Not Found"})
        if not self.gh.push:
            return FakeResp(403, {"message": "Resource not accessible by integration"})
        path = self._path(url)[len("contents/"):]
        existing = self.gh.files.get(path)
        sha = json.get("sha")
        if existing is not None and sha != self.gh.sha(existing):
            return FakeResp(409, {"message": f"{path} does not match sha"})
        if existing is None and sha:
            return FakeResp(422, {"message": "sha wasn't supplied correctly"})
        data = base64.b64decode(json["content"])
        self.gh.files[path] = data
        self.gh.commits.append(json["message"])
        return FakeResp(201, {"content": {"sha": self.gh.sha(data)}})
