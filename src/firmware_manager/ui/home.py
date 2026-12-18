"""Home page: a profile-picker style screen. One big tile per board."""

from __future__ import annotations

from datetime import datetime, timezone

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QGraphicsOpacityEffect, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QSizePolicy, QVBoxLayout, QWidget,
)

from ..config import Board
from .state import AppState
from .theme import BG, MUTED, TEXT, style_pill

TILE = 168


def ago(dt: datetime) -> str:
    secs = (datetime.now(timezone.utc) - dt).total_seconds()
    for unit, n in (("d", 86400), ("h", 3600), ("m", 60)):
        if secs >= n:
            return f"{int(secs // n)}{unit} ago"
    return "just now"


def _shade(hex_color: str, factor: float) -> QColor:
    c = QColor(hex_color)
    return QColor(int(c.red() * factor), int(c.green() * factor), int(c.blue() * factor))


def _initials(name: str) -> str:
    words = [w for w in name.replace("-", " ").split() if w]
    if len(words) >= 2:
        return (words[0][0] + words[1][0]).upper()
    return name.upper() if len(name) <= 5 else name[:4].upper()


class Art(QWidget):
    """Square artwork: the board picture, or its initials on a colour gradient."""

    def __init__(self, board: Board | None, size: int = TILE):
        super().__init__()
        self.board = board
        self.setFixedSize(size, size)
        self.hover = False
        self.badge: QColor | None = None
        self._pix = None
        if board and board.image_path():
            self._pix = QPixmap(str(board.image_path()))

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.rect().adjusted(3, 3, -3, -3)
        path = QPainterPath()
        path.addRoundedRect(r, 6, 6)
        p.setClipPath(path)
        if self.board is None:  # "add" tile
            p.fillRect(r, QColor(BG))
            p.setClipping(False)
            p.setPen(QColor(TEXT if self.hover else MUTED))
            f = p.font()
            f.setPointSize(56)
            f.setWeight(f.Weight.Light)
            p.setFont(f)
            p.drawText(r, Qt.AlignCenter, "+")
        elif self._pix and not self._pix.isNull():
            scaled = self._pix.scaled(r.size(), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            p.drawPixmap(r.x() - (scaled.width() - r.width()) // 2,
                         r.y() - (scaled.height() - r.height()) // 2, scaled)
        else:
            g = QLinearGradient(r.topLeft(), r.bottomRight())
            g.setColorAt(0, QColor(self.board.color))
            g.setColorAt(1, _shade(self.board.color, 0.4))
            p.fillRect(r, g)
            p.setPen(QColor(255, 255, 255, 240))
            f = p.font()
            text = _initials(self.board.name)
            base = {1: 44, 2: 40, 3: 36, 4: 28}.get(len(text), 23)
            f.setPointSize(max(12, int(base * self.width() / TILE)))
            f.setWeight(f.Weight.Black)
            p.setFont(f)
            p.drawText(r, Qt.AlignCenter, text)
        p.setClipping(False)
        if self.badge is not None:  # status dot, top right
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(BG))
            p.drawEllipse(r.right() - 28, r.top() + 8, 20, 20)
            p.setBrush(self.badge)
            p.drawEllipse(r.right() - 24, r.top() + 12, 12, 12)
        if self.hover:
            pen = p.pen()
            pen.setColor(QColor(TEXT))
            pen.setWidth(3)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(-1, -1, 1, 1), 7, 7)
        p.end()


class BoardTile(QWidget):
    clicked = Signal(str)

    def __init__(self, board: Board | None, state: AppState, size: int = TILE):
        super().__init__()
        self.board, self.state = board, state
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedWidth(size + 24)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.art = Art(board, size)
        lay.addWidget(self.art, 0, Qt.AlignHCenter)
        lay.addSpacing(4)
        self.name = QLabel(board.name if board else "Add board")
        self.name.setObjectName("tileName")
        self.name.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.name)
        self.version = QLabel()
        self.pill = QLabel()   # status line
        self.suite = QLabel()
        for w in (self.version, self.pill, self.suite):
            w.setObjectName("tileStatus")
            w.setAlignment(Qt.AlignCenter)
            lay.addWidget(w)
        lay.addStretch()
        self.refresh()

    def refresh(self) -> None:
        b = self.board
        if b is None:
            for w in (self.version, self.pill, self.suite):
                w.hide()
            return
        st = self.state.status(b.id)
        self.art.badge = QColor(st.color) if st.state.value in ("update", "failed") else None
        cur = self.state.history.current(b.id)
        self.version.setText(cur.tag if cur else "no flash recorded")
        if b.id in self.state.loading:
            self.pill.setText("checking…")
        else:
            style_pill(self.pill, st.label, st.color)
        wanted, ok = self.state.suite_match(b.id)
        if wanted and not ok:
            self.suite.setText(f"Suite wants {wanted}")
            self.suite.show()
        else:
            self.suite.hide()
        lines = [f"{b.name} · {b.description}" if b.description else b.name]
        lines.append(f"On car: {cur.tag} ({ago(cur.finished_at)})" if cur else "On car: unknown")
        lines.append(f"Latest: {st.latest_tag or '-'}")
        self.setToolTip("\n".join(lines))
        self.art.update()

    def enterEvent(self, e):
        self.art.hover = True
        self.name.setStyleSheet(f"color:{TEXT};")
        self.art.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self.art.hover = False
        self.name.setStyleSheet("")
        self.art.update()
        super().leaveEvent(e)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit(self.board.id if self.board else "")
        super().mouseReleaseEvent(e)


