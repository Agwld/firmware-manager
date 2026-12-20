"""Programming one board: confirm, then the progress and log in the same dialog."""

from __future__ import annotations

from typing import Callable

from PySide6.QtWidgets import QLabel, QLineEdit

from .sheet import SafetyOrLog, Section, Sheet

WIDTH = 540


class ProgramSheet(Sheet):
    """Asks before programming; once started it shows the progress where the safety box was,
    and stays open until the run ends. `start(note)` begins the run and returns it."""

    def __init__(self, what: str, board_name: str, start: Callable[[str], object], parent=None,
                 warn: str = "", ask_note: bool = False, title: str = "", go: str = "", done: str = "",
                 info: list[tuple[str, str]] | None = None):
        super().__init__(title or f"Program {what} to {board_name}?", parent=parent, width=WIDTH)
        self.done_text = done or "Programmed and verified."
        self.start_run, self.run, self.ok = start, None, None
        if info:   # facts about the board, e.g. which bootloader it has
            facts = Section()
            for i, (label, value) in enumerate(info):
                v = QLabel(value)
                v.setWordWrap(True)
                facts.row(f"info{i}", label, v)
            self.add(facts)
        if warn:
            w = QLabel(warn)
            w.setObjectName("amberNote")   # amber: worth a second look, not an error
            self.add(w)
        self.note = None
        if ask_note:
            self.note = QLineEdit()
            self.note.setPlaceholderText("Source, e.g. brake map tweak (optional)")
            self.add(self.note)
        self.body_box = self.add(SafetyOrLog(width=WIDTH - 56))
        self.cancel_btn = self.button("Cancel", self._cancel)
        self.go_btn = self.button(go or (f"Program {what}" if len(what) < 18 else "Program"), self._go, primary=True)
        busy = "Installing…" if self.done_text.startswith("Installed") else "Programming…"
        label = self.go_btn.text()
        self.go_btn.setText(busy)   # room for the busy text, so the button never resizes
        self.go_btn.setMinimumWidth(self.go_btn.sizeHint().width() + 20)
        self.go_btn.setText(label)
        self.what = what
        for b in (self.cancel_btn, self.go_btn):   # hiding one never moves the other
            sp = b.sizePolicy()
            sp.setRetainSizeWhenHidden(True)
            b.setSizePolicy(sp)

    def _go(self) -> None:
        if self.ok:   # finished: this is the Done button
            self.accept()
            return
        self.ok = None   # first go, or "Try again" after a failure
        run = self.start_run(self.note.text().strip() if self.note else "")
        if run is None:
            self.reject()
            return
        self.run = run
        if self.note:
            self.note.setEnabled(False)
        self.body_box.begin()
        self.go_btn.setEnabled(False)
        self.go_btn.setText("Installing…" if self.done_text.startswith("Installed") else "Programming…")
        self.cancel_btn.setText("Cancel")
        self.cancel_btn.setEnabled(True)
        self.cancel_btn.setVisible(True)
        self.go_btn.setVisible(True)
        run.signals.log.connect(self.body_box.log.appendPlainText)
        run.signals.progress.connect(self.body_box.progress)
        run.signals.finished.connect(self._finished)

    def _finished(self, ok: bool, msg: str) -> None:
        silent = not ok and getattr(self.run, "not_connected", False)
        cancelled = not ok and getattr(self.run, "cancelled", lambda: False)()
        refused = not ok and getattr(self.run, "untouched", False)   # the build itself is wrong
        self.run, self.ok = None, ok
        from PySide6.QtWidgets import QApplication
        QApplication.alert(self)   # flash the taskbar if someone switched to another window
        self.body_box.result(ok, self.done_text if ok else
                             "Not started: " + msg.split(". ")[0].rstrip(".") + "." if refused else
                             "Cancelled." if cancelled else
                             "No response from the board. Check power and the connection." if silent else
                             ("Install failed. See the log." if self.done_text.startswith("Installed") else
                              "Programming failed. The board is still in its bootloader."))
        self.go_btn.setEnabled(True)
        self.go_btn.setText("Done" if ok else "Try again")   # a retry is right here, same build
        self.go_btn.setVisible(not refused)   # the same file would only be refused again
        self.cancel_btn.setText("Close")
        self.cancel_btn.setEnabled(True)
        self.cancel_btn.setVisible(not ok)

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
