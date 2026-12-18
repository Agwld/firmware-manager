"""Bring several boards in line with the active firmware package, one after another."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog, QGridLayout, QHBoxLayout, QLabel, QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout,
)

from . import terms, theme
from .state import AppState
from .workers import FlashRun


class BatchFlashDialog(QDialog):
    def __init__(self, state: AppState, board_ids: list[str], parent=None):
        super().__init__(parent)
        self.state = state
        self.suite = state.suites.active
        self.setWindowTitle(f"Flash {terms.set_}")
        self.setMinimumWidth(560)
        self.run: FlashRun | None = None
        self.queue: list[tuple] = []   # (board, release, asset)
        self.results: dict[str, str] = {}

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(12)
        title = QLabel(f"Bring the car to {self.suite.name if self.suite else '?'}")
        title.setObjectName("big")
        lay.addWidget(title)
        note = QLabel("Each board is flashed in turn over the current connection. "
                      "Keep LV power on and the tractive system off.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        lay.addWidget(note)

        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(6)
        self.status: dict[str, QLabel] = {}
        self.bars: dict[str, QProgressBar] = {}
        for i, bid in enumerate(board_ids):
            b = state.board(bid)
            if not b or not self.suite:
                continue
            want = self.suite.wanted(bid)
            cur = state.history.current(bid)
            rel = next((r for r in state.releases.get(bid) or [] if r.tag == want), None)
            asset = rel.pick_asset(b.asset) if rel else None
            name = QLabel(f"<b>{b.name}</b>")
            change = QLabel(f"{cur.tag if cur else 'no record'} → {want}")
            change.setObjectName("muted")
            st = QLabel()
            bar = QProgressBar()
            bar.setTextVisible(False)
            bar.setFixedWidth(120)
            if not rel:
                st.setText("Release not found")
                st.setStyleSheet(f"color:{theme.BAD}")
                bar.hide()
            elif not asset:
                st.setText("No firmware file")
                st.setStyleSheet(f"color:{theme.BAD}")
                bar.hide()
            elif not (state.settings.backend == "simulated" or b.supports(state.settings.transport)):
                st.setText("Can't use this link")
                st.setStyleSheet(f"color:{theme.BAD}")
                bar.hide()
            else:
                st.setText("Waiting")
                st.setObjectName("muted")
                self.queue.append((b, rel, asset))
            for c, w in enumerate((name, change, bar, st)):
                grid.addWidget(w, i, c)
            self.status[bid], self.bars[bid] = st, bar
        grid.setColumnStretch(1, 1)
        lay.addLayout(grid)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setFixedHeight(130)
        self.log.setStyleSheet("font-family: Consolas, 'Cascadia Mono', monospace; font-size: 9pt;")
        self.log.hide()
        lay.addWidget(self.log)

        row = QHBoxLayout()
        self.log_btn = QPushButton("Show log")
        self.log_btn.setObjectName("link")
        self.log_btn.clicked.connect(lambda: (self.log.setVisible(not self.log.isVisible()),
                                              self.log_btn.setText("Hide log" if self.log.isVisible()
                                                                   else "Show log")))
        row.addWidget(self.log_btn)
        row.addStretch()
        self.close_btn = QPushButton("Cancel")
        self.close_btn.clicked.connect(self._close)
        row.addWidget(self.close_btn)
        self.go_btn = QPushButton(f"Flash {len(self.queue)} board{'s' if len(self.queue) != 1 else ''}")
        self.go_btn.setObjectName("primary")
        self.go_btn.setEnabled(bool(self.queue))
        self.go_btn.clicked.connect(self._start)
        row.addWidget(self.go_btn)
        lay.addLayout(row)

    def _start(self) -> None:
        self.go_btn.setEnabled(False)
        self.close_btn.setText("Stop")
        self._next()

    def _next(self) -> None:
        if not self.queue:
            self.run = None
            self.close_btn.setText("Close")
            failed = [k for k, v in self.results.items() if v != "ok"]
            self.go_btn.setText("Done" if not failed else f"{len(failed)} failed")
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
        st.setText("Verified" if ok else "Failed")
        st.setStyleSheet(f"color:{theme.GOOD if ok else theme.BAD}")
        st.setToolTip(msg)
        if not ok:
            self.log.show()
        self.results[board_id] = "ok" if ok else msg
        self.state.history_changed.emit(board_id)
        if self.run and self.run._cancel.is_set():
            self.queue.clear()
        self._next()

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
