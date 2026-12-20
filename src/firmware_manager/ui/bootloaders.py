"""Bootloaders page: one bootloader file per chip family, and installing it on boards over an
ST-Link. The app writes each board's CAN IDs into the bootloader's settings block."""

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
from .sheet import Section, Sheet, ask, notify
from .state import AppState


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
        outer = QVBoxLayout(self)
        outer.setContentsMargins(64, 18, 64, 20)
        outer.setSpacing(0)
        top = QHBoxLayout()
        top.addWidget(_link("‹  All boards", self.back.emit))
        top.addStretch()
        self.add_link = _link("Add bootloader", self.add)
        top.addWidget(self.add_link)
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
        for sig in (state.bootloaders_changed, state.boards_changed, state.team_changed):
            sig.connect(self.refresh)
        state.history_changed.connect(lambda _b: self.refresh())
        self.refresh()

    # ------------------------------------------------------------------ list
    def refresh(self) -> None:
        while self.list.count():
            w = self.list.takeAt(0).widget()
            if w:
                w.deleteLater()
        st = self.state
        admin = st.can("admin")
        self.add_link.setVisible(admin)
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
            lay.addLayout(_texts(bl.family, meta + self._usage(bl)), 1)
            if admin:
                lay.addWidget(_link("Replace", lambda _=False, d=bl.device_id: self.add(d)))
                lay.addWidget(_link("Remove", lambda _=False, b=bl: self.remove(b)))
            self.list.addWidget(f)

        self.list.addStretch()

    def _usage(self, bl: Bootloader) -> str:
        """'  ·  on 3 boards, 1 older' for the boards with this chip."""
        st = self.state
        kinds = [st.bootloader_state(b.id)[0] for b in st.boards if st.board_device(b.id) == bl.device_id]
        if not kinds:
            return ""
        on = sum(k == "current" for k in kinds)
        old = sum(k == "outdated" for k in kinds)
        none = sum(k == "none" for k in kinds)
        parts = [f"on {on} board{'s' if on != 1 else ''}"]
        if old:
            parts.append(f"<span style='color:{theme.amber()}'>{old} older</span>")
        if none:
            parts.append(f"<span style='color:{theme.amber()}'>{none} without</span>")
        return "  ·  " + ", ".join(parts)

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
