"""Record of every flash attempt, so we always know what is on the car.

Kept in a local SQLite database. When a shared state repo is configured, each record is
also uploaded as one JSON file, and records made on other PCs are imported (see
sharedstate.py), so every copy of the app shows the same history.
"""

from __future__ import annotations

import getpass
import hashlib
import socket
import sqlite3
import threading
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from .config import user_data_dir

SCHEMA = """
CREATE TABLE IF NOT EXISTS flashes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    uid         TEXT NOT NULL UNIQUE,
    synced      INTEGER NOT NULL DEFAULT 0,
    board_id    TEXT NOT NULL,
    tag         TEXT NOT NULL,
    asset       TEXT NOT NULL,
    sha256      TEXT NOT NULL,
    transport   TEXT NOT NULL,
    backend     TEXT NOT NULL,
    success     INTEGER NOT NULL,
    message     TEXT NOT NULL DEFAULT '',
    started_at  TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    user        TEXT NOT NULL DEFAULT '',
    host        TEXT NOT NULL DEFAULT '',
    build       TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS flashes_board ON flashes(board_id, finished_at);
"""

_COLS = ("uid", "synced", "board_id", "tag", "asset", "sha256", "transport", "backend", "success",
         "message", "started_at", "finished_at", "user", "host", "build")


BOOTLOADER_TAG = "bootloader:"   # tag of a bootloader install: bootloader:<file name>


@dataclass
class FlashRecord:
    uid: str
    board_id: str
    tag: str
    asset: str
    sha256: str
    transport: str
    backend: str
    success: bool
    message: str
    started_at: datetime
    finished_at: datetime
    user: str
    host: str
    synced: bool = False
    build: str = ""   # LocalBuild JSON (commit, branch, dirty) for a local build, else ""

    def to_json(self) -> dict:
        d = asdict(self)
        d.pop("synced")
        d["started_at"] = self.started_at.isoformat()
        d["finished_at"] = self.finished_at.isoformat()
        return d

    @staticmethod
    def from_json(d: dict, synced: bool = True) -> "FlashRecord":
        return FlashRecord(
            uid=str(d["uid"]), board_id=str(d["board_id"]), tag=str(d["tag"]),
            asset=str(d.get("asset", "")), sha256=str(d.get("sha256", "")),
            transport=str(d.get("transport", "")), backend=str(d.get("backend", "")),
            success=bool(d["success"]), message=str(d.get("message", "")),
            started_at=datetime.fromisoformat(d["started_at"]),
            finished_at=datetime.fromisoformat(d["finished_at"]),
            user=str(d.get("user", "")), host=str(d.get("host", "")), synced=synced,
            build=str(d.get("build", "")),
        )


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _user() -> str:
    try:
        return getpass.getuser()
    except Exception:
        return ""


