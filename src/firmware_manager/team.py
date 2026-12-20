"""Team roles: who may do what, keyed by GitHub login.

Kept as team.json in the shared state repo (and a local copy), like the board list. Admins
edit it from the Team page. While the list is empty every signed-in or not person has every
permission, so a new team can't lock itself out; once it lists anyone, people not on it are
viewers.

The app hides what a role can't do. GitHub enforces the rest: someone with read-only access
to the state repo can't change the shared state, whatever copy of the app they run.
"""

from __future__ import annotations

import json
from pathlib import Path

from .config import user_data_dir

TEAM_PATH = "team.json"
ROLES = ("viewer", "programmer", "admin")
ROLE_NAMES = {"viewer": "Viewer", "programmer": "Programmer", "admin": "Admin"}
ROLE_TEXT = {
    "viewer": "Sees boards, builds, packages and history.",
    "programmer": "Also programs boards and loads packages.",
    "admin": "Also edits boards, packages, bootloaders, tools and the team, and tags releases.",
}
# permission -> roles that have it
PERMS = {
    "program": {"programmer", "admin"},   # program, load packages, install bootloaders
    "admin": {"admin"},                   # everything else that changes shared state
}


class TeamStore:
    def __init__(self, path: Path | None = None):
        self.path = path or user_data_dir() / TEAM_PATH
        self.members: dict[str, str] = {}   # GitHub login (lower case) -> role
        self.load()

    def load(self) -> None:
        try:
            self.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.members = {}

    def loads(self, text: str) -> None:
        data = json.loads(text)
        self.members = {str(k).lower().lstrip("@"): v for k, v in (data.get("members") or {}).items()
                        if v in ROLES}

    def dumps(self) -> str:
        return json.dumps({"members": dict(sorted(self.members.items()))}, indent=2)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(self.dumps(), encoding="utf-8")

    def role_of(self, login: str) -> str:
        if not self.members:
            return "admin"   # no list yet: nobody is locked out
        return self.members.get((login or "").lower().lstrip("@"), "viewer")

    def admins(self) -> list[str]:
        return [k for k, v in self.members.items() if v == "admin"]


def allowed(role: str, perm: str) -> bool:
    return role in PERMS.get(perm, set())
