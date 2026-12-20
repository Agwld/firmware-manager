"""Programming one board: confirm, then the progress and log in the same dialog."""

from __future__ import annotations

from typing import Callable

from PySide6.QtWidgets import QLabel, QLineEdit

from . import theme
from .sheet import SafetyOrLog, Sheet

WIDTH = 540


class ProgramSheet(Sheet):
    """Asks before programming; once started it shows the progress where the safety box was,
    and stays open until the run ends. `start(note)` begins the run and returns it."""

    def __init__(self, what: str, board_name: str, start: Callable[[str], object], parent=None,
                 warn: str = "", ask_note: bool = False):
        super().__init__(f"Program {what} to {board_name}?", parent=parent, width=WIDTH)
        self.start_run, self.run, self.ok = start, None, None
        if warn:
            w = QLabel(warn)
            w.setStyleSheet(f"color:{theme.BAD}; font-weight:600;")
            self.add(w)
        self.note = None
        if ask_note:
            self.note = QLineEdit()
            self.note.setPlaceholderText("Where it came from, e.g. Sam's brake map tweak (optional)")
            self.add(self.note)
        self.body_box = self.add(SafetyOrLog(width=WIDTH - 56))
        self.cancel_btn = self.button("Cancel", self._cancel)
        self.go_btn = self.button(f"Program {what}" if len(what) < 18 else "Program", self._go, primary=True)
        self.go_btn.setMinimumWidth(self.go_btn.sizeHint().width() + 20)   # room for "Programming…"
        self.what = what
        sp = self.cancel_btn.sizePolicy()
        sp.setRetainSizeWhenHidden(True)
        self.cancel_btn.setSizePolicy(sp)

    def _go(self) -> None:
        if self.ok is not None:   # finished: this is the Done / Close button
            self.accept()
            return
        run = self.start_run(self.note.text().strip() if self.note else "")
        if run is None:
            self.reject()
            return
        self.run = run
        if self.note:
            self.note.setEnabled(False)
        self.body_box.begin()
        self.go_btn.setEnabled(False)
        self.go_btn.setText("Programming…")
        run.signals.log.connect(self.body_box.log.appendPlainText)
        run.signals.progress.connect(self.body_box.progress)
        run.signals.finished.connect(self._finished)

    def _finished(self, ok: bool, msg: str) -> None:
        self.run, self.ok = None, ok
        self.body_box.result(ok, "Done. Verified." if ok else
                             "Failed. The board stays in its bootloader: you can try again.")
        self.go_btn.setEnabled(True)
        self.go_btn.setText("Done" if ok else "Close")
        self.cancel_btn.setVisible(False)

    def _cancel(self) -> None:
        if self.run is not None:
            self.run.cancel()
            self.body_box.log.appendPlainText("Cancelling…")
            self.cancel_btn.setEnabled(False)
            return
        self.reject()

    def reject(self) -> None:
        if self.run is not None:   # closing mid-run asks the run to stop instead
            self._cancel()
            return
        super().reject()
