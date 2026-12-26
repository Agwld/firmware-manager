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
            if not builds:   # no firmware workflow: still list each branch's commits
                try:
                    builds = gh.list_commits(self.board.repo)
                except Exception:
                    builds = []
            self.signals.done.emit(self.board.id, merge_builds(rel, builds))
        except Exception as exc:  # network errors, bad token, ...
            import requests

            if isinstance(exc, (requests.ConnectionError, requests.Timeout)):
                msg = "GitHub unreachable. No internet connection."   # not a page of urllib3
            else:
                msg = str(exc)
            self.signals.failed.emit(self.board.id, msg)


WRITE_PHASES = {"Erasing", "Programming", "Verifying"}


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
        self.wrote = False          # erasing or writing started: the board's firmware changed

    # Reporter protocol ------------------------------------------------------
    def log(self, text: str) -> None:
        self.signals.log.emit(text)

    def progress(self, phase: str, percent: int) -> None:
        if phase in WRITE_PHASES:
            self.wrote = True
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
                self.log("Fetching the stored firmware file from the shared repo…")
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
            clash = bootloader_clash(load(fw)) if self.settings.transport != "stlink" else None
            if clash:   # checked before connecting: nothing is erased
                self.untouched = True
                raise FlashError(clash)
            flasher = make_flasher(self.settings)
            from ..bus import BUS_LOCK
            if not BUS_LOCK.acquire(timeout=5):   # a bus check holds the adapter for well under a second
                self.untouched = True
                raise FlashError("The CAN adapter is busy. Try again.")
            try:
                flasher.flash(FlashJob(self.board, fw, self.settings), self)
            finally:
                BUS_LOCK.release()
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
        # Only record what changed the board. A failed download, a file the bootloader refused,
        # or a cancel before erasing leaves it as it was, and a "failed" record would say otherwise.
        if ok or (self.wrote and not (self.not_connected or self.untouched)):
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


class BootloaderRun(QRunnable):
    """Install the bootloader on a board over an ST-Link: read the chip type, pick the
    bootloader for that chip, add the board's settings block, erase the chip and write it."""

    def __init__(self, board: Board, settings: Settings, history: History, bootloaders, fetch):
        super().__init__()
        self.board, self.settings, self.history = board, settings, history
        self.bootloaders = bootloaders   # BootloaderStore
        self.fetch = fetch               # image hash -> local Path (may download; worker thread)
        self.signals = FlashSignals()
        self._cancel = threading.Event()
        self.not_connected = False
        self.untouched = False
        self.image_hash, self.device = "", 0   # which bootloader went on, and the chip

    def log(self, text: str) -> None:
        self.signals.log.emit(text)

    def progress(self, phase: str, percent: int) -> None:
        self.signals.progress.emit(phase, max(0, min(100, percent)))

    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        keep_awake(True)
        try:
            self._run()
        finally:
            keep_awake(False)

    def _run(self) -> None:
        from ..bootloaders import FAMILIES, install_image
        from ..github import cache_dir
        from ..image import ImageError, write_srec

        started = datetime.now(timezone.utc)
        tag, asset, sha = "bootloader:?", "", ""
        simulated = self.settings.backend == "simulated"
        try:
            if simulated:
                from ..flasher.simulated import SimulatedFlasher
                dev = 0x449
                self.log(f"[simulated] Chip: {FAMILIES[dev]}")
            else:
                from ..flasher.stlink import StLinkFlasher
                flasher = StLinkFlasher(self.settings)
                self.progress("Connecting", 0)
                dev, name = flasher.device(self)
                self.log(f"Chip: {name} (device 0x{dev:03X})")
            bl = self.bootloaders.for_device(dev)
            if bl is None:
                self.untouched = True
                raise FlashError(f"No bootloader for {FAMILIES.get(dev, f'device 0x{dev:03X}')}. "
                                 "Add one on the Bootloaders page.")
            tag, asset = f"bootloader:{bl.file}", bl.file
            self.image_hash, self.device = bl.image, dev
            self.log(f"Fetching {bl.file}…")
            src = self.fetch(bl.image)
            try:
                segs = install_image(src, self.board)
            except (ImageError, ValueError) as exc:
                self.untouched = True
                raise FlashError(str(exc))
            out = cache_dir() / "converted"
            out.mkdir(parents=True, exist_ok=True)
            image = write_srec(segs, out / f"bootloader-{self.board.id}.srec")
            sha = sha256_file(image)
            self.log(f"Settings block: CMD 0x{self.board.can.tx_id:X}, RESP 0x{self.board.can.rx_id:X}, "
                     "CAN pins and bitrate detected by the bootloader")
            if simulated:
                SimulatedFlasher().flash(FlashJob(self.board, image, self.settings), self)
            else:
                flasher.install_bootloader(image, self, dev)
        except NotConnected as exc:
            self.not_connected = True
            self._finish(False, str(exc), tag, asset, sha, started)
        except FlashError as exc:
            self._finish(False, str(exc), tag, asset, sha, started)
        except Exception as exc:
            self.log(traceback.format_exc())
            self._finish(False, f"Unexpected error: {exc}", tag, asset, sha, started)
        else:
            self._finish(True, f"Bootloader installed on {self.board.name}. No application on the board.",
                         tag, asset, sha, started)

    def _finish(self, ok, msg, tag, asset, sha, started) -> None:
        if not (self.not_connected or self.untouched):
            try:
                import json
                build = json.dumps({"source": "bootloader", "image": self.image_hash,
                                    "note": f"0x{self.device:03X}"}) if self.image_hash else ""
                self.history.record(self.board.id, tag, asset, sha, "stlink", self.settings.backend, ok, msg,
                                    started, build)
            except Exception as exc:
                msg += f" (could not save history: {exc})"
        self.log(("OK: " if ok else "FAILED: ") + msg)
        self.signals.finished.emit(ok, msg)
