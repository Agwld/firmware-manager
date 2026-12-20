"""Team page (admins): who has which role, by GitHub username."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget

from ..team import ROLE_NAMES, ROLE_TEXT, ROLES
from .libraries import _link
from .sheet import notify
from .state import AppState


def _role_combo(role: str) -> QComboBox:
    c = QComboBox()
    for r in ROLES:
        c.addItem(ROLE_NAMES[r], r)
        c.setItemData(c.count() - 1, ROLE_TEXT[r], Qt.ToolTipRole)
    c.setCurrentIndex(c.findData(role))
    c.setFixedWidth(150)
    return c


class TeamPage(QWidget):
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
        outer.addLayout(top)
        outer.addSpacing(22)
        title = QLabel("Team")
        title.setObjectName("h1")
        outer.addWidget(title)
        outer.addSpacing(6)
        roles = QLabel("   ·   ".join(f"<b>{ROLE_NAMES[r]}</b>&nbsp; {ROLE_TEXT[r]}" for r in ROLES))
        roles.setObjectName("muted")
        roles.setWordWrap(True)
        outer.addWidget(roles)
        outer.addSpacing(16)

        add = QFrame()
        add.setObjectName("panel")
        al = QHBoxLayout(add)
        al.setContentsMargins(24, 14, 24, 14)
        al.setSpacing(12)
        self.login = QLineEdit()
        self.login.setPlaceholderText("GitHub username")
        self.login.returnPressed.connect(self._add)
        al.addWidget(self.login, 1)
        self.new_role = _role_combo("programmer")
        al.addWidget(self.new_role)
        add_btn = QPushButton("Add")
        add_btn.setObjectName("primary")
        add_btn.setCursor(Qt.PointingHandCursor)
        add_btn.clicked.connect(self._add)
        al.addWidget(add_btn)
        outer.addWidget(add)
        outer.addSpacing(14)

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
        state.team_changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        while self.list.count():
            w = self.list.takeAt(0).widget()
            if w:
                w.setParent(None)
                w.deleteLater()
        team = self.state.team
        me = (self.state.settings.github_user or "").lower()
        if not team.members:
            empty = QLabel("No team list: everyone has every permission. Adding the first person "
                           "also adds you as an admin.")
            empty.setObjectName("muted")
            empty.setWordWrap(True)
            self.list.addWidget(empty)
        order = {r: i for i, r in enumerate(reversed(ROLES))}
        for login, role in sorted(team.members.items(), key=lambda kv: (order[kv[1]], kv[0])):
            f = QFrame()
            f.setObjectName("panel")
            lay = QHBoxLayout(f)
            lay.setContentsMargins(24, 12, 24, 12)
            lay.setSpacing(16)
            name = QLabel(f"@{login}" + ("  (you)" if login == me else ""))
            name.setObjectName("big")
            lay.addWidget(name, 1)
            combo = _role_combo(role)
            combo.currentIndexChanged.connect(lambda _i, l=login, c=combo: self._set_role(l, c.currentData()))
            lay.addWidget(combo)
            lay.addWidget(_link("Remove", lambda _=False, l=login: self._remove(l)))
            self.list.addWidget(f)
        self.list.addStretch()

    def _last_admin(self, login: str) -> bool:
        return self.state.team.admins() == [login]

    def _add(self) -> None:
        login = self.login.text().strip().lstrip("@").lower()
        if not login:
            return
        team, me = self.state.team, (self.state.settings.github_user or "").lower()
        if not team.members:
            if not (self.state.settings.github_token and me):
                notify(self, "Sign in first", "Sign in to GitHub (Settings) before setting up the team.")
                return
            team.members[me] = "admin"   # whoever sets it up stays an admin
        team.members[login] = team.members.get(login) if login == me and login in team.members \
            else self.new_role.currentData()
        if not team.admins():
            team.members[me] = "admin"
        self.login.clear()
        self.state.team_edited(f"Add {login} to the team")

    def _set_role(self, login: str, role: str) -> None:
        if role != "admin" and self._last_admin(login):
            notify(self, "Last admin", "The team needs at least one admin.")
            self.refresh()
            return
        self.state.team.members[login] = role
        self.state.team_edited(f"{login}: {ROLE_NAMES[role]}")

    def _remove(self, login: str) -> None:
        if self._last_admin(login):
            notify(self, "Last admin", "The team needs at least one admin.")
            return
        self.state.team.members.pop(login, None)
        self.state.team_edited(f"Remove {login} from the team")
