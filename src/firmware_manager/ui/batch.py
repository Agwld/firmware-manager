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
        super().__init__(f"Load the {name} {terms.set_}",
                         f"Flashes each board in the {terms.set_} that needs it, one at a time. Boards that "
                         "don't answer are skipped and listed at the end.", parent=parent, width=580)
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
            want = self.suite.wanted(bid)
            cur = state.history.current(bid)
            rel = next((r for r in state.releases.get(bid) or [] if r.tag == want), None)
            asset = rel.pick_asset(b.asset) if rel else None
            name = QLabel(f"<b>{b.name}</b>")
            change = QLabel(f"{cur.tag if cur else 'No record'}  →  {want}")
            change.setObjectName("muted")
            st = QLabel()
            st.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            st.setMinimumWidth(110)
            bar = QProgressBar()
            bar.setTextVisible(False)
            bar.setFixedWidth(110)
            problem = ("Release not found" if not rel else "No firmware file" if not asset else
                       "Can't use this link" if not (state.settings.backend == "simulated"
                                                     or b.supports(state.settings.transport)) else "")
            if problem:
                st.setText(problem)
                st.setStyleSheet(f"color:{theme.BAD}")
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
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setMinimumWidth(580 - 56)
        self.summary.setContentsMargins(4, 0, 4, 0)
        self.summary.hide()
        self.add(self.summary)
        self.add(SafetyBox(width=580 - 56))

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
        names = {b.id: b.name for b in self.state.boards}
        offline = [names.get(k, k) for k, v in self.results.items() if v == "offline"]
        failed = [names.get(k, k) for k, v in self.results.items() if v not in ("ok", "offline")]
        done = sum(v == "ok" for v in self.results.values())
        parts = []
        if offline:
            parts.append(f"{_join(offline)} {'was' if len(offline) == 1 else 'were'} not powered or not "
                         f"connected, so {'it was' if len(offline) == 1 else 'they were'} skipped. Power "
                         f"{'it' if len(offline) == 1 else 'them'} up and run this again to finish the {terms.set_}.")
        if failed:
            parts.append(f"{_join(failed)} failed. The log has the details.")
        if parts:
            self.summary.setText("  ".join(parts))
            self.summary.setStyleSheet(f"color:{theme.BAD if failed else theme.P.fg}")
            self.summary.show()
        self.go_btn.setText("Done" if not (offline or failed) else f"{done} of {len(self.results)} done")
        self.adjustSize()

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


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
