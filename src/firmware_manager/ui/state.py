"""Shared application state, with signals the pages listen to."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QObject, QThreadPool, QTimer, Signal

from ..config import (
    Board, Settings, boards_from_text, boards_to_text, load_boards, save_boards, user_boards_file,
)
from ..github import Release
from ..history import History
from ..sharedstate import BOARDS_PATH, SUITES_PATH, ConflictError, StateRepo, SyncResult
from ..status import BoardStatus, compute_status
from ..suites import SuiteStore
from .workers import CallJob, ReleasesJob

SYNC_INTERVAL_MS = 5 * 60 * 1000


class AppState(QObject):
    boards_changed = Signal()
    releases_changed = Signal(str)   # board_id
    history_changed = Signal(str)    # board_id
    suites_changed = Signal()
    message = Signal(str)            # status bar text
    sync_status = Signal(str)        # short text for the toolbar

    def __init__(self, settings: Settings | None = None, history: History | None = None,
                 suites: SuiteStore | None = None, boards: list[Board] | None = None):
        super().__init__()
        self.settings = settings or Settings.load()
        self.history = history or History()
        self.suites = suites or SuiteStore()
        self.boards: list[Board] = boards if boards is not None else load_boards()
        self.releases: dict[str, list[Release] | None] = {}
        self.release_errors: dict[str, str] = {}
        self.loading: set[str] = set()
        self.pool = QThreadPool.globalInstance()
        self._jobs: set = set()  # keep python wrappers alive while running
        self._syncing = False
        self._sync_again = False
        self.last_sync: datetime | None = None
        self.sync_error: str | None = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.sync)
        self.timer.start(SYNC_INTERVAL_MS)

    # boards ------------------------------------------------------------------
    def board(self, board_id: str) -> Board | None:
        return next((b for b in self.boards if b.id == board_id), None)

    def set_boards(self, boards: list[Board]) -> None:
        save_boards(boards)
        self.boards = boards
        self.boards_changed.emit()
        self._push_shared("boards", BOARDS_PATH, boards_to_text(boards), "Update board list")

    def suites_edited(self, what: str = "Update suites") -> None:
        self.suites.save()
        self.suites_changed.emit()
        self._push_shared("suites", SUITES_PATH, self.suites.dumps(), what)

    # shared state ------------------------------------------------------------
    @property
    def shared(self) -> bool:
        return bool(self.settings.state_repo.strip())

    def _repo(self) -> StateRepo:
        return StateRepo(self.settings.state_repo.strip(), self.settings.github_token,
                         self.settings.state_branch or "main")

    def _run(self, fn, done, failed) -> None:
        job = CallJob(fn)
        job.signals.done.connect(done)
        job.signals.failed.connect(failed)
        job.setAutoDelete(False)
        self._jobs.add(job)
        job.signals.done.connect(lambda _r, j=job: self._jobs.discard(j))
        job.signals.failed.connect(lambda _e, j=job: self._jobs.discard(j))
        self.pool.start(job)

    def sync(self) -> None:
        """Pull team changes and upload queued flashes, in the background."""
        if not self.shared:
            self.sync_status.emit("Local only (no shared state repo)")
            return
        if self._syncing:
            self._sync_again = True
            return
        self._syncing = True
        self.sync_status.emit("Syncing…")
        names = {b.id: b.name for b in self.boards}
        repo = self._repo()
        self._run(lambda: repo.sync(self.history, names), self._on_synced, self._on_sync_failed)

    def _on_synced(self, res: SyncResult) -> None:
        self._syncing = False
        self.last_sync = datetime.now()
        self.sync_error = None
        if res.boards_text is not None:
            try:
                boards = boards_from_text(res.boards_text)
                user_boards_file().write_text(res.boards_text, encoding="utf-8")
                self.boards = boards
                self.boards_changed.emit()
            except ValueError as exc:
                self.message.emit(f"Shared boards.yaml is invalid, kept local copy: {exc}")
        if res.suites_text is not None:
            try:
                self.suites.loads(res.suites_text)
                self.suites.save()
                self.suites_changed.emit()
            except (ValueError, TypeError) as exc:
                self.message.emit(f"Shared suites.json is invalid, kept local copy: {exc}")
        if res.imported or res.uploaded:
            for b in self.boards:
                self.history_changed.emit(b.id)
            parts = []
            if res.imported:
                parts.append(f"{res.imported} flash record(s) from the team")
            if res.uploaded:
                parts.append(f"uploaded {res.uploaded}")
            self.message.emit("Synced: " + ", ".join(parts))
        for e in res.errors:
            self.message.emit(e)
        # First PC to use an empty state repo seeds it with its local copy.
        if BOARDS_PATH in res.missing:
            self._push_shared("boards", BOARDS_PATH, boards_to_text(self.boards), "Add board list")
        if SUITES_PATH in res.missing:
            self._push_shared("suites", SUITES_PATH, self.suites.dumps(), "Add suites")
        self._emit_sync_status()
        if self._sync_again:
            self._sync_again = False
            self.sync()

    def _on_sync_failed(self, exc: Exception) -> None:
        self._syncing = False
        self.sync_error = str(exc)
        self._emit_sync_status()
        if self._sync_again:
            self._sync_again = False

    def _emit_sync_status(self) -> None:
        pending = len(self.history.unsynced()) if self.shared else 0
        if self.sync_error:
            text = "Offline" + (f" · {pending} flash(es) waiting to upload" if pending else "")
        elif self.last_sync:
            text = f"Synced {self.last_sync:%H:%M}" + (f" · {pending} waiting" if pending else "")
        else:
            text = "Not synced yet"
        self.sync_status.emit(text)

    def _push_shared(self, key: str, path: str, text: str, message: str) -> None:
        if not self.shared:
            return
        repo = self._repo()

        def failed(exc: Exception) -> None:
            if isinstance(exc, ConflictError):
                self.message.emit(f"{path} was changed by someone else. Loaded their version; "
                                  "please redo your edit.")
                self.sync()
            else:
                self.message.emit(f"Could not upload {path}: {exc}")

        self._run(lambda: repo.push_file(key, path, text, message),
                  lambda _r: self.message.emit(f"Shared {path} updated"), failed)

    # releases ----------------------------------------------------------------
    def refresh_releases(self, board_id: str | None = None) -> None:
        targets = [self.board(board_id)] if board_id else list(self.boards)
        for b in targets:
            if b is None or b.id in self.loading:
                continue
            self.loading.add(b.id)
            job = ReleasesJob(b, self.settings)
            job.signals.done.connect(self._on_releases)
            job.signals.failed.connect(self._on_releases_failed)
            job.setAutoDelete(False)
            self._jobs.add(job)
            self.pool.start(job)
            self.releases_changed.emit(b.id)

    def _on_releases(self, board_id: str, releases: list) -> None:
        self.loading.discard(board_id)
        self.releases[board_id] = releases
        self.release_errors.pop(board_id, None)
        self._reap()
        self.releases_changed.emit(board_id)

    def _on_releases_failed(self, board_id: str, msg: str) -> None:
        self.loading.discard(board_id)
        self.release_errors[board_id] = msg
        self.releases.setdefault(board_id, None)
        self._reap()
        self.message.emit(msg)
        self.releases_changed.emit(board_id)

    def _reap(self) -> None:
        if not self.loading:
            self._jobs.clear()

    # status ------------------------------------------------------------------
    def status(self, board_id: str) -> BoardStatus:
        return compute_status(
            self.history.current(board_id),
            self.history.last_attempt(board_id),
            self.releases.get(board_id),
        )

    def suite_match(self, board_id: str) -> tuple[str | None, bool | None]:
        """(wanted tag, matches?) for the active suite, or (None, None)."""
        suite = self.suites.active
        if not suite:
            return None, None
        wanted = suite.wanted(board_id)
        if wanted is None:
            return None, None
        cur = self.history.current(board_id)
        return wanted, bool(cur and cur.tag == wanted)
