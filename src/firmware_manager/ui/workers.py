"""Background jobs so the UI never blocks on the network or a flash."""

from __future__ import annotations

import threading
import traceback
from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, Signal

from ..config import Board, Settings
from ..flasher import FlashCancelled, FlashError, FlashJob, NotConnected, make_flasher
from ..github import Asset, GitHubClient, Release, merge_builds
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
            rel = gh.list_releases(self.board.repo)   # all of them: the list hides what Settings says to
            try:   # CI builds of every commit; a repo without the workflow just has none
                builds = gh.list_builds(self.board.repo)
            except Exception:
                builds = []
            self.signals.done.emit(self.board.id, merge_builds(rel, builds))
        except Exception as exc:  # network errors, bad token, ...
            import requests

            if isinstance(exc, (requests.ConnectionError, requests.Timeout)):
                msg = "Can't reach GitHub. Check the internet connection."   # not a page of urllib3
            else:
                msg = str(exc)
            self.signals.failed.emit(self.board.id, msg)


class FlashSignals(QObject):
    log = Signal(str)
    progress = Signal(str, int)
    finished = Signal(bool, str)  # success, message


class FlashRun(QRunnable):
    """Download (if needed), flash, and record the result in the history."""

    def __init__(self, board: Board, settings: Settings, history: History,
                 release: Release | None = None, asset: Asset | None = None,
                 local_file: Path | None = None, build=None, tag: str | None = None, fetch=None):
        super().__init__()
        self.fetch = fetch  # callable returning the file, run on the worker (a package's local build)
        self.build = build  # LocalBuild provenance (see localbuild.py); made for CI builds too
        self.tag = tag      # name to record, when the caller already knows it
        self.board, self.settings, self.history = board, settings, history
        self.release, self.asset, self.local_file = release, asset, local_file
        self.signals = FlashSignals()
        self._cancel = threading.Event()
        self.not_connected = False  # the board never answered (unpowered / unplugged)
        self.untouched = False      # refused before connecting (e.g. a build over the bootloader)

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
        keep_awake(True)   # a laptop that sleeps mid-write leaves the board in its bootloader
        try:
            self._run()
        finally:
            keep_awake(False)

    def _run(self) -> None:
        started = datetime.now(timezone.utc)
        if self.tag:
            tag = self.tag
        elif self.release:
            tag = self.release.tag
        elif self.build and self.build.commit:
            tag = self.build.tag
        else:
            tag = f"local:{self.local_file.name if self.local_file else '?'}"
        asset_name = self.asset.name if self.asset else (self.local_file.name if self.local_file else "")
        sha = ""
        try:
            if self.fetch is not None:
                self.log("Fetching the kept firmware file from the shared repo...")
                self.local_file = fw = self.fetch()
                asset_name = fw.name
            elif self.local_file:
                fw = self.local_file
            else:
                assert self.release and self.asset
                self.log(f"Downloading {self.asset.name} from {self.board.repo} {self.release.tag}...")
                gh = GitHubClient(self.settings.github_token)
                fw = gh.download(self.board.repo, self.release, self.asset,
                                 progress=lambda p: self.progress("Downloading", p))
            sha = sha256_file(fw)
            self.log(f"SHA-256 {sha}")
            if self.release and self.release.commit and self.build is None:
                from ..image import hash_file
                from ..localbuild import LocalBuild
                self.build = LocalBuild("ci", self.release.commit, self.release.branch, image=hash_file(fw))
            from ..image import as_srec
            from ..github import cache_dir
            fw = as_srec(fw, cache_dir() / "converted")   # .hex / .elf -> .srec for the bootloader
            from ..image import bootloader_clash, load
            clash = bootloader_clash(load(fw))
            if clash:   # checked before connecting: nothing is erased
                self.untouched = True
                raise FlashError(clash)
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
            what = self.build.describe() if self.build and self.build.source == "local" else tag
            self._finish(True, f"{self.board.name} is now running {what}", tag, asset_name, sha, started)

    def _finish(self, ok, msg, tag, asset, sha, started) -> None:
        if not (self.not_connected or self.untouched):  # nothing was written: nothing to record
            try:
                self.history.record(self.board.id, tag, asset, sha, self.settings.transport,
                                    self.settings.backend, ok, msg, started,
                                    self.build.dumps() if self.build else "")
            except Exception as exc:
                msg += f" (could not save history: {exc})"
        self.log(("OK: " if ok else "FAILED: ") + msg)
        self.signals.finished.emit(ok, msg)


class CallSignals(QObject):
    done = Signal(object)
    failed = Signal(object)  # the exception


def keep_awake(on: bool) -> None:
    """Stop Windows sleeping (on battery at the track) while this thread programs a board."""
    import sys

    if sys.platform != "win32":
        return
    try:
        import ctypes

        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0))
    except Exception:
        pass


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