class HomePage(QWidget):
    open_board = Signal(str)
    add_board = Signal()
    edit_board = Signal(str)
    manage_suites = Signal()

    def __init__(self, state: AppState):
        super().__init__()
        self.state = state
        self.tiles: dict[str, BoardTile] = {}
        self.managing = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(40, 0, 40, 24)
        outer.addStretch(1)

        self.question = QLabel("Which board?")
        self.question.setObjectName("question")
        self.question.setAlignment(Qt.AlignCenter)
        outer.addWidget(self.question)
        outer.addSpacing(6)
        self.summary = QLabel()
        self.summary.setObjectName("soft")
        self.summary.setAlignment(Qt.AlignCenter)
        outer.addWidget(self.summary)
        outer.addSpacing(36)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        outer.addWidget(self.scroll)
        outer.addSpacing(44)

        bottom = QHBoxLayout()
        bottom.addStretch()
        self.manage_btn = QPushButton("MANAGE BOARDS")
        self.manage_btn.clicked.connect(self._toggle_manage)
        bottom.addWidget(self.manage_btn)
        bottom.addSpacing(14)
        suites_btn = QPushButton("SUITES")
        suites_btn.clicked.connect(self.manage_suites)
        bottom.addWidget(suites_btn)
        bottom.addSpacing(14)
        self.suite_combo = QComboBox()
        self.suite_combo.setMinimumWidth(190)
        self.suite_combo.setToolTip("The suite every board is checked against")
        self.suite_combo.currentIndexChanged.connect(self._suite_picked)
        bottom.addWidget(self.suite_combo)
        bottom.addStretch()
        outer.addLayout(bottom)
        outer.addStretch(1)
        outer.setStretch(0, 1)

        state.boards_changed.connect(self.rebuild)
        state.releases_changed.connect(self._refresh_one)
        state.history_changed.connect(self._refresh_one)
        state.suites_changed.connect(self._suites_changed)
        self.rebuild()
        self._fill_suites()

    # tiles --------------------------------------------------------------------
    def rebuild(self) -> None:
        host = QWidget()
        grid = QGridLayout(host)
        grid.setHorizontalSpacing(22)
        grid.setVerticalSpacing(30)
        grid.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.tiles.clear()
        items = list(self.state.boards) + [None]
        size, cols = self._layout_for(self.width(), len(items))
        for i, b in enumerate(items):
            t = BoardTile(b, self.state, size)
            t.clicked.connect(self._tile_clicked)
            if b is not None:
                self.tiles[b.id] = t
            grid.addWidget(t, i // cols, i % cols)
        self.scroll.setWidget(host)
        self._layout = (size, cols)
        rows = (len(items) + cols - 1) // cols
        row_h = size + 120
        self.scroll.setFixedHeight(min(rows * row_h + (rows - 1) * 30, max(row_h, self.height() - 330)))
        self._update_summary()
        self._apply_manage_look()

    @staticmethod
    def _layout_for(width: int, count: int) -> tuple[int, int]:
        """Tile size and columns: one row if the tiles fit at a decent size, else wrap."""
        avail = max(width, 900) - 120
        gap = 46  # tile padding + grid spacing
        size = min(TILE, avail // count - gap)
        if size >= 112:
            return size, count
        return TILE, max(2, avail // (TILE + gap))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self._layout_for(self.width(), len(self.state.boards) + 1) != getattr(self, "_layout", None):
            self.rebuild()

    def _tile_clicked(self, board_id: str) -> None:
        if not board_id:
            self.add_board.emit()
        elif self.managing:
            self.edit_board.emit(board_id)
        else:
            self.open_board.emit(board_id)

    def _toggle_manage(self) -> None:
        self.managing = not self.managing
        self._apply_manage_look()

    def _apply_manage_look(self) -> None:
        self.question.setText("Manage boards" if self.managing else "Which board?")
        self.manage_btn.setText("DONE" if self.managing else "MANAGE BOARDS")
        self.manage_btn.setStyleSheet(
            f"background:{TEXT}; color:#000; border-color:{TEXT}; font-weight:700;" if self.managing else "")
        for t in self.tiles.values():
            if self.managing:
                eff = QGraphicsOpacityEffect(t.art)
                eff.setOpacity(0.5)
                t.art.setGraphicsEffect(eff)
            else:
                t.art.setGraphicsEffect(None)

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

        n = len(self.state.boards)
        states = [self.state.status(b.id).state for b in self.state.boards]
        updates = states.count(State.UPDATE_AVAILABLE)
        failed = states.count(State.LAST_FLASH_FAILED)
        parts = [f"{n} board{'s' if n != 1 else ''}"]
        if updates:
            parts.append(f"{updates} update{'s' if updates != 1 else ''} available")
        if failed:
            parts.append(f"{failed} failed flash{'es' if failed != 1 else ''}")
        if n and not updates and not failed:
            parts.append("nothing to update")
        self.summary.setText("  ·  ".join(parts))

    # suites -------------------------------------------------------------------
    def _fill_suites(self) -> None:
        self.suite_combo.blockSignals(True)
        self.suite_combo.clear()
        self.suite_combo.addItem("No target suite", "")
        for s in self.state.suites.suites:
            self.suite_combo.addItem(f"Target: {s.name}", s.id)
        idx = self.suite_combo.findData(self.state.suites.active_id)
        self.suite_combo.setCurrentIndex(max(0, idx))
        self.suite_combo.blockSignals(False)

    def _suite_picked(self, _i: int) -> None:
        self.state.suites.set_active(self.suite_combo.currentData() or "")
        self.state.suites_edited(f"Activate suite {self.suite_combo.currentText()}")

    def _suites_changed(self) -> None:
        self._fill_suites()
        self.refresh_all()
