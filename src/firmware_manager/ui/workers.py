"""Background jobs so the UI never blocks on the network or a flash."""

from __future__ import annotations

import threading
import traceback
from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, Signal

from ..config import Board, Settings
from ..flasher import FlashCancelled, FlashError, FlashJob, NotConnected, make_flasher
from ..github import Asset, GitHubClient, Release
from ..history import History, sha256_file


class ReleasesSignals(QObject):
    done = Signal(str, list)   # board_id, releases
    failed = Signal(str, str)  # board_id, message


class ReleasesJob(QRunnable):
    def __init__(self, board: Board, settings: Settings):
        super().__init__()
        self.board, self.settings = board, settings
        self.signals = ReleasesSignals()

    def run(self) -> None:
        try:
            gh = GitHubClient(self.settings.github_token)
            rel = gh.list_releases(self.board.repo, self.settings.include_prereleases)
            self.signals.done.emit(self.board.id, rel)
        except Exception as exc:  # network errors, bad token, ...
            self.signals.failed.emit(self.board.id, str(exc))


class FlashSignals(QObject):
    log = Signal(str)
    progress = Signal(str, int)
    finished = Signal(bool, str)  # success, message


class FlashRun(QRunnable):
    """Download (if needed), flash, and record the result in the history."""

    def __init__(self, board: Board, settings: Settings, history: History,
                 release: Release | None = None, asset: Asset | None = None,
                 local_file: Path | None = None, build=None):
        super().__init__()
        self.build = build  # LocalBuild for a trackside build from a git repo
        self.board, self.settings, self.history = board, settings, history
        self.release, self.asset, self.local_file = release, asset, local_file
        self.signals = FlashSignals()
        self._cancel = threading.Event()
        self.not_connected = False  # the board never answered (unpowered / unplugged)

    # Reporter protocol ------------------------------------------------------
    def log(self, text: str) -> None:
        self.signals.log.emit(text)

    def progress(self, phase: str, percent: int) -> None:
        self.signals.progress.emit(phase, max(0, min(100, percent)))

    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def cancel(self) -> None:
        self._cancel.set()

    # ------------------------------------------------------------------------
    def run(self) -> None:
        started = datetime.now(timezone.utc)
        if self.release:
            tag = self.release.tag
        elif self.build and self.build.commit:
            tag = self.build.tag
        else:
            tag = f"local:{self.local_file.name if self.local_file else '?'}"
        asset_name = self.asset.name if self.asset else (self.local_file.name if self.local_file else "")
        sha = ""
        try:
            if self.local_file:
                fw = self.local_file
            else:
                assert self.release and self.asset
                self.log(f"Downloading {self.asset.name} from {self.board.repo} {self.release.tag}...")
                gh = GitHubClient(self.settings.github_token)
                fw = gh.download(self.board.repo, self.release, self.asset,
                                 progress=lambda p: self.progress("Downloading", p))
            sha = sha256_file(fw)
            self.log(f"SHA-256 {sha}")
            flasher = make_flasher(self.settings)
            flasher.flash(FlashJob(self.board, fw, self.settings), self)
        except NotConnected as exc:
            self.not_connected = True
            self._finish(False, str(exc), tag, asset_name, sha, started)
        except FlashCancelled as exc:
            self._finish(False, str(exc), tag, asset_name, sha, started)
        except FlashError as exc:
            self._finish(False, str(exc), tag, asset_name, sha, started)
        except Exception as exc:
            self.log(traceback.format_exc())
            self._finish(False, f"Unexpected error: {exc}", tag, asset_name, sha, started)
        else:
            what = self.build.describe() if self.build and self.build.commit else tag
            self._finish(True, f"{self.board.name} is now running {what}", tag, asset_name, sha, started)

    def _finish(self, ok, msg, tag, asset, sha, started) -> None:
        if not self.not_connected:  # nothing was written to a board that never answered
            try:
                self.history.record(self.board.id, tag, asset, sha, self.settings.transport,
                                    self.settings.backend, ok, msg, started,
                                    self.build.dumps() if self.build and self.build.commit else "")
            except Exception as exc:
                msg += f" (could not save history: {exc})"
        self.log(("OK: " if ok else "FAILED: ") + msg)
        self.signals.finished.emit(ok, msg)


class CallSignals(QObject):
    done = Signal(object)
    failed = Signal(object)  # the exception


class CallJob(QRunnable):
    """Run any function in the thread pool and report back on the UI thread."""

    def __init__(self, fn, *args, **kwargs):
        super().__init__()
        self.fn, self.args, self.kwargs = fn, args, kwargs
        self.signals = CallSignals()

    def run(self) -> None:
        try:
            result = self.fn(*self.args, **self.kwargs)
        except Exception as exc:
            self.signals.failed.emit(exc)
        else:
            self.signals.done.emit(result)
