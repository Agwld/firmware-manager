"""Load the active firmware package onto every connected board, one after another."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QProgressBar

from . import terms, theme
from .sheet import SafetyOrLog, Section, Sheet
from .state import AppState
from ..packages import IMAGE
from .workers import FlashRun


class BatchFlashDialog(Sheet):
    """Load a package: program each board that isn't already in the package's state, one after
    another. Boards set to "Leave as is", and boards already on their build, aren't touched."""

    def __init__(self, state: AppState, package, parent=None):

        self.package = package
        super().__init__(f"Load the {package.name} {terms.set_}", parent=parent, width=660)
        self.state = state
        self.run: FlashRun | None = None
        self.queue: list[tuple] = []   # (board, entry, release, asset)
        self.results: dict[str, str] = {}
        self.items: dict[str, tuple] = {}   # board_id -> its queue entry, for "Try again"
        self.skipped: list[str] = []          # off when the dialog opened: left for "Try again"
        self.started = False

        box = Section()
        grid = box.grid
        grid.setColumnMinimumWidth(0, 0)
        self.status: dict[str, QLabel] = {}
        self.bars: dict[str, QProgressBar] = {}
        for i, bid in enumerate(package.boards()):
            b = state.board(bid)
            if not b:
                continue
            entry = package.wanted(bid)
            local = entry.startswith(IMAGE)
            rel = None if local else state.find_release(bid, entry)   # by tag, or by commit once tagged
            want = package.label(bid) if local else (rel.tag if rel else entry)
            asset = rel.pick_asset(b.asset) if rel else None
            if not local and asset is None and package.images.get(bid):
                # GitHub no longer has it (or we're offline): use the file the package kept
                entry, local, rel = IMAGE + package.images[bid], True, None
            name = QLabel(f"<b>{b.name}</b>")
            change = QLabel(f"{state.version_on_car(bid) or 'No record'}  →  {want}")
            change.setObjectName("muted")
            st = QLabel()
            st.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            st.setMinimumWidth(110)
            bar = QProgressBar()
            bar.setTextVisible(False)
            bar.setFixedWidth(110)
            same = state.entry_matches(bid, entry)
            problem = ("Already on it" if same else
                       "Not connected" if state.presence(bid) == "offline" else
                       "" if local else
                       "Build not found" if not rel else "No firmware file" if not asset else "")
            if not problem and not (state.settings.backend == "simulated" or b.supports(state.settings.transport)):
                problem = "Can't use this link"
            if problem == "Not connected" and (local or asset) and (
                    state.settings.backend == "simulated" or b.supports(state.settings.transport)):
                self.items[bid] = (b, entry, rel, asset)   # it can be tried once it's powered
                self.skipped.append(bid)
            if problem:
                st.setText(problem)
                quiet = problem in ("Not connected", "Already on it")
                st.setStyleSheet(f"color:{theme.GOOD if same else theme.P.muted if quiet else theme.BAD}")
                bar.hide()
            else:
                st.setText("Waiting")
                st.setObjectName("muted")
                self.queue.append((b, entry, rel, asset))
                self.items[bid] = (b, entry, rel, asset)
            for w in (name, change, st):
                w.setMinimumHeight(26)
            for c, w in enumerate((name, change, bar, st)):
                grid.addWidget(w, i, c)
            self.status[bid], self.bars[bid] = st, bar
        grid.setColumnStretch(1, 1)
        self.add(box)
        # the safety box until it starts, then the log in exactly its place
        self.box = self.add(SafetyOrLog(width=660 - 56, progress=False))
        self.log = self.box.log
        self.close_btn = self.button("Cancel", self._close)
        n = len(self.queue)
        self.go_btn = self.button(f"Program {n} board{'s' if n != 1 else ''}" if n else "Already loaded",
                                  self._start, primary=True)
        self.go_btn.setEnabled(bool(self.queue))
        if not n and self.skipped:   # only boards that are off differ: try them when they're on
            self._begin_results()
            self._summarise()

    def _begin_results(self) -> None:
        self.started = True
        for bid in self.skipped:   # not loaded until they've been programmed too
            self.results[bid] = "offline"

    def _start(self) -> None:
        if not self.started:
            self._begin_results()
        else:   # "Try N again": only the boards that didn't make it
            self.queue = [self.items[bid] for bid, r in self.results.items() if r != "ok"]
            for b, *_ in self.queue:
                self.results.pop(b.id, None)
                self.status[b.id].setText("Waiting")
                self.status[b.id].setStyleSheet(f"color:{theme.P.muted}")
                self.bars[b.id].setValue(0)
                self.bars[b.id].show()
        self.box.begin()
        self.go_btn.setEnabled(False)
        self.close_btn.setText("Stop")
        self._next()

    def _next(self) -> None:
        if not self.queue:
            self.run = None
            self.close_btn.setText("Close")
            self._summarise()
            from PySide6.QtWidgets import QApplication
            QApplication.alert(self)   # flash the taskbar if someone switched away
            if all(v == "ok" for v in self.results.values()):   # the car is in this package's state now
                self.state.packages.active_id = self.package.id
                self.state.packages_edited(f"Load {terms.set_} {self.package.name}")
                self.state.keep_package(self.package)   # if it was saved offline, keep its files now
            self.state.sync()
            return
        b, entry, rel, asset = self.queue.pop(0)
        st, bar = self.status[b.id], self.bars[b.id]
        st.setText("Programming…")
        self.log.appendPlainText(f"--- {b.name}: {self.package.label(b.id)}")
        if rel is not None:
            run = FlashRun(b, self.state.settings, self.state.history, release=rel, asset=asset)
        else:   # a local build kept in the shared repo by its image hash
            image = entry.split(":", 1)[1]
            build = self.state.build_for_image(image)
            wanted = self.package.wanted(b.id) or ""
            tag = None
            if not wanted.startswith(IMAGE):   # a GitHub build the package kept: record it by its name
                build, tag = None, wanted
            run = FlashRun(b, self.state.settings, self.state.history, build=build, tag=tag,
                           fetch=lambda image=image: self.state.fetch_binary(image))
        run.signals.log.connect(self.log.appendPlainText)
        run.signals.progress.connect(lambda phase, pct, st=st, bar=bar: (bar.setValue(pct),
                                                                         st.setText(phase)))
        run.signals.finished.connect(lambda ok, msg, bid=b.id: self._done(bid, ok, msg))
        run.setAutoDelete(False)
        self.run = run
        self.state.pool.start(run)

    def _done(self, board_id: str, ok: bool, msg: str) -> None:
        st = self.status[board_id]
        offline = not ok and self.run is not None and self.run.not_connected
        st.setText("Verified" if ok else "Not connected" if offline else "Failed")
        st.setStyleSheet(f"color:{theme.GOOD if ok else theme.P.muted if offline else theme.BAD}")
        st.setToolTip(msg)
        self.results[board_id] = "ok" if ok else "offline" if offline else msg
        self.state.history_changed.emit(board_id)
        if self.run and self.run._cancel.is_set():
            self.queue.clear()
        self._next()

    def _summarise(self) -> None:
        left = sum(v != "ok" for v in self.results.values())
        if left:   # unpowered or failed boards: one click to go round again
            self.go_btn.setText(f"Try {left} again")
            self.go_btn.setEnabled(True)
        else:
            self.go_btn.setText("Done")
            self.go_btn.setEnabled(True)
            self.go_btn.clicked.disconnect()
            self.go_btn.clicked.connect(self.accept)

    def _close(self) -> None:
        if self.run:
            self.run.cancel()
            self.queue.clear()
            self.log.appendPlainText("Stopping after the current step…")
            return
        self.accept()

    def reject(self) -> None:
        if self.run:
            self._close()
            return
        super().reject()

    def busy(self) -> bool:
        return self.run is not None

