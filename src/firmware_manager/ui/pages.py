"""Packages and History: full pages in the window, opened from the header."""

from __future__ import annotations

import re

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLabel, QPushButton, QScrollArea, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..config import LINK_NAMES
from ..packages import Package
from . import terms, theme
from .dialogs import PackageEditor, _link_button, _made
from .home import when
from .libraries import _link
from .sheet import ask, notify


def _page(owner: QWidget, title: str) -> tuple[QVBoxLayout, QHBoxLayout]:
    """The frame every header page shares: back link, title row (actions go on its right)."""
    outer = QVBoxLayout(owner)
    outer.setContentsMargins(64, 18, 64, 20)
    outer.setSpacing(0)
    top = QHBoxLayout()
    top.addWidget(_link("‹  All boards", owner.back.emit))
    top.addStretch()
    outer.addLayout(top)
    outer.addSpacing(22)
    row = QHBoxLayout()
    t = QLabel(title)
    t.setObjectName("h1")
    row.addWidget(t)
    row.addStretch()
    outer.addLayout(row)
    outer.addSpacing(16)
    return outer, row


def _button(text: str, slot, primary: bool = False) -> QPushButton:
    b = QPushButton(text)
    if primary:
        b.setObjectName("primary")
    b.setCursor(Qt.PointingHandCursor)
    b.clicked.connect(slot)
    return b


class PackagesPage(QWidget):
    """Every package: load, download, edit or plan one. Packages are always made by hand,
    before testing or after it."""

    back = Signal()
    load = Signal(str)   # id of a package to load onto the car

    def __init__(self, state):
        super().__init__()
        self.state = state
        outer, row = _page(self, f"Firmware {terms.sets_}")
        self.plan = _button(f"Plan a {terms.set_}", self._new, primary=True)
        row.addWidget(self.plan)
        self.plan.setVisible(state.can("admin"))   # after it's in the row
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
        for sig in (state.packages_changed, state.team_changed, state.history_changed, state.releases_changed):
            sig.connect(lambda *_: self.refresh() if self.isVisible() else None)
        self.refresh()

    def showEvent(self, e) -> None:
        self.refresh()   # what's on the car may have changed while another page was open
        super().showEvent(e)

    def refresh(self) -> None:
        P = theme.P
        self.plan.setVisible(self.state.can("admin"))
        while self.list.count():
            w = self.list.takeAt(0).widget()
            if w:
                w.setParent(None)
                w.deleteLater()
        packages = self.state.packages.packages
        if not packages:
            empty = QLabel(f"No {terms.sets_}.")
            empty.setObjectName("muted")
            self.list.addWidget(empty)
        for s in packages:
            changes = self.state.differs(s)
            card = QFrame()
            card.setObjectName("panel")
            h = QHBoxLayout(card)
            h.setContentsMargins(24, 14, 20, 14)
            h.setSpacing(10)
            info = QVBoxLayout()
            info.setSpacing(2)
            chip = (f"&nbsp;&nbsp;<span style='background:{P.chip_ok_bg}; color:{P.chip_ok_fg}; "
                    f"font-size:{theme.SMALL}pt; font-weight:600'>&nbsp;On the car&nbsp;</span>") if not changes else ""
            info.addWidget(QLabel(f"<span style='font-weight:600; font-size:{theme.SUB}pt'>{s.name}</span>{chip}"))
            n = len(s.boards())
            offline = self.state.ready_offline(s)
            meta = QLabel(f"{n} board{'s' if n != 1 else ''}  ·  made {_made(s.created)}"
                          + ("  ·  ready offline" if offline else ""))
            meta.setObjectName("muted")
            info.addWidget(meta)
            builds = QLabel("   ·   ".join(f"{self.state.board(b).name} {s.label(b)}" for b in s.boards()
                                           if self.state.board(b)))
            builds.setObjectName("muted")
            builds.setWordWrap(True)
            info.addWidget(builds)
            h.addLayout(info, 1)
            if changes and self.state.can("program"):
                load = _link_button("Load", lambda _c=False, sid=s.id: self.load.emit(sid))
                load.setObjectName("rowButton")   # the main action: a real button, not a text link
                h.addWidget(load)
            h.addWidget(_link_button("Download", lambda _c=False, sid=s.id: self._download(sid)))
            if self.state.can("admin"):
                h.addWidget(_link_button("Edit", lambda _c=False, sid=s.id: self._edit(sid)))
                h.addWidget(_link_button("Delete", lambda _c=False, sid=s.id: self._delete(sid)))
            self.list.addWidget(card)
        self.list.addStretch()

    def _open_editor(self, package: Package) -> None:
        dlg = PackageEditor(package, self.state.boards, self.state.releases, self, self.state.local_builds())
        if dlg.exec():
            self.state.packages.upsert(dlg.package)
            self.state.packages_edited(f"Save {terms.set_} {dlg.package.name}")
            self.state.keep_package(dlg.package)
            self.refresh()

    def _new(self) -> None:
        self._open_editor(Package(id="", name=""))

    def _edit(self, sid: str) -> None:
        s = self.state.packages.get(sid)
        if s:
            self._open_editor(Package(**{**s.__dict__, "versions": dict(s.versions), "labels": dict(s.labels)}))

    def _download(self, sid: str) -> None:
        s = self.state.packages.get(sid)
        if not s:
            return
        path, _ = QFileDialog.getSaveFileName(self, f"Download {s.name}",
                                              re.sub(r"[^A-Za-z0-9._ -]", "_", s.name) + ".zip", "Zip (*.zip)")
        if not path:
            return
        self.state.message.emit(f"Downloading {s.name}…")
        self.state._run(
            lambda: self.state.export_package(s, path),
            lambda missing: notify(self, f"{s.name} downloaded",
                                   f"Saved to {path}" + ("\n\nLeft out:\n" + "\n".join(missing) if missing else ""),
                                   "error" if missing else "ok"),
            lambda exc: notify(self, "Couldn't download the package", str(exc), "error"))

    def _delete(self, sid: str) -> None:
        s = self.state.packages.get(sid)
        if s and ask(self, f"Delete {s.name}?", "Removed for everyone. Boards are not reprogrammed.",
                     "Delete", danger=True):
            self.state.packages.delete(s.id)
            self.state.packages_edited(f"Delete {terms.set_} {s.name}")
            self.refresh()


