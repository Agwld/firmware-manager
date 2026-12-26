"""Shared application state, with signals the pages listen to."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QThreadPool, QTimer, Signal

from ..config import (
    Board, Settings, boards_from_text, boards_to_text, load_boards, save_boards, user_boards_file,
)
from ..github import Release
from ..history import History
from ..libraries import LibraryStore
from ..sharedstate import BOARDS_PATH, BOOTLOADERS_PATH, LIBRARIES_PATH, PACKAGES_PATH, TEAM_PATH, ConflictError, StateRepo, SyncResult
from ..status import BoardStatus, compute_status
from ..packages import IMAGE, PackageStore
from . import terms
from .workers import CallJob, ReleasesJob

SYNC_INTERVAL_MS = 5 * 60 * 1000
RELEASES_INTERVAL_MS = 10 * 60 * 1000   # look for new builds now and then, so nobody has to
BUILDING_POLL_MS = 60 * 1000            # while GitHub builds a commit, look every minute
_FRIENDLY = {BOARDS_PATH: "the board list", PACKAGES_PATH: f"the {terms.sets_}", LIBRARIES_PATH: "tools and libraries",
             BOOTLOADERS_PATH: "the bootloaders", TEAM_PATH: "the team list"}
BUS_INTERVAL_MS = 10 * 1000


class AppState(QObject):
    boards_changed = Signal()
    releases_changed = Signal(str)   # board_id
    history_changed = Signal(str)    # board_id
    packages_changed = Signal()
    message = Signal(str)            # status bar text
    sync_status = Signal(str)        # short text for the toolbar
    libraries_changed = Signal()     # list or "used by" info changed
    bus_changed = Signal()           # adapters or boards on the bus changed
    bootloaders_changed = Signal()
    team_changed = Signal()          # the team list or who is signed in changed: re-check permissions

    def __init__(self, settings: Settings | None = None, history: History | None = None,
                 packages: PackageStore | None = None, boards: list[Board] | None = None,
                 libraries: LibraryStore | None = None, bootloaders=None, team=None):
        super().__init__()
        from ..bootloaders import BootloaderStore
        from ..team import TeamStore
        self.bootloaders = bootloaders or BootloaderStore()
        self.team = team if team is not None else TeamStore()
        self.settings = settings or Settings.load()
        self.history = history or History()
        self.packages = packages or PackageStore()
        self.libraries = libraries or LibraryStore()
        self.library_info: dict = {}
        self.library_unlisted: dict = {}   # repo -> board ids: submodules of boards not in the list
        self.library_error: str | None = None
        self.boards: list[Board] = boards if boards is not None else load_boards()
        self.releases: dict[str, list[Release] | None] = {}
        self.release_errors: dict[str, str] = {}
        self.releases_saved: dict[str, datetime] = {}   # board_id -> when its list was last fetched
        self._from_disk: set[str] = set()   # lists loaded from last time: old news isn't announced
        self._load_cached_releases()
        self.loading: set[str] = set()
        self.pool = QThreadPool.globalInstance()
        self._jobs: set = set()  # keep python wrappers alive while running
        self._syncing = False
        self._sync_again = False
        self.last_sync: datetime | None = None
        self.sync_error: str | None = None
        self.sync_offline = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.sync)
        self.timer.start(SYNC_INTERVAL_MS)
        self._quiet: set[str] = set()   # boards refreshed by a timer: no message if GitHub can't be reached
        self.rel_timer = QTimer(self)
        self.rel_timer.timeout.connect(lambda: self.refresh_releases(quiet=True))
        self.rel_timer.start(RELEASES_INTERVAL_MS)
        self.build_timer = QTimer(self)
        self.build_timer.timeout.connect(self._poll_building)
        self.build_timer.start(BUILDING_POLL_MS)
        # live view of the bus ------------------------------------------------
        self.adapters: list | None = None      # plugged-in adapters, None = can't tell
        self.reported: dict = {}               # board_id -> bus.Reported, from the last probe
        self.bus_error: str | None = None      # why the last probe couldn't run
        self.probed = False                    # a probe has run successfully at least once
        self.answered_ever: set[str] = self._load_answered()
        self.busy = lambda: False              # set by the main window: True while flashing
        self._probing = False
        self.bus_timer = QTimer(self)
        self.bus_timer.timeout.connect(self._bus_tick)
        self._bus_ticks = 0
        self.bus_timer.start(BUS_INTERVAL_MS)

    # boards ------------------------------------------------------------------
    def board(self, board_id: str) -> Board | None:
        return next((b for b in self.boards if b.id == board_id), None)

    def set_boards(self, boards: list[Board]) -> None:
        save_boards(boards)
        self.boards = boards
        self.boards_changed.emit()
        self._push_shared("boards", BOARDS_PATH, boards_to_text(boards), "Update board list")

    def libraries_edited(self, what: str = "Update tools and libraries") -> None:
        self.libraries.save()
        self.libraries_changed.emit()
        self._push_shared("libraries", LIBRARIES_PATH, self.libraries.dumps(), what)
        self.refresh_libraries()

    def board_device(self, board_id: str) -> int | None:
        """The board's chip (DBGMCU device ID): read at its last bootloader install, else from its
        MCU name, else the only chip there is a bootloader for."""
        from ..bootloaders import device_for_mcu, installed

        dev = installed(self.history.last_bootloader(board_id))[1]
        if dev is not None:
            return dev
        board = self.board(board_id)
        dev = device_for_mcu(board.mcu) if board else None
        if dev is None and len(self.bootloaders.items) == 1:
            dev = self.bootloaders.items[0].device_id
        return dev

    def bootloader_state(self, board_id: str) -> tuple[str, object]:
        """("none" | "outdated" | "current" | "unknown", the bootloader file for its chip or None).
        none: never had a bootloader installed and never programmed over a bootloader link.
        unknown: programmed over CAN etc., so it has one, but not installed by the app."""
        from ..bootloaders import installed

        dev = self.board_device(board_id)
        bl = self.bootloaders.for_device(dev) if dev is not None else None
        last = self.history.last_bootloader(board_id)
        if last is None:
            via = {r.transport for r in self.history.for_board(board_id) if r.success}
            return ("unknown" if via - {"stlink", "external"} else "none"), bl
        image = installed(last)[0]
        if bl is not None and image and image != bl.image:
            return "outdated", bl
        return "current", bl

    # team and roles ----------------------------------------------------------------
    @property
    def role(self) -> str:
        return self.team.role_of(self.settings.github_user if self.settings.github_token else "")

    def can(self, perm: str) -> bool:
        """Whether the person using this copy may do it: "program" or "admin" (see team.PERMS)."""
        from ..team import allowed
        return allowed(self.role, perm)

    def team_edited(self, what: str = "Update team") -> None:
        self.team.save()
        self.team_changed.emit()
        self._push_shared("team", TEAM_PATH, self.team.dumps(), what)

    def bootloaders_edited(self, what: str = "Update bootloaders") -> None:
        self.bootloaders.save()
        self.bootloaders_changed.emit()
        self._push_shared("bootloaders", BOOTLOADERS_PATH, self.bootloaders.dumps(), what)

    def library_refs(self) -> dict:
        """board id -> (commit, label): where to read each board repo's submodules. The commit on
        the car when it's known, else the newest build; boards with neither use their default
        branch."""
        from ..localbuild import LocalBuild, resolve

        out = {}
        for b in self.boards:
            cur = self.history.current(b.id)
            if cur is not None:
                build = LocalBuild.loads(cur.build)
                _state, rel = resolve(build, self.releases.get(b.id))
                rel = rel or self.find_release(b.id, cur.tag)
                commit = (rel.commit if rel is not None else "") or (build.commit if build else "")
                if commit:
                    out[b.id] = (commit, "on the car")
                    continue
            newest = next((r for r in self.releases.get(b.id) or [] if r.commit), None)
            if newest is not None:
                out[b.id] = (newest.commit, "newest build")
        return out

    def refresh_libraries(self) -> None:
        """Latest commit of each library and which boards use it (background)."""
        from ..github import GitHubClient
        from ..libraries import fetch_info

        libs, boards, token = list(self.libraries.libraries), list(self.boards), self.settings.github_token
        refs = self.library_refs()

        def done(scan):
            self.library_info, self.library_unlisted, self.library_error = scan.infos, scan.unlisted, None
            self.libraries_changed.emit()

        def failed(exc):
            self.library_error = str(exc)
            self.libraries_changed.emit()

        self._run(lambda: fetch_info(GitHubClient(token), libs, boards, refs), done, failed)

    def packages_edited(self, what: str = "Update packages") -> None:
        self.packages.save()
        self.packages_changed.emit()
        self._push_shared("packages", PACKAGES_PATH, self.packages.dumps(), what)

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
        if not self.settings.github_token:   # nothing to try until someone signs in
            self._emit_sync_status()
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
        if res.packages_text is not None:
            try:
                self.packages.loads(res.packages_text)
                self.packages.save()
                self.packages_changed.emit()
                self.keep_offline()   # someone's new package: have its files for the track
            except (ValueError, TypeError) as exc:
                self.message.emit(f"Shared packages.json is invalid, kept local copy: {exc}")
        if res.libraries_text is not None:
            try:
                self.libraries.loads(res.libraries_text)
                self.libraries.save()
                self.libraries_changed.emit()
            except (ValueError, TypeError) as exc:
                self.message.emit(f"Shared libraries.json is invalid, kept local copy: {exc}")
        if res.team_text is not None:
            try:
                self.team.loads(res.team_text)
                self.team.save()
                self.team_changed.emit()
            except (ValueError, TypeError, AttributeError) as exc:
                self.message.emit(f"Shared team.json is invalid, kept local copy: {exc}")
        if res.bootloaders_text is not None:
            try:
                self.bootloaders.loads(res.bootloaders_text)
                self.bootloaders.save()
                self.bootloaders_changed.emit()
            except (ValueError, TypeError) as exc:
                self.message.emit(f"Shared bootloaders.json is invalid, kept local copy: {exc}")
        if res.imported or res.uploaded:
            for b in self.boards:
                self.history_changed.emit(b.id)
            parts = []
            if res.imported:
                parts.append(f"{res.imported} programming record(s) from the team")
            if res.uploaded:
                parts.append(f"uploaded {res.uploaded}")
            self.message.emit("Synced: " + ", ".join(parts))
        for e in res.errors:
            self.message.emit(e)
        # First PC to use an empty state repo seeds it with its local copy.
        if BOARDS_PATH in res.missing:
            self._push_shared("boards", BOARDS_PATH, boards_to_text(self.boards), "Add board list")
        if LIBRARIES_PATH in res.missing:
            self._push_shared("libraries", LIBRARIES_PATH, self.libraries.dumps(), "Add tools and libraries")
        if PACKAGES_PATH in res.missing:
            self._push_shared("packages", PACKAGES_PATH, self.packages.dumps(), "Add packages")
        self._emit_sync_status()
        if self._sync_again:
            self._sync_again = False
            self.sync()

    def _on_sync_failed(self, exc: Exception) -> None:
        import requests

        self._syncing = False
        self.sync_error = str(exc) or type(exc).__name__
        # no connection at all reads as Offline; anything GitHub answered is a sync failure
        self.sync_offline = isinstance(exc, (requests.ConnectionError, requests.Timeout))
        self._emit_sync_status()
        if self._sync_again:
            self._sync_again = False

    def _emit_sync_status(self) -> None:
        pending = len(self.history.unsynced()) if self.shared else 0
        if self.shared and not self.settings.github_token:
            text = "Sign in to GitHub to sync" + (f" · {pending} waiting" if pending else "")
        elif self.sync_error:
            text = ("Offline" if self.sync_offline else "Sync failed") + (f" · {pending} waiting" if pending else "")
        elif self.last_sync:
            text = f"Synced {self.last_sync:%H:%M}" + (f" · {pending} waiting" if pending else "")
        else:
            text = "Not synced yet"
        self.sync_status.emit(text)

    def _push_shared(self, key: str, path: str, text: str, message: str) -> None:
        """Upload a shared file. One upload per file at a time: an edit made while the last one is
        still going waits and goes up after it (two at once would refuse each other)."""
        if not self.shared:
            return
        pushing = self.__dict__.setdefault("_pushing", {})   # path -> next (key, text, message) or None
        if path in pushing:
            pushing[path] = (key, text, message)
            return
        pushing[path] = None
        repo = self._repo()

        def next_one() -> None:
            queued = pushing.pop(path, None)
            if queued:
                q_key, q_text, q_message = queued
                self._push_shared(q_key, path, q_text, q_message)

        def failed(exc: Exception) -> None:
            pushing.pop(path, None)   # don't send a queued edit on top of someone else's
            what = _FRIENDLY.get(path, path)
            if isinstance(exc, ConflictError):
                self.message.emit(f"Edit conflict: {what} changed on another PC. Their version is loaded; "
                                  "reapply the change.")
                self.sync()
            else:
                self.message.emit(f"Upload of {what} failed: {exc}")

        def done(_r) -> None:
            self.message.emit(f"Shared {path} updated")
            next_one()

        self._run(lambda: repo.push_file(key, path, text, message), done, failed)

    def save_binary(self, image_hash: str, path) -> None:
        """Keep a local build's exact file: a copy on this PC (works offline at the track) and one
        in the shared repo, so a package that includes it can always be loaded again."""
        import shutil

        from ..github import cache_dir

        kept = cache_dir() / "kept" / f"{image_hash}{Path(path).suffix.lower()}"
        if not kept.exists():
            try:
                kept.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, kept)
            except OSError:
                pass
        if not self.shared:
            return
        repo = self._repo()
        self._run(lambda: repo.save_binary(image_hash, path), lambda _r: None,
                  lambda exc: self.message.emit(f"Firmware file upload to the shared repo failed: {exc}"))

    # releases ----------------------------------------------------------------
    def refresh_releases(self, board_id: str | None = None, quiet: bool = False) -> None:
        targets = [self.board(board_id)] if board_id else list(self.boards)
        for b in targets:
            if b is None or b.id in self.loading:
                continue
            self.loading.add(b.id)
            if quiet:
                self._quiet.add(b.id)
            job = ReleasesJob(b, self.settings)
            job.signals.done.connect(self._on_releases)
            job.signals.failed.connect(self._on_releases_failed)
            job.setAutoDelete(False)
            self._jobs.add(job)   # dropped when it reports: Qt still runs it until then
            job.signals.done.connect(lambda *_a, j=job: self._jobs.discard(j))
            job.signals.failed.connect(lambda *_a, j=job: self._jobs.discard(j))
            self.pool.start(job)
            self.releases_changed.emit(b.id)

    def _poll_building(self) -> None:
        """Boards with a commit GitHub is still building or checking: look again."""
        from ..github import BUILDING, CHECKS_RUNNING

        for bid, rels in list(self.releases.items()):
            if any(r.checks in (BUILDING, CHECKS_RUNNING) for r in (rels or [])[:20]):   # recent ones only
                self.refresh_releases(bid, quiet=True)

    def _announce_builds(self, board_id: str, old: list, new: list) -> None:
        """Say when a commit someone may be waiting for has finished building on GitHub."""
        from ..github import BUILD_FAILED, BUILDING

        was = {r.commit for r in old or [] if r.checks == BUILDING and r.commit}
        b = self.board(board_id)
        for r in new:
            if r.commit in was and r.checks != BUILDING:
                name = b.name if b else board_id
                self.message.emit(f"{name}: build {r.tag} failed on GitHub." if r.checks == BUILD_FAILED
                                  else f"{name}: build {r.tag} ready.")

    def _on_releases(self, board_id: str, releases: list) -> None:
        if board_id not in self._from_disk:
            self._announce_builds(board_id, self.releases.get(board_id), releases)
        self._from_disk.discard(board_id)
        self._quiet.discard(board_id)
        self.loading.discard(board_id)
        self.releases[board_id] = releases
        self.release_errors.pop(board_id, None)
        self.releases_saved[board_id] = datetime.now()   # when the list was last fetched
        self._save_cached_releases(board_id, releases)
        self.releases_changed.emit(board_id)
        self.keep_offline()

    def _on_releases_failed(self, board_id: str, msg: str) -> None:
        self.loading.discard(board_id)
        self.release_errors[board_id] = msg
        self.releases.setdefault(board_id, None)
        quiet = board_id in self._quiet
        self._quiet.discard(board_id)
        if board_id not in self.releases_saved and not quiet:   # with a saved list the page says it's offline
            self.message.emit(msg)
        self.releases_changed.emit(board_id)

    # offline -------------------------------------------------------------------
    @staticmethod
    def _releases_dir() -> Path:
        from ..github import cache_dir

        return cache_dir() / "releases"

    def _save_cached_releases(self, board_id: str, releases: list) -> None:
        from ..github import releases_to_json

        try:
            d = self._releases_dir()
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{board_id}.json").write_text(releases_to_json(releases), encoding="utf-8")
        except (OSError, TypeError, ValueError):
            pass

    def _load_cached_releases(self) -> None:
        """Show the versions lists from last time until GitHub answers, or with no internet."""
        from ..github import releases_from_json

        for b in self.boards:
            f = self._releases_dir() / f"{b.id}.json"
            try:
                self.releases[b.id] = releases_from_json(f.read_text(encoding="utf-8"))
                self._from_disk.add(b.id)
                self.releases_saved[b.id] = datetime.fromtimestamp(f.stat().st_mtime)
            except (OSError, ValueError, TypeError, KeyError):
                continue

    def offline_files(self) -> list[tuple]:
        """What to have on this PC for the track: each package's files and what's on the car.
        (board, release or None, image hash or None)."""
        out, seen = [], set()
        for package in self.packages.packages:
            for bid in package.boards():
                b = self.board(bid)
                entry = package.wanted(bid)
                if not b or (bid, entry) in seen:
                    continue
                seen.add((bid, entry))
                if entry.startswith(IMAGE):
                    out.append((b, None, entry[len(IMAGE):]))
                    continue
                rel = self.find_release(bid, entry)
                if rel is not None and rel.pick_asset(b.asset):
                    out.append((b, rel, package.images.get(bid)))
                elif package.images.get(bid):
                    out.append((b, None, package.images[bid]))
        return out

    def ready_offline(self, package) -> bool:
        """Every file the package needs is on this PC, so it loads with no internet."""
        from ..github import is_cached

        for bid in package.boards():
            b, entry = self.board(bid), package.wanted(bid)
            if b is None:
                continue
            if entry.startswith(IMAGE):
                if self._kept(entry[len(IMAGE):]) is None:
                    return False
                continue
            rel = self.find_release(bid, entry)
            asset = rel.pick_asset(b.asset) if rel else None
            kept = package.images.get(bid)
            if not ((asset is not None and is_cached(b.repo, rel, asset)) or (kept and self._kept(kept))):
                return False
        return bool(package.boards())

    def keep_package(self, package) -> None:
        """Keep the exact file of every GitHub build in a package, by its image hash: on this PC
        and in the shared repo. GitHub deletes CI build files after 90 days and only lists recent
        builds, so without this an older package would stop loading."""
        todo = []
        for bid in package.boards():
            b, entry = self.board(bid), package.wanted(bid)
            if not b or entry.startswith(IMAGE) or package.images.get(bid):
                continue
            rel = self.find_release(bid, entry)
            asset = rel.pick_asset(b.asset) if rel else None
            if asset is not None:
                todo.append((b, rel, asset))
        if not todo:
            return
        token, package_id = self.settings.github_token, package.id

        def work():
            from ..github import GitHubClient
            from ..image import hash_file

            gh, kept = GitHubClient(token), {}
            for b, rel, asset in todo:
                try:
                    path = gh.download(b.repo, rel, asset)
                    kept[b.id] = (hash_file(path), path)
                except Exception:   # offline: the next save, or the next time it's loaded, tries again
                    continue
            return kept

        def done(kept: dict):
            s = self.packages.get(package_id)
            if s is None or not kept:
                return
            for bid, (digest, path) in kept.items():
                self.save_binary(digest, path)
                s.images[bid] = digest
            self.packages_edited(f"Keep the files of {terms.set_} {s.name}")

        self._run(work, done, lambda _e: None)

    def keep_offline(self) -> None:
        """Download, in the background, every file a package needs, so packages load at the track
        with no internet. Files already here are skipped (GitHub is only asked for missing ones)."""
        if getattr(self, "_keeping", False):
            return
        todo = self.offline_files()
        if not todo:
            return
        token, self._keeping = self.settings.github_token, True

        def work():
            from ..github import GitHubClient

            gh, done = GitHubClient(token), 0
            for b, rel, image in todo:
                try:
                    if rel is not None:
                        gh.download(b.repo, rel, rel.pick_asset(b.asset))
                    elif image:
                        self.fetch_binary(image)
                    done += 1
                except Exception:   # offline, or not signed in: try again next time
                    continue
            return done

        def finished(_r=None):
            self._keeping = False

        self._run(work, finished, finished)

    # status ------------------------------------------------------------------
    # bus ---------------------------------------------------------------------
    def _answered_path(self):
        from ..config import user_data_dir

        return user_data_dir() / "bus.json"

    def _load_answered(self) -> set[str]:
        import json

        try:
            return set(json.loads(self._answered_path().read_text(encoding="utf-8")).get("answered", []))
        except (OSError, ValueError):
            return set()

    def detect_adapters(self) -> None:
        from ..bus import detect_adapters

        def done(found):
            if found != self.adapters:   # quiet when nothing changed
                self.adapters = found
                self.bus_changed.emit()

        self._run(detect_adapters, done, lambda _e: None)

    def _bus_tick(self) -> None:
        """Every 10 s: ask the boards what they run; every 30 s also look for adapters again, so
        one plugged in after the app started is picked up."""
        self._bus_ticks += 1
        if self._bus_ticks % 3 == 0 and not self.busy():
            self.detect_adapters()
        self.probe()

    def probe(self) -> None:
        """Ask the boards on the bus what they run (CAN only, never during a flash)."""
        if self._probing or self.busy() or self.settings.transport != "can":
            return
        from ..bus import discover

        self._probing = True
        boards = list(self.boards)

        def done(found: dict):
            self._probing = False
            self.apply_probe(found)

        def failed(exc):
            from ..bus import BusBusy
            self._probing = False
            if isinstance(exc, BusBusy):   # programming has the adapter: keep what we knew
                return
            self.reported, self.bus_error = {}, str(exc)
            self.bus_changed.emit()

        self._run(lambda: discover(self.settings, boards), done, failed)

    def apply_probe(self, found: dict) -> None:
        self.reported, self.bus_error, self.probed = found, None, True
        if not set(found) <= self.answered_ever:
            import json

            self.answered_ever |= set(found)
            try:
                self._answered_path().write_text(json.dumps({"answered": sorted(self.answered_ever)}))
            except OSError:
                pass
        self.bus_changed.emit()

    def presence(self, board_id: str) -> str:
        """'online', 'offline' (answered before, silent now) or 'unknown'."""
        if board_id in self.reported:
            return "online"
        if self.probed and self.bus_error is None and board_id in self.answered_ever:
            return "offline"
        return "unknown"

    def describe(self, rec) -> tuple[str, str, str]:
        """(name, hover text, state) for a recorded flash, resolved against the builds we know
        now: a CI build tagged since shows its tag, a clean local build that matches CI's build
        of its commit shows that build. state: "" / "ci" / "modified" / "pending" /
        "untrackable" / "unknown"."""
        from ..localbuild import LABELS, LocalBuild, explain, resolve

        if rec.tag.startswith("bootloader:"):
            return "Bootloader " + rec.tag[len("bootloader:"):], "", ""
        build = LocalBuild.loads(rec.build)
        state, rel = resolve(build, self.releases.get(rec.board_id))
        if rel is not None:
            return rel.tag, getattr(rel, "tooltip", ""), state
        if state in LABELS:
            return LABELS[state], explain(state, build), state
        if rec.tag.startswith("local:"):
            return "file " + rec.tag[len("local:"):], "", "unknown"
        rel = self.find_release(rec.board_id, rec.tag)   # e.g. recorded by commit, tagged since
        if rel is not None:
            return rel.tag, getattr(rel, "tooltip", ""), "ci"
        return rec.tag, "", state

    def current(self, board_id: str):
        """The last successful flash, with its tag replaced by what it resolves to now
        (see describe). Unresolved local builds keep their "local:" tag."""
        from dataclasses import replace

        cur = self.history.current(board_id)
        if not cur:
            return None
        name, _tip, state = self.describe(cur)
        if state == "ci" and name != cur.tag:
            return replace(cur, tag=name)
        return cur

    def local_state(self, board_id: str) -> str:
        """Why the board isn't on a known build: "modified", "pending", "untrackable",
        "unknown", or "" when it is (or nothing was recorded)."""
        cur = self.history.current(board_id)
        if not cur:
            return ""
        _n, _t, state = self.describe(cur)
        return "" if state in ("", "ci") and not cur.tag.startswith("local:") else (state or "unknown")

    def off_tool(self, board_id: str) -> bool:
        """The board runs something other than what the records say (e.g. flashed with an ST-Link)."""
        rep = self.reported.get(board_id)
        cur = self.current(board_id)
        if not rep:
            return False
        if not cur:
            return True
        if cur.tag.startswith("local:"):
            return False  # a local build: no version to compare against
        return not rep.matches(cur.tag)

    def version_on_car(self, board_id: str) -> str | None:
        """What the board runs: its own answer when it gave one, else the last recorded flash."""
        rep = self.reported.get(board_id)
        if rep:
            return rep.version
        cur = self.current(board_id)
        return cur.tag if cur else None

    def status(self, board_id: str) -> BoardStatus:
        return compute_status(
            self.current(board_id),
            self.history.last_attempt(board_id),
            self.releases.get(board_id),
        )

    def visible_releases(self, board_id: str) -> list:
        """What the versions list shows: every release and CI build, newest first."""
        return self.releases.get(board_id) or []

    def find_release(self, board_id: str, name: str):
        """The build or release a package refers to. Packages store names, and a build's name
        changes when it's tagged, so also look it up by its old date name or commit hash."""
        if not name:
            return None
        rels = self.releases.get(board_id) or []
        for r in rels:
            if r.tag == name:
                return r
        for r in rels:
            if r.date_name and r.date_name == name:
                return r
            if len(name) >= 7 and r.commit and r.commit.startswith(name):
                return r
        return None

    # packages ------------------------------------------------------------------
    def entry_matches(self, board_id: str, entry: str) -> bool:
        """Whether the board is on a package's entry: a CI build or release by commit, or a local
        build by its exact image hash."""
        from ..localbuild import LocalBuild
        from ..packages import IMAGE

        if entry.startswith(IMAGE):
            cur = self.history.current(board_id)
            build = LocalBuild.loads(cur.build) if cur else None
            return bool(build and build.image == entry[len(IMAGE):])
        return self.runs(board_id, entry)

    def differs(self, package) -> list[str]:
        """Board ids the package would change."""
        return [bid for bid in package.boards() if self.board(bid) and not self.entry_matches(bid, package.wanted(bid))]

    def car_state(self):
        """("matches", package, []) when the car is in some package's state (the last saved or
        loaded one first), ("changed", last package, [board ids]) when it has moved on from the
        last one, or None when there are no packages."""
        packages = [s for s in self.packages.packages if s.boards()]
        last = self.packages.active
        for s in ([last] if last in packages else []) + [s for s in packages if s is not last]:
            if not self.differs(s):
                return "matches", s, []
        if last is not None:
            return "changed", last, self.differs(last)
        return ("other", None, []) if packages else None

    def local_builds(self) -> dict[str, list[tuple[str, str]]]:
        """Per board, the local builds that have been programmed (newest first), as package
        entries ("image:<hash>", label): their exact files are kept, so a package made after
        testing can include them."""
        from ..localbuild import LocalBuild
        from ..packages import IMAGE
        from .home import day

        out: dict[str, list[tuple[str, str]]] = {}
        seen = set()
        for rec in self.history.recent(5000):
            if not rec.success:
                continue
            build = LocalBuild.loads(rec.build)
            if not build or build.source == "ci" or not build.image or build.image in seen:
                continue
            name, _tip, state = self.describe(rec)
            if state == "ci":   # matched a CI build since: pick that from the builds instead
                continue
            seen.add(build.image)
            base = f" on {build.short}" if build.commit else ""
            who = f" · {rec.user}" if rec.user else ""
            out.setdefault(rec.board_id, []).append(
                (IMAGE + build.image, f"Local build{base} · {day(rec.finished_at)}{who}"))
        return out

    def export_package(self, package, dest) -> list[str]:
        """Write a zip with every board's firmware file in the package, plus manifest.json saying
        which board, build, commit and image hash each one is. Runs on a worker thread. Returns
        the boards that couldn't be included (with why)."""
        import json
        import zipfile

        from ..github import GitHubClient, _safe
        from ..image import hash_file
        from ..packages import IMAGE

        gh = GitHubClient(self.settings.github_token)
        manifest, missing = {"package": package.name, "made": package.created, "boards": []}, []
        with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
            for bid in package.boards():
                b = self.board(bid)
                if b is None:
                    continue
                entry, label = package.wanted(bid), package.label(bid)
                try:
                    if entry.startswith(IMAGE):
                        path, commit = self.fetch_binary(entry[len(IMAGE):]), self.build_for_image(
                            entry[len(IMAGE):]).commit
                    else:
                        rel = self.find_release(bid, entry)
                        asset = rel.pick_asset(b.asset) if rel else None
                        if asset is None:
                            raise RuntimeError("build not found" if rel is None else "no firmware file")
                        path, commit, label = gh.download(b.repo, rel, asset), rel.commit, rel.tag
                except Exception as exc:  # noqa: BLE001 - one missing board shouldn't stop the rest
                    missing.append(f"{b.name}: {exc}")
                    continue
                name = f"{_safe(b.name)}__{_safe(label)}{Path(path).suffix.lower()}"
                z.write(path, name)
                manifest["boards"].append({"board": b.name, "id": bid, "build": label, "commit": commit,
                                           "repo": b.repo, "file": name, "image": hash_file(path)})
            z.writestr("manifest.json", json.dumps(manifest, indent=2))
        return missing

    def build_for_image(self, image_hash: str):
        """The provenance recorded the last time this exact image was programmed."""
        from ..localbuild import LocalBuild

        for rec in self.history.recent(5000):
            b = LocalBuild.loads(rec.build)
            if b and b.image == image_hash:
                return b
        return LocalBuild("unknown", image=image_hash)

    def _kept(self, image_hash: str):
        from ..github import cache_dir

        d = cache_dir() / "kept"
        return next(d.glob(f"{image_hash}.*"), None) if d.exists() else None

    def fetch_binary(self, image_hash: str):
        """Download a kept firmware file (call from a worker thread)."""
        from ..github import cache_dir

        local = self._kept(image_hash)
        if local is not None:
            return local
        if not self.shared:
            raise RuntimeError("GitHub sign-in required to fetch the stored firmware file")
        return self._repo().fetch_binary(image_hash, cache_dir() / "kept")

    def car_summary(self) -> str:
        """Plain text of what every board runs, to paste into a test log or the team chat."""
        from ..localbuild import LocalBuild

        lines = [f"Car state, {datetime.now().astimezone():%d %b %Y %H:%M}: {self.car_state_text()}"]
        for b in self.boards:
            cur = self.history.current(b.id)
            rep = self.reported.get(b.id)
            if cur is None:
                lines.append(f"{b.name}: {rep.version + ' (reported by the board)' if rep else 'No record'}")
                continue
            name, _tip, _state = self.describe(cur)
            build = LocalBuild.loads(cur.build)
            extra = []
            if build and build.commit:
                extra.append(build.short + (" with uncommitted changes" if build.dirty else "")
                             + (f" on {build.branch}" if build.branch else ""))
            if build and build.image and build.source != "ci":
                extra.append(f"image {build.image[:8]}")
            extra.append(f"programmed {cur.finished_at.astimezone():%d %b %H:%M} by {cur.user}")
            lines.append(f"{b.name}: {name} ({', '.join(extra)})")
        return "\n".join(lines)

    def car_state_text(self) -> str:
        cs = self.car_state()
        if cs is None:
            return "No packages"
        kind, package, _ = cs
        if kind == "other":
            return f"Not a saved {terms.set_}"
        return f"Car matches {package.name}" if kind == "matches" else f"Changed since {package.name}"

    def newer_builds(self, board_id: str) -> int:
        """How many CI builds (on the car build's branch) or releases are newer than what's on the
        board (0 if unknown)."""
        have = self.version_on_car(board_id)
        rels = self.releases.get(board_id) or []
        cur = self.find_release(board_id, have) if have else None
        if cur is None:
            return 0
        seen, n = set(), 0
        for r in rels:   # newest first; a tag and its build are the same commit
            if r is cur or (r.commit and r.commit == cur.commit):
                return n
            if not r.usable:   # a failed or unfinished build isn't something to move to
                continue
            if cur.branch and r.kind == "build" and r.branch and r.branch != cur.branch:
                continue   # someone's feature branch isn't "newer" than what's on the car's branch
            key = r.commit or r.tag
            if key not in seen:
                seen.add(key)
                n += 1
        return 0

    def runs(self, board_id: str, name: str) -> bool:
        """Whether the board is on that build or release, compared by commit where known."""
        have = self.version_on_car(board_id)
        if not have:
            return False
        want = self.find_release(board_id, name)
        cur = self.find_release(board_id, have)
        if want is not None and cur is not None and want.commit and cur.commit:
            return want.commit == cur.commit
        name = want.tag if want is not None else name
        return have.lstrip("v") == name.lstrip("v")
