"""Packages and History: full pages in the window, opened from the header."""

from __future__ import annotations

import re

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLabel, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..config import LINK_NAMES
from ..packages import Package
from . import terms, theme
from .dialogs import PackageEditor, _link_button, _made
from .home import when
from .pagekit import PageFrame, button, clear, empty_state
from .sheet import ask, notify


class PackagesPage(QWidget):
    """Every package: load, download, edit or plan one. Packages are always made by hand,
    before testing or after it."""

    back = Signal()
    load = Signal(str)   # id of a package to load onto the car

    def __init__(self, state):
        super().__init__()
        self.state = state
        frame = PageFrame(self, f"Firmware {terms.sets_}",
                          "Saved states of the whole car: an exact build for every board.")
        self.plan = button(f"Plan a {terms.set_}", self._new, primary=True)
        frame.actions.addWidget(self.plan)
        self.plan.setVisible(state.can("admin"))   # after it's in the row
        self.list = frame.scroll_list(10)
        for sig in (state.packages_changed, state.team_changed, state.history_changed, state.releases_changed):
            sig.connect(lambda *_: self.refresh() if self.isVisible() else None)
        self.refresh()

    def showEvent(self, e) -> None:
        self.refresh()   # what's on the car may have changed while another page was open
        super().showEvent(e)

    def refresh(self) -> None:
        P = theme.P
        self.plan.setVisible(self.state.can("admin"))
        clear(self.list)
        packages = self.state.packages.packages
        if not packages:
            self.list.addWidget(empty_state(
                f"No {terms.sets_} yet",
                "Plan one before testing, or after it from the builds that were tested.",
                button(f"Plan a {terms.set_}", self._new, primary=True) if self.state.can("admin") else None))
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
            differ = len(changes)
            meta = QLabel(f"{n} board{'s' if n != 1 else ''}  ·  made {_made(s.created)}"
                          + (f"  ·  {differ} differ{'s' if differ == 1 else ''} from the car" if differ else "")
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
        frame = PageFrame(self, "Programming history", "Every board, from every PC on the team, newest first.")
        frame.actions.addWidget(button("Export CSV…", self._export))
        outer = frame.body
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
        outer.addWidget(panel, 1)
        self.panel = panel
        self.empty = empty_state("Nothing programmed yet", "Each programming, by anyone on the team, shows here.")
        outer.addWidget(self.empty)
        self.empty.hide()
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
        self.panel.setVisible(bool(recs))
        self.empty.setVisible(not recs)

    def _export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export programming history", "programming-history.csv",
                                              "CSV (*.csv)")
        if path:
            self.state.history.export_csv(path)
