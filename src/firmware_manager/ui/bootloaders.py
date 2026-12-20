"""Bootloaders page: one bootloader file per chip family, and installing it on boards over an
ST-Link. The app writes each board's CAN IDs and pins into the bootloader's settings block."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from ..bootloaders import FAMILIES, Bootloader, check_bootloader
from ..image import ImageError, hash_file, load
from . import theme
from .home import ago
from .libraries import _link
from .program_sheet import ProgramSheet
from .sheet import Section, Sheet, ask, notify
from .state import AppState
from .workers import BootloaderRun


def _row() -> tuple[QFrame, QHBoxLayout]:
    f = QFrame()
    f.setObjectName("panel")
    lay = QHBoxLayout(f)
    lay.setContentsMargins(24, 16, 24, 16)
    lay.setSpacing(24)
    return f, lay


def _texts(title: str, sub: str) -> QVBoxLayout:
    v = QVBoxLayout()
    v.setSpacing(3)
    t = QLabel(title)
    t.setObjectName("big")
    v.addWidget(t)
    s = QLabel(sub)
    s.setObjectName("muted")
    s.setTextFormat(Qt.RichText)
    v.addWidget(s)
    return v


def _heading(text: str) -> QLabel:
    h = QLabel(text)
    h.setObjectName("panelTitle")
    return h


class BootloadersPage(QWidget):
    back = Signal()

    def __init__(self, state: AppState):
        super().__init__()
        self.state = state
        self.run: BootloaderRun | None = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(64, 18, 64, 20)
        outer.setSpacing(0)
        top = QHBoxLayout()
        top.addWidget(_link("‹  All boards", self.back.emit))
        top.addStretch()
        top.addWidget(_link("Add bootloader", self.add))
        outer.addLayout(top)
        outer.addSpacing(22)
        title = QLabel("Bootloaders")
        title.setObjectName("h1")
        outer.addWidget(title)
        outer.addSpacing(16)

        self.host = QWidget()
        self.list = QVBoxLayout(self.host)
        self.list.setContentsMargins(0, 0, 0, 0)
        self.list.setSpacing(10)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setWidget(self.host)
        area.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        outer.addWidget(area, 1)
        for sig in (state.bootloaders_changed, state.boards_changed):
            sig.connect(self.refresh)
        state.history_changed.connect(lambda _b: self.refresh())
        self.refresh()

    def busy(self) -> bool:
        return self.run is not None

    # ------------------------------------------------------------------ list
    def refresh(self) -> None:
        while self.list.count():
            w = self.list.takeAt(0).widget()
            if w:
                w.deleteLater()
        st = self.state
        self.list.addWidget(_heading("Files"))
        if not st.bootloaders.items:
            empty = QLabel("No bootloaders. Add an OpenBLT .elf for each chip family.")
            empty.setObjectName("muted")
            self.list.addWidget(empty)
        for bl in st.bootloaders.items:
            f, lay = _row()
            when = ""
            try:
                when = ago(datetime.fromisoformat(bl.added)) if bl.added else ""
            except ValueError:
                pass
            meta = "  ·  ".join(x for x in (bl.file, bl.image[:8], f"added {when}" if when else "",
                                             f"by {bl.by}" if bl.by else "") if x)
            lay.addLayout(_texts(bl.family, meta), 1)
            lay.addWidget(_link("Replace", lambda _=False, d=bl.device_id: self.add(d)))
            lay.addWidget(_link("Remove", lambda _=False, b=bl: self.remove(b)))
            self.list.addWidget(f)

        self.list.addSpacing(14)
        self.list.addWidget(_heading("Boards"))
        for b in st.boards:
            f, lay = _row()
            last = st.history.last_bootloader(b.id)
            ids = f"CMD 0x{b.can.tx_id:X} / RESP 0x{b.can.rx_id:X}"
            pins = b.can_pins or f"<span style='color:{theme.BAD}'>CAN-S pins not set</span>"
            done = (f"{last.tag.split(':', 1)[1]} installed {ago(last.finished_at)} by {last.user}"
                    if last else "No install recorded")
            lay.addLayout(_texts(b.name, f"{ids}  ·  {pins}  ·  {done}"), 1)
            if not b.can_pins:
                lay.addWidget(_link("Edit board", lambda _=False, bid=b.id: self.edit_board.emit(bid)))
            btn = QPushButton("Install")
            btn.setObjectName("rowButton")
            btn.setCursor(Qt.PointingHandCursor)
            btn.setEnabled(bool(b.can_pins and st.bootloaders.items))
            btn.setToolTip("Install over ST-Link. Erases the whole chip." if btn.isEnabled() else
                           "Needs a bootloader file and the board's CAN-S pins")
            btn.clicked.connect(lambda _=False, bid=b.id: self.install(bid))
            lay.addWidget(btn)
            self.list.addWidget(f)
        self.list.addStretch()

    edit_board = Signal(str)

    # ------------------------------------------------------------------ actions
    def add(self, device_id: int | None = None) -> None:
        dlg = AddBootloaderSheet(self, device_id)
        if not dlg.exec() or dlg.result_bl is None:
            return
        st = self.state
        st.save_binary(dlg.result_bl.image, dlg.path)
        old = st.bootloaders.for_device(dlg.result_bl.device_id)
        st.bootloaders.put(dlg.result_bl)
        st.bootloaders_edited(f"{'Replace' if old else 'Add'} {dlg.result_bl.family} bootloader {dlg.result_bl.file}")

    def remove(self, bl: Bootloader) -> None:
        if ask(self, f"Remove the {bl.family} bootloader?", "Removed from every PC. Boards are not changed.",
               "Remove", danger=True):
            self.state.bootloaders.remove(bl.device_id)
            self.state.bootloaders_edited(f"Remove {bl.family} bootloader")

    def install(self, board_id: str) -> None:
        b = self.state.board(board_id)
        if b is None or self.run is not None or self.state.busy():
            return
        st = self.state

        def start(_note: str):
            run = BootloaderRun(b, st.settings, st.history, st.bootloaders, st.fetch_binary)
            run.setAutoDelete(False)
            run.signals.finished.connect(lambda ok, msg: self._finished(b.id))
            self.run = run
            st.pool.start(run)
            return run

        ProgramSheet("", b.name, start, parent=self, title=f"Install the bootloader on {b.name}?",
                     go="Install bootloader", done="Installed and verified.",
                     warn="Erases the whole chip, including the application.").exec()

    def _finished(self, board_id: str) -> None:
        self.run = None
        self.state.history_changed.emit(board_id)
        self.state.sync()


class AddBootloaderSheet(Sheet):
    """Pick an OpenBLT .elf and the chip family it's built for."""

    def __init__(self, page: BootloadersPage, device_id: int | None = None):
        super().__init__("Add bootloader" if device_id is None else f"Replace the {FAMILIES.get(device_id, '')} "
                         "bootloader", parent=page, width=520)
        self.path: Path | None = None
        self.result_bl: Bootloader | None = None
        box = Section()
        self.file_btn = QPushButton("Choose .elf…")
        self.file_btn.setCursor(Qt.PointingHandCursor)
        self.file_btn.clicked.connect(self._choose)
        box.row("file", "File", self.file_btn)
        self.chip = QComboBox()
        for dev, name in FAMILIES.items():
            self.chip.addItem(name, dev)
        self.chip.setCurrentIndex(max(0, self.chip.findData(device_id if device_id is not None else 0x449)))
        self.chip.setEnabled(device_id is None)
        box.row("chip", "Chip", self.chip, "The ST-Link reads the chip at install and picks the matching file.")
        self.add(box)
        self.button("Cancel", self.reject)
        self.ok_btn = self.button("Add", self._save, primary=True)
        self.ok_btn.setEnabled(False)

    def _choose(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Bootloader", "", "ELF (*.elf);;All files (*)")
        if not path:
            return
        try:
            check_bootloader(load(Path(path)))
        except ImageError as exc:
            notify(self, "Not a bootloader", str(exc))
            return
        self.path = Path(path)
        self.file_btn.setText(self.path.name)
        self.ok_btn.setEnabled(True)

    def _save(self) -> None:
        if self.path is None:
            return
        user = self.parent().state.settings.github_user if self.parent() else ""
        self.result_bl = Bootloader(device_id=int(self.chip.currentData()), file=self.path.name,
                                    image=hash_file(self.path), added=datetime.now(timezone.utc).isoformat(),
                                    by=user or "")
        self.accept()
