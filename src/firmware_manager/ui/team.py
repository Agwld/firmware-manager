"""Team page (admins): who has which role, by GitHub username."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from ..team import ROLE_NAMES, ROLE_TEXT, ROLES
from .pagekit import PageFrame, clear, empty_state, link as _link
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
        frame = PageFrame(self, "Team", "Who can do what, by GitHub username.")
        outer = frame.body
        cards = QHBoxLayout()   # what each role may do, side by side
        cards.setSpacing(12)
        for r in ROLES:
            c = QFrame()
            c.setObjectName("panel")
            v = QVBoxLayout(c)
            v.setContentsMargins(20, 14, 20, 14)
            v.setSpacing(3)
            name = QLabel(ROLE_NAMES[r])
            name.setObjectName("panelTitle")
            v.addWidget(name)
            text = QLabel(ROLE_TEXT[r])
            text.setObjectName("muted")
            text.setWordWrap(True)
            v.addWidget(text)
            v.addStretch()
            cards.addWidget(c, 1)
        outer.addLayout(cards)
        outer.addSpacing(12)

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
        outer.addSpacing(12)
        self.list = frame.scroll_list(10)
        state.team_changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        clear(self.list)
        team = self.state.team
        me = (self.state.settings.github_user or "").lower()
        if not team.members:
            self.list.addWidget(empty_state("No team list", "Everyone has every permission until the first "
                                            "person is added. Adding someone also adds you as an admin."))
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
