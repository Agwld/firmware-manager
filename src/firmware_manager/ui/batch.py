"""Load the active firmware package onto every connected board, one after another."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QPlainTextEdit, QProgressBar

from . import terms, theme
from .sheet import SafetyBox, Section, Sheet
from .state import AppState
from .workers import FlashRun


class BatchFlashDialog(Sheet):
    def __init__(self, state: AppState, board_ids: list[str], parent=None):
        self.suite = state.suites.active
        name = self.suite.name if self.suite else "?"
        super().__init__(f"Load the {name} {terms.set_}", parent=parent, width=580)
        self.state = state
        self.run: FlashRun | None = None
        self.queue: list[tuple] = []   # (board, release, asset)
        self.results: dict[str, str] = {}

        box = Section()
        grid = box.grid
        grid.setColumnMinimumWidth(0, 0)
        self.status: dict[str, QLabel] = {}
        self.bars: dict[str, QProgressBar] = {}
        for i, bid in enumerate(board_ids):
            b = state.board(bid)
            if not b or not self.suite:
                continue
            rel = state.find_release(bid, self.suite.wanted(bid))   # by tag, or by commit once tagged
            want = rel.tag if rel else self.suite.wanted(bid)
            asset = rel.pick_asset(b.asset) if rel else None
            name = QLabel(f"<b>{b.name}</b>")
            change = QLabel(f"{state.version_on_car(bid) or 'No record'}  →  {want}")
            change.setObjectName("muted")
            st = QLabel()
            st.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            st.setMinimumWidth(110)
            bar = QProgressBar()
            bar.setTextVisible(False)
            bar.setFixedWidth(110)
            problem = ("Not connected" if state.presence(bid) == "offline" else
                       "Release not found" if not rel else "No firmware file" if not asset else
                       "Can't use this link" if not (state.settings.backend == "simulated"
                                                     or b.supports(state.settings.transport)) else "")
            if problem:
                st.setText(problem)
                st.setStyleSheet(f"color:{theme.P.muted if problem == 'Not connected' else theme.BAD}")
                bar.hide()
            else:
                st.setText("Waiting")
                st.setObjectName("muted")
                self.queue.append((b, rel, asset))
            for w in (name, change, st):
                w.setMinimumHeight(26)
            for c, w in enumerate((name, change, bar, st)):
                grid.addWidget(w, i, c)
            self.status[bid], self.bars[bid] = st, bar
        grid.setColumnStretch(1, 1)
        self.add(box)
        self.safety = self.add(SafetyBox(width=580 - 56))
        sp = self.safety.sizePolicy()
        sp.setRetainSizeWhenHidden(True)
        self.safety.setSizePolicy(sp)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setFixedHeight(130)
        self.log.setStyleSheet("font-family: Consolas, 'Cascadia Mono', monospace; font-size: 9pt;")
        self.log.hide()
        self.add(self.log)

        self.log_btn = self.button("Show log", self._toggle_log, left=True)
        self.log_btn.setObjectName("link")
        self.close_btn = self.button("Cancel", self._close)
        n = len(self.queue)
        self.go_btn = self.button(f"Flash {n} board{'s' if n != 1 else ''}", self._start, primary=True)
        self.go_btn.setEnabled(bool(self.queue))

    def _toggle_log(self) -> None:
        self.log.setVisible(not self.log.isVisible())
        self.log_btn.setText("Hide log" if self.log.isVisible() else "Show log")
        self.adjustSize()

    def _start(self) -> None:
        self.safety.hide()  # the warning is for before you start (its space is kept: nothing jumps)
        self.go_btn.setEnabled(False)
        self.close_btn.setText("Stop")
        self._next()

    def _next(self) -> None:
        if not self.queue:
            self.run = None
            self.close_btn.setText("Close")
            self._summarise()
            self.state.sync()
            return
        b, rel, asset = self.queue.pop(0)
        st, bar = self.status[b.id], self.bars[b.id]
        st.setText("Flashing…")
        self.log.appendPlainText(f"--- {b.name}: {rel.tag}")
        run = FlashRun(b, self.state.settings, self.state.history, release=rel, asset=asset)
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
        if not ok and not offline:
            self.log.show()
        self.results[board_id] = "ok" if ok else "offline" if offline else msg
        self.state.history_changed.emit(board_id)
        if self.run and self.run._cancel.is_set():
            self.queue.clear()
        self._next()

    def _summarise(self) -> None:
        done = sum(v == "ok" for v in self.results.values())
        self.go_btn.setText("Done" if done == len(self.results) else f"{done} of {len(self.results)} done")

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