class HistoryPage(QWidget):
    """Every programming on every board, newest first, from this PC and the team."""

    back = Signal()
    COLS = ["When", "Board", "Version", "Result", "Link", "By", "Details"]

    def __init__(self, state):
        super().__init__()
        self.state = state
        outer, row = _page(self, "Programming history")
        row.addWidget(_button("Export CSV…", self._export))
        panel = QFrame()
        panel.setObjectName("panel")
        pl = QVBoxLayout(panel)
        pl.setContentsMargins(20, 14, 20, 14)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.NoSelection)
        self.table.setFocusPolicy(Qt.NoFocus)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        pl.addWidget(self.table, 1)
        self.empty = QLabel("Nothing programmed yet.")
        self.empty.setObjectName("muted")
        pl.addWidget(self.empty)
        outer.addWidget(panel, 1)
        state.history_changed.connect(lambda *_: self.refresh() if self.isVisible() else None)

    def showEvent(self, e) -> None:
        self.refresh()
        super().showEvent(e)

    def refresh(self) -> None:
        state = self.state
        names = {b.id: b.name for b in state.boards}
        recs = state.history.recent(1000)
        t = self.table
        t.setUpdatesEnabled(False)
        t.setRowCount(len(recs))
        for i, r in enumerate(recs):
            version, tip, _st = state.describe(r)   # what the build is called now (tag, commit, local)
            vals = [when(r.finished_at), names.get(r.board_id, r.board_id),
                    version, "Verified" if r.success else "Failed",
                    LINK_NAMES.get(r.transport, r.transport), r.user, r.message]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if c == 3:
                    it.setForeground(QColor(theme.GOOD if r.success else theme.BAD))
                elif c not in (1, 2):
                    it.setForeground(QColor(theme.P.muted))
                if c == 2:
                    it.setToolTip(tip or f"SHA-256 {r.sha256}")
                if c == 5:
                    it.setToolTip(f"{r.user} on {r.host}")
                t.setItem(i, c, it)
        t.setUpdatesEnabled(True)
        t.resizeColumnsToContents()
        t.horizontalHeader().setSectionResizeMode(6, QHeaderView.Stretch)
        t.setVisible(bool(recs))
        self.empty.setVisible(not recs)

    def _export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export programming history", "programming-history.csv",
                                              "CSV (*.csv)")
        if path:
            self.state.history.export_csv(path)
