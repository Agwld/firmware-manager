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
        for text in self._notes(st, info):
            note = QLabel(text)
            note.setObjectName("amberNote")
            note.setWordWrap(True)
            left.addWidget(note)
        for m in (info.mismatches if info else []):
            row = QHBoxLayout()
            row.setSpacing(8)
            n = len(m.messages)
            note = QLabel(f"{self._names(st, m.boards[0])} and {self._names(st, m.boards[1])} are built with "
                          f"different definitions: {n} message{'s' if n != 1 else ''} differ.")
            note.setObjectName("amberNote")
            note.setWordWrap(True)
            row.addWidget(note, 1)
            row.addWidget(_link("Show", lambda _=False, m=m: MismatchSheet(st, lib, m, self).exec()))
            left.addLayout(row)
        lay.addLayout(left, 1)

        right = QHBoxLayout()
        right.setSpacing(6)
        right.addWidget(_link("Open code", lambda: page.open_code(lib)))
        right.addWidget(_link("GitHub", lambda: QDesktopServices.openUrl(QUrl(f"https://github.com/{lib.repo}"))))
        if st.can("admin"):
            right.addWidget(_link("Edit", lambda: page.edit(lib)))
        lay.addLayout(right)
        lay.setAlignment(right, Qt.AlignTop)

    @staticmethod
    def _names(st: AppState, ids) -> str:
        names = [(st.board(i).name if st.board(i) else i) for i in ids]
        return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]

    @staticmethod
    def _notes(st: AppState, info) -> list[str]:
        if info is None:
            return []
        out = []
        if info.stale_generated:
            out.append("Generated code is older than the DBC files on the default branch.")
        return out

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
            bits = []
            if u.ahead:
                bits.append(f"<span style='color:{theme.amber()}'>{u.pinned[:7]}, {u.ahead} unmerged "
                            f"commit{'s' if u.ahead != 1 else ''}</span>")
            if u.behind == 0 and not u.ahead:
                bits.append(f"<span style='color:{theme.GOOD}'>up to date</span>")
            elif u.behind:
                bits.append(f"<span style='color:{theme.BAD}'>{u.behind} commit{'s' if u.behind != 1 else ''} behind</span>")
            elif u.behind is None:
                bits.append(f"<span style='color:{P.muted}'>{u.pinned[:7] or 'unknown'}</span>")
            where = f"<span style='color:{P.muted}'> ({u.where})</span>" if u.where else ""
            parts.append(f"<span style='color:{P.fg}; font-weight:500'>{name}</span>{where} " + ", ".join(bits))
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
        self.add_link = _link("Add", self.add)
        top.addWidget(self.add_link)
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
        state.team_changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        while self.list.count():
            w = self.list.takeAt(0).widget()
            if w:
                w.deleteLater()
        self.add_link.setVisible(self.state.can("admin"))
        for lib in sorted(self.state.libraries.libraries, key=lambda x: x.name.lower()):
            self.list.addWidget(LibraryRow(self, lib))
        if not self.state.libraries.libraries:
            empty = QLabel("No tools or libraries.")
            empty.setObjectName("muted")
            self.list.addWidget(empty)
        unlisted = self.state.library_unlisted
        if unlisted:
            box = QFrame()
            box.setObjectName("panel")
            bl = QVBoxLayout(box)
            bl.setContentsMargins(24, 16, 24, 16)
            bl.setSpacing(8)
            head = QLabel("Also used by boards")
            head.setObjectName("panelTitle")
            bl.addWidget(head)
            for repo, ids in sorted(unlisted.items()):
                row = QHBoxLayout()
                lbl = QLabel(f"{repo}<span style='color:{theme.P.muted}'>&nbsp;&nbsp;·&nbsp;&nbsp;"
                             f"{LibraryRow._names(self.state, ids)}</span>")
                row.addWidget(lbl, 1)
                if self.state.can("admin"):
                    row.addWidget(_link("Add", lambda _=False, r=repo: self._add_repo(r)))
                bl.addLayout(row)
            self.list.addWidget(box)
        self.list.addStretch()

    def _add_repo(self, repo: str) -> None:
        name = repo.split("/")[-1]
        self.state.libraries.upsert(Library(id="", name=name, repo=repo))
        self.state.library_unlisted.pop(repo, None)
        self.state.libraries_edited(f"Add {name}")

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


class MismatchSheet(Sheet):
    """The messages two groups of boards would encode or decode differently."""

    def __init__(self, st: AppState, lib: Library, m, parent=None):
        super().__init__(f"{lib.name}: {LibraryRow._names(st, m.boards[0])} and "
                         f"{LibraryRow._names(st, m.boards[1])}", parent=parent, width=620)
        box = Section()
        text = QLabel("<br>".join(m.messages))
        text.setWordWrap(True)
        text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setWidget(text)
        area.setMaximumHeight(360)
        area.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        box.outer.addWidget(area)
        self.add(box)
        self.button("Close", self.accept, primary=True)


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
        if ask(self, f"Remove {self.lib.name}?", "Removed from every PC. The repo is unchanged.",
               "Remove", danger=True):
            self.deleted = True
            self.accept()

    def _save(self) -> None:
        from .dialogs import _repo_from_text

        name, repo = self.name.text().strip(), _repo_from_text(self.repo.text())
        if not name or "/" not in repo:
            notify(self, "Missing details", "Name and GitHub repo (owner/name) required.")
            return
        self.lib.name, self.lib.repo, self.lib.description = name, repo, self.desc.text().strip()
        self.accept()
