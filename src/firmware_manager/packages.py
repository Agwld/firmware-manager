"""Firmware packages: a named state of the car.

A package is an exact build per board, e.g. "Launch control" = VCU 8b36257, Dash v1.5. It's
made either by planning it from CI builds before testing, or by saving whatever is on the car
after testing. Loading it puts the car back in that state. Nothing is ever judged against a
package: it's a save point, not a target. A board set to IGNORE ("Leave as is") isn't touched.

Entries are a release tag or commit hash for CI builds, or "image:<hash>" for a local build
whose exact file is kept in the shared repo under binaries/.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path

from .config import user_data_dir

IGNORE = "ignore"
IMAGE = "image:"


FILE = "packages.json"
OLD_FILE, OLD_KEY = "suites.json", "suites"   # names used before the rename; still read


@dataclass
class Package:
    id: str
    name: str
    created: str = field(default_factory=lambda: date.today().isoformat())
    versions: dict[str, str] = field(default_factory=dict)  # board_id -> tag, hash, image:<hash> or IGNORE
    labels: dict[str, str] = field(default_factory=dict)    # board_id -> display name for image: entries
    images: dict[str, str] = field(default_factory=dict)    # board_id -> image hash of the exact file,
    # kept in the shared repo under binaries/ so the package still loads once GitHub has deleted
    # the build (CI files expire after 90 days) or with no internet

    def wanted(self, board_id: str) -> str | None:
        v = self.versions.get(board_id)
        return None if v in (None, "", IGNORE) else v

    def label(self, board_id: str) -> str:
        v = self.wanted(board_id) or ""
        return self.labels.get(board_id) or ("Local build" if v.startswith(IMAGE) else v)

    def boards(self) -> list[str]:
        return [b for b in self.versions if self.wanted(b)]


class PackageStore:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else user_data_dir() / FILE
        self.packages: list[Package] = []
        self.active_id: str = ""   # the package last saved or loaded: "changed since" compares to it
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            old = self.path.with_name(OLD_FILE)   # saved before packages were renamed from "suites"
            if self.path.name == FILE and old.exists():
                try:
                    self.loads(old.read_text(encoding="utf-8"))
                    self.save()
                except (OSError, ValueError, TypeError):
                    pass
            return
        try:
            self.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return

    def loads(self, text: str) -> None:
        raw = json.loads(text)
        self.packages = [Package(**{k: v for k, v in s.items() if k in Package.__dataclass_fields__})
                         for s in raw.get("packages", raw.get(OLD_KEY, []))]
        self.active_id = raw.get("active_id", "")

    def dumps(self) -> str:
        data = {"active_id": self.active_id, "packages": [asdict(s) for s in self.packages]}
        return json.dumps(data, indent=2)

    def save(self) -> None:
        self.path.write_text(self.dumps(), encoding="utf-8")

    @property
    def active(self) -> Package | None:
        return next((s for s in self.packages if s.id == self.active_id), None)

    def get(self, package_id: str) -> Package | None:
        return next((s for s in self.packages if s.id == package_id), None)

    def upsert(self, package: Package) -> Package:
        if not package.id:
            package.id = "package_" + uuid.uuid4().hex[:8]
        existing = self.get(package.id)
        if existing:
            self.packages[self.packages.index(existing)] = package
        else:
            self.packages.insert(0, package)
        self.save()
        return package

    def delete(self, package_id: str) -> None:
        self.packages = [s for s in self.packages if s.id != package_id]
        if self.active_id == package_id:
            self.active_id = self.packages[0].id if self.packages else ""
        self.save()

    def set_active(self, package_id: str) -> None:
        self.active_id = package_id
        self.save()
