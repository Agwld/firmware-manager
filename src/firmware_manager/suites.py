"""Firmware suites: a named set of firmware versions the whole car should run.

For example "Silverstone 2027" = VCU v2.1.0, Dash v1.4.2. The home page shows every
board against the active suite, so you can see at a glance whether the car matches.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path

from .config import user_data_dir

IGNORE = "ignore"


@dataclass
class Suite:
    id: str
    name: str
    created: str = field(default_factory=lambda: date.today().isoformat())
    versions: dict[str, str] = field(default_factory=dict)  # board_id -> tag or IGNORE

    def wanted(self, board_id: str) -> str | None:
        v = self.versions.get(board_id)
        return None if v in (None, "", IGNORE) else v


class SuiteStore:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else user_data_dir() / "suites.json"
        self.suites: list[Suite] = []
        self.active_id: str = ""
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            return
        try:
            self.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return

    def loads(self, text: str) -> None:
        raw = json.loads(text)
        self.suites = [Suite(**s) for s in raw.get("suites", [])]
        self.active_id = raw.get("active_id", "")

    def dumps(self) -> str:
        data = {"active_id": self.active_id, "suites": [asdict(s) for s in self.suites]}
        return json.dumps(data, indent=2)

    def save(self) -> None:
        self.path.write_text(self.dumps(), encoding="utf-8")

    @property
    def active(self) -> Suite | None:
        return next((s for s in self.suites if s.id == self.active_id), None)

    def get(self, suite_id: str) -> Suite | None:
        return next((s for s in self.suites if s.id == suite_id), None)

    def upsert(self, suite: Suite) -> Suite:
        if not suite.id:
            suite.id = "suite_" + uuid.uuid4().hex[:8]
        existing = self.get(suite.id)
        if existing:
            self.suites[self.suites.index(existing)] = suite
        else:
            self.suites.insert(0, suite)
            if not self.active_id:
                self.active_id = suite.id
        self.save()
        return suite

    def delete(self, suite_id: str) -> None:
        self.suites = [s for s in self.suites if s.id != suite_id]
        if self.active_id == suite_id:
            self.active_id = self.suites[0].id if self.suites else ""
        self.save()

    def set_active(self, suite_id: str) -> None:
        self.active_id = suite_id
        self.save()
