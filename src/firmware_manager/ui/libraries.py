"""Tools and libraries: shared repos that aren't boards, and which boards use them."""

from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtCore import QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from ..libraries import Library
from . import theme
from .sheet import Section, Sheet, ask, notify
from .state import AppState


def _link(text: str, slot) -> QPushButton:
    b = QPushButton(text)
    b.setObjectName("link")
    b.setCursor(Qt.PointingHandCursor)
    b.clicked.connect(slot)
    return b


def _day(iso: str) -> str:
    """'2026-12-17T10:00:00Z' -> '17 Dec'."""
    from datetime import datetime
    try:
        from .home import day
        return day(datetime.fromisoformat(iso.replace("Z", "+00:00")))
    except ValueError:
        return iso


class LibraryRow(QFrame):
    """One library: name, latest commit, which boards use it, actions."""

    def __init__(self, page: "LibrariesPage", lib: Library):
        super().__init__()
        self.setObjectName("panel")
        st, P = page.state, theme.P
        info = st.library_info.get(lib.id)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(24, 18, 24, 18)
        lay.setSpacing(24)

        left = QVBoxLayout()
        left.setSpacing(4)
        name = QLabel(lib.name)
        name.setObjectName("big")
        left.addWidget(name)
        sub = QLabel("  ·  ".join(x for x in (lib.description, lib.repo) if x))
        sub.setObjectName("muted")
        left.addWidget(sub)
        if info and info.latest_commit:
            latest = QLabel(f"<span style='color:{P.fg}; font-weight:600'>{info.latest_commit[:7]}</span>"
                            f"<span style='color:{P.muted}'>&nbsp;&nbsp;{info.latest_message} · {_day(info.latest_date)}</span>")
            left.addWidget(latest)
        used = QLabel(self._used_text(st, info))
        used.setWordWrap(True)
        left.addSpacing(4)
        left.addWidget(used)
        lay.addLayout(left, 1)

        right = QHBoxLayout()
        right.setSpacing(6)
        right.addWidget(_link("Open code", lambda: page.open_code(lib)))
        right.addWidget(_link("GitHub", lambda: QDesktopServices.openUrl(QUrl(f"https://github.com/{lib.repo}"))))
        right.addWidget(_link("Edit", lambda: page.edit(lib)))
        lay.addLayout(right)
        lay.setAlignment(right, Qt.AlignTop)

    @staticmethod
    def _used_text(st: AppState, info) -> str:
        P = theme.P
        if info is None:
            return f"<span style='color:{P.muted}'>Checking which boards use it…</span>"
        if not info.used_by:
            return f"<span style='color:{P.muted}'>Not used by any board</span>"
        parts = []
        for u in info.used_by:
            b = st.board(u.board_id)
            name = b.name if b else u.board_id
            if u.behind == 0:
                state = f"<span style='color:{theme.GOOD}'>up to date</span>"
            elif u.behind:
                state = f"<span style='color:{theme.BAD}'>{u.behind} commit{'s' if u.behind != 1 else ''} behind</span>"
            else:
                state = f"<span style='color:{P.muted}'>{u.pinned[:7] or 'unknown'}</span>"
            parts.append(f"<span style='color:{P.fg}; font-weight:500'>{name}</span> {state}")
        return f"<span style='color:{P.muted}'>Used by&nbsp;&nbsp;</span>" + "&nbsp;&nbsp;·&nbsp;&nbsp;".join(parts)


class LibrariesPage(QWidget):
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
        top.addWidget(_link("Refresh", state.refresh_libraries))
        top.addWidget(_link("Add", self.add))
        outer.addLayout(top)
        outer.addSpacing(22)
        title = QLabel("Tools and libraries")
        title.setObjectName("h1")
        outer.addWidget(title)
        outer.addSpacing(16)

        self.host = QWidget()
        self.list = QVBoxLayout(self.host)
        self.list.setContentsMargins(0, 0, 0, 0)
        self.list.setSpacing(14)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setWidget(self.host)
        area.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        outer.addWidget(area, 1)
        state.libraries_changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        while self.list.count():
            w = self.list.takeAt(0).widget()
            if w:
                w.deleteLater()
        for lib in sorted(self.state.libraries.libraries, key=lambda x: x.name.lower()):
            self.list.addWidget(LibraryRow(self, lib))
        if not self.state.libraries.libraries:
            empty = QLabel("Nothing here yet. Add a shared repo such as a CAN library or a build tool.")
            empty.setObjectName("muted")
            self.list.addWidget(empty)
        self.list.addStretch()

    def open_code(self, lib: Library) -> None:
        from .devenv_sheet import open_dev_environment

        open_dev_environment(SimpleNamespace(id=f"lib:{lib.id}", name=lib.name, repo=lib.repo),
                             self.state.settings, self)

    def add(self) -> None:
        self._edit(Library(id="", name="", repo=""), new=True)

    def edit(self, lib: Library) -> None:
        self._edit(Library(**lib.__dict__), new=False)

    def _edit(self, lib: Library, new: bool) -> None:
        dlg = LibraryDialog(lib, new, self)
        if not dlg.exec():
            return
        if dlg.deleted:
            self.state.libraries.delete(lib.id)
            self.state.libraries_edited(f"Remove {lib.name}")
        else:
            self.state.libraries.upsert(dlg.lib)
            self.state.libraries_edited(f"{'Add' if new else 'Update'} {dlg.lib.name}")


class LibraryDialog(Sheet):
    def __init__(self, lib: Library, new: bool, parent=None):
        super().__init__("Add tool or library" if new else f"Edit {lib.name}", parent=parent, width=520)
        self.lib, self.deleted = lib, False
        box = Section()
        self.name = box.row("name", "Name", QLineEdit(lib.name))
        self.name.setPlaceholderText("e.g. rtcan")
        self.desc = box.row("desc", "Description", QLineEdit(lib.description))
        self.desc.setPlaceholderText("One line")
        self.repo = box.row("repo", "GitHub repo", QLineEdit(lib.repo))
        self.repo.setPlaceholderText("owner/name or a link to the repo")
        self.add(box)
        if not new:
            self.button("Remove", self._remove, danger=True, left=True)
        self.button("Cancel", self.reject)
        self.button("Add" if new else "Save", self._save, primary=True)

    def _remove(self) -> None:
        if ask(self, f"Remove {self.lib.name}?", "It disappears from every PC. The repo isn't touched.",
               "Remove", danger=True):
            self.deleted = True
            self.accept()

    def _save(self) -> None:
        from .dialogs import _repo_from_text

        name, repo = self.name.text().strip(), _repo_from_text(self.repo.text())
        if not name or "/" not in repo:
            notify(self, "A few details missing", "Give it a name and a GitHub repo (owner/name).")
            return
        self.lib.name, self.lib.repo, self.lib.description = name, repo, self.desc.text().strip()
        self.accept()
