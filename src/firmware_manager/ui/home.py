"""Home page: one tile per board."""

from __future__ import annotations

from datetime import datetime, timezone

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout,
    QWidget,
)

from ..config import Board
from .state import AppState
from .theme import MUTED, style_pill


def ago(dt: datetime) -> str:
    secs = (datetime.now(timezone.utc) - dt).total_seconds()
    for unit, n in (("d", 86400), ("h", 3600), ("m", 60)):
        if secs >= n:
            return f"{int(secs // n)}{unit} ago"
    return "just now"


class BoardTile(QFrame):
    clicked = Signal(str)

    def __init__(self, board: Board, state: AppState):
        super().__init__()
        self.board, self.state = board, state
        self.setObjectName("tile")
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(280, 250)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 12)
        lay.setSpacing(4)

        stripe = QFrame()
        stripe.setFixedHeight(6)
        stripe.setStyleSheet(f"background:{board.color}; border-top-left-radius:12px; border-top-right-radius:12px;")
        lay.addWidget(stripe)

        self.image = QLabel()
        self.image.setAlignment(Qt.AlignCenter)
        self.image.setFixedHeight(90)
        lay.addWidget(self.image)

        body = QVBoxLayout()
        body.setContentsMargins(14, 0, 14, 0)
        body.setSpacing(3)
        name = QLabel(board.name)
        name.setObjectName("h2")
        body.addWidget(name)
        desc = QLabel(board.description or board.repo)
        desc.setObjectName("muted")
        body.addWidget(desc)
        self.flashed = QLabel()
        self.latest = QLabel()
        self.latest.setObjectName("muted")
        self.suite = QLabel()
        self.pill = QLabel()
        for w in (self.flashed, self.latest, self.suite):
            body.addWidget(w)
        body.addStretch()
        body.addWidget(self.pill, 0, Qt.AlignLeft)
        lay.addLayout(body)
        self.refresh()

    def refresh(self) -> None:
        b = self.board
        img = b.image_path()
        if img:
            pm = QPixmap(str(img)).scaled(240, 90, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self.image.setPixmap(pm)
        else:
            self.image.setText(f'<span style="font-size:28pt; color:{b.color}; font-weight:700">{b.name[:4].upper()}</span>')

        st = self.state.status(b.id)
        cur = self.state.history.current(b.id)
        if cur:
            self.flashed.setText(f"On car: <b>{cur.tag}</b> <span style='color:{MUTED}'>({ago(cur.finished_at)})</span>")
        else:
            self.flashed.setText("On car: <b>unknown</b>")
        if b.id in self.state.loading:
            self.latest.setText("Latest: checking GitHub...")
        elif b.id in self.state.release_errors:
            self.latest.setText("Latest: offline / error")
        else:
            self.latest.setText(f"Latest: {st.latest_tag or 'no releases'}")
        wanted, ok = self.state.suite_match(b.id)
        if wanted:
            mark = "✓" if ok else "✗"
            color = "#27ae60" if ok else "#eb5757"
            self.suite.setText(f"<span style='color:{color}'>{mark} Suite wants {wanted}</span>")
            self.suite.show()
        else:
            self.suite.hide()
        style_pill(self.pill, st.label, st.color)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit(self.board.id)
        super().mouseReleaseEvent(e)


class HomePage(QWidget):
    open_board = Signal(str)
    add_board = Signal()
    manage_suites = Signal()

    def __init__(self, state: AppState):
        super().__init__()
        self.state = state
        self.tiles: dict[str, BoardTile] = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 20, 24, 20)

        head = QHBoxLayout()
        titles = QVBoxLayout()
        h = QLabel("Car firmware")
        h.setObjectName("h1")
        titles.addWidget(h)
        self.summary = QLabel()
        self.summary.setObjectName("muted")
        titles.addWidget(self.summary)
        head.addLayout(titles)
        head.addStretch()
        head.addWidget(QLabel("Suite:"))
        self.suite_combo = QComboBox()
        self.suite_combo.setMinimumWidth(180)
        self.suite_combo.currentIndexChanged.connect(self._suite_picked)
        head.addWidget(self.suite_combo)
        suites_btn = QPushButton("Suites…")
        suites_btn.clicked.connect(self.manage_suites)
        head.addWidget(suites_btn)
        add_btn = QPushButton("+ Add board")
        add_btn.clicked.connect(self.add_board)
        head.addWidget(add_btn)
        outer.addLayout(head)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        outer.addWidget(self.scroll)

        state.boards_changed.connect(self.rebuild)
        state.releases_changed.connect(self._refresh_one)
        state.history_changed.connect(self._refresh_one)
        state.suites_changed.connect(self._suites_changed)
        self.rebuild()
        self._fill_suites()

    def rebuild(self) -> None:
        host = QWidget()
        grid = QGridLayout(host)
        grid.setSpacing(18)
        grid.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.tiles.clear()
        cols = max(1, (self.width() - 60) // 300) if self.width() > 400 else 3
        for i, b in enumerate(self.state.boards):
            t = BoardTile(b, self.state)
            t.clicked.connect(self.open_board)
            self.tiles[b.id] = t
            grid.addWidget(t, i // cols, i % cols)
        self.scroll.setWidget(host)
        self._cols = cols
        self._update_summary()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        cols = max(1, (self.width() - 60) // 300)
        if cols != getattr(self, "_cols", cols):
            self.rebuild()

    def _refresh_one(self, board_id: str) -> None:
        t = self.tiles.get(board_id)
        if t:
            t.refresh()
        self._update_summary()

    def refresh_all(self) -> None:
        for t in self.tiles.values():
            t.refresh()
        self._update_summary()

    def _update_summary(self) -> None:
        from ..status import State

        counts = {"update": 0, "ok": 0, "other": 0}
        for b in self.state.boards:
            s = self.state.status(b.id).state
            if s == State.UPDATE_AVAILABLE:
                counts["update"] += 1
            elif s == State.UP_TO_DATE:
                counts["ok"] += 1
            else:
                counts["other"] += 1
        n = len(self.state.boards)
        self.summary.setText(
            f"{n} boards · {counts['ok']} up to date · {counts['update']} with updates · "
            f"{counts['other']} unknown or not yet flashed with this tool"
        )

    # suites -------------------------------------------------------------------
    def _fill_suites(self) -> None:
        self.suite_combo.blockSignals(True)
        self.suite_combo.clear()
        self.suite_combo.addItem("(none)", "")
        for s in self.state.suites.suites:
            self.suite_combo.addItem(s.name, s.id)
        idx = self.suite_combo.findData(self.state.suites.active_id)
        self.suite_combo.setCurrentIndex(max(0, idx))
        self.suite_combo.blockSignals(False)

    def _suite_picked(self, _i: int) -> None:
        self.state.suites.set_active(self.suite_combo.currentData() or "")
        self.state.suites_edited(f"Activate suite {self.suite_combo.currentText()}")

    def _suites_changed(self) -> None:
        self._fill_suites()
        self.refresh_all()