class History:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else user_data_dir() / "history.sqlite3"
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.lock = threading.Lock()  # flashes are recorded from worker threads
        with self.lock:
            self.db.executescript(SCHEMA)
            cols = {r[1] for r in self.db.execute("PRAGMA table_info(flashes)")}
            if "uid" not in cols:   # databases from the first version, before team sync
                self.db.execute("ALTER TABLE flashes ADD COLUMN uid TEXT NOT NULL DEFAULT ''")
                for (rid, fin) in self.db.execute("SELECT id, finished_at FROM flashes").fetchall():
                    stamp = "".join(c for c in fin[:19] if c.isdigit())
                    self.db.execute("UPDATE flashes SET uid=? WHERE id=?",
                                    (f"{stamp[:8]}T{stamp[8:14]}-{uuid.uuid4().hex[:10]}", rid))
                self.db.execute("CREATE UNIQUE INDEX IF NOT EXISTS flashes_uid ON flashes(uid)")
            if "synced" not in cols:   # old records upload on the next sync, like new ones
                self.db.execute("ALTER TABLE flashes ADD COLUMN synced INTEGER NOT NULL DEFAULT 0")
            if "build" not in cols:  # databases from before local-build tracking
                self.db.execute("ALTER TABLE flashes ADD COLUMN build TEXT NOT NULL DEFAULT ''")
            self.db.commit()

    def close(self) -> None:
        self.db.close()

    # writing ------------------------------------------------------------------
    def record(self, board_id: str, tag: str, asset: str, sha256: str, transport: str,
               backend: str, success: bool, message: str = "",
               started_at: datetime | None = None, build: str = "") -> FlashRecord:
        finished = _now()
        rec = FlashRecord(
            uid=f"{finished:%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:10]}", board_id=board_id, tag=tag,
            asset=asset, sha256=sha256, transport=transport, backend=backend, success=success,
            message=message, started_at=started_at or finished, finished_at=finished,
            user=_user(), host=socket.gethostname(), synced=False, build=build,
        )
        self.insert(rec)
        return rec

    def insert(self, rec: FlashRecord) -> bool:
        """Insert a record; returns False if a record with that uid already exists."""
        vals = (rec.uid, int(rec.synced), rec.board_id, rec.tag, rec.asset, rec.sha256,
                rec.transport, rec.backend, int(rec.success), rec.message,
                rec.started_at.isoformat(), rec.finished_at.isoformat(), rec.user, rec.host, rec.build)
        with self.lock:
            cur = self.db.execute(
                f"INSERT OR IGNORE INTO flashes ({','.join(_COLS)}) VALUES ({','.join('?' * len(_COLS))})",
                vals,
            )
            self.db.commit()
            return cur.rowcount > 0

    def mark_synced(self, uid: str) -> None:
        with self.lock:
            self.db.execute("UPDATE flashes SET synced=1 WHERE uid=?", (uid,))
            self.db.commit()

    # reading ------------------------------------------------------------------
    def _rows(self, where: str = "", args=(), order: str = "finished_at DESC, id DESC",
              limit: int | None = None) -> list[FlashRecord]:
        sql = f"SELECT {','.join(_COLS)} FROM flashes"
        if where:
            sql += " WHERE " + where
        sql += " ORDER BY " + order
        if limit:
            sql += f" LIMIT {int(limit)}"
        with self.lock:
            rows = self.db.execute(sql, args).fetchall()
        out = []
        for r in rows:
            d = dict(zip(_COLS, r))
            out.append(FlashRecord(
                uid=d["uid"], board_id=d["board_id"], tag=d["tag"], asset=d["asset"],
                sha256=d["sha256"], transport=d["transport"], backend=d["backend"],
                success=bool(d["success"]), message=d["message"],
                started_at=datetime.fromisoformat(d["started_at"]),
                finished_at=datetime.fromisoformat(d["finished_at"]),
                user=d["user"], host=d["host"], synced=bool(d["synced"]), build=d["build"] or "",
            ))
        return out

    def for_board(self, board_id: str, limit: int = 200) -> list[FlashRecord]:
        return self._rows("board_id=?", (board_id,), limit=limit)

    def recent(self, limit: int = 20) -> list[FlashRecord]:
        """Latest flash attempts across every board, newest first."""
        return self._rows(limit=limit)

    def current(self, board_id: str) -> FlashRecord | None:
        """The last successful flash, across every PC: what we believe is on the board now.
        None after a bootloader install, which erases the application."""
        rows = self._rows("board_id=? AND success=1", (board_id,), limit=1)
        return rows[0] if rows and not rows[0].tag.startswith(BOOTLOADER_TAG) else None

    def last_bootloader(self, board_id: str) -> FlashRecord | None:
        """The last successful bootloader install on a board."""
        rows = self._rows("board_id=? AND success=1 AND tag LIKE ?", (board_id, BOOTLOADER_TAG + "%"), limit=1)
        return rows[0] if rows else None

    def last_attempt(self, board_id: str) -> FlashRecord | None:
        rows = self._rows("board_id=?", (board_id,), limit=1)
        return rows[0] if rows else None

    def unsynced(self) -> list[FlashRecord]:
        """Records still to upload. Simulator runs stay on this PC: they never touched a car."""
        return self._rows("synced=0 AND backend != 'simulated'", order="finished_at ASC")

    def uids(self) -> set[str]:
        with self.lock:
            return {r[0] for r in self.db.execute("SELECT uid FROM flashes")}

    def export_csv(self, path: Path) -> None:
        import csv

        rows = self._rows(order="finished_at ASC")
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["uid", "board", "tag", "asset", "sha256", "transport", "backend",
                        "success", "message", "started_utc", "finished_utc", "user", "host"])
            for r in rows:
                w.writerow([r.uid, r.board_id, r.tag, r.asset, r.sha256, r.transport, r.backend,
                            int(r.success), r.message, r.started_at.isoformat(),
                            r.finished_at.isoformat(), r.user, r.host])
