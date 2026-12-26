"""The frame every header page shares (Packages, History, Tools and libraries, Bootloaders,
Team): a back link, the title with the page's actions on the same line, and a content column
that stops growing on very wide windows so rows stay readable."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

MAX_WIDTH = 1792   # content column: full width up to 1920 px, so pages line up with the header; wider screens get margins
SIDE = 64


def link(text: str, slot) -> QPushButton:
    b = QPushButton(text)
    b.setObjectName("link")
    b.setCursor(Qt.PointingHandCursor)
    b.clicked.connect(slot)
    return b


def button(text: str, slot, primary: bool = False) -> QPushButton:
    b = QPushButton(text)
    if primary:
        b.setObjectName("primary")
    b.setCursor(Qt.PointingHandCursor)
    b.clicked.connect(slot)
    return b


class PageFrame:
    """Builds the frame on `owner` (which has a `back` signal). Use `.actions` for the buttons
    on the title line, `.body` for the content, or `.scroll_list()` for a list of rows."""

    def __init__(self, owner: QWidget, title: str, subtitle: str = ""):
        row = QHBoxLayout(owner)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        column = QWidget()
        column.setMaximumWidth(MAX_WIDTH + 2 * SIDE)
        row.addStretch(0)
        row.addWidget(column, 1)
        row.addStretch(0)
        self.body = QVBoxLayout(column)
        self.body.setContentsMargins(SIDE, 18, SIDE, 22)
        self.body.setSpacing(0)
        top = QHBoxLayout()
        top.addWidget(link("‹  All boards", owner.back.emit))
        top.addStretch()
        self.body.addLayout(top)
        self.body.addSpacing(18)
        head = QHBoxLayout()
        head.setSpacing(10)
        t = QLabel(title)
        t.setObjectName("h1")
        head.addWidget(t, 0, Qt.AlignBottom)
        head.addStretch()
        self.actions = head
        self.body.addLayout(head)
        self.subtitle = QLabel(subtitle)
        self.subtitle.setObjectName("muted")
        self.subtitle.setWordWrap(True)
        self.body.addSpacing(4)
        self.body.addWidget(self.subtitle)
        self.subtitle.setVisible(bool(subtitle))   # after it's in the layout
        self.body.addSpacing(18)

    def scroll_list(self, spacing: int = 10) -> QVBoxLayout:
        host = QWidget()
        lay = QVBoxLayout(host)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(spacing)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setWidget(host)
        area.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        self.body.addWidget(area, 1)
        self.host = host
        return lay


def clear(lay) -> None:
    """Remove every row now (not later), so nothing old is measured or flashes."""
    while lay.count():
        item = lay.takeAt(0)
        w = item.widget()
        if w:
            w.setParent(None)
            w.deleteLater()


def empty_state(title: str, text: str = "", action: QPushButton | None = None) -> QFrame:
    """A quiet panel for a page with nothing on it yet: what's missing, and the one thing to do."""
    f = QFrame()
    f.setObjectName("panel")
    v = QVBoxLayout(f)
    v.setContentsMargins(32, 36, 32, 36)
    v.setSpacing(6)
    t = QLabel(title)
    t.setObjectName("panelTitle")
    t.setAlignment(Qt.AlignCenter)
    v.addWidget(t)
    if text:
        s = QLabel(text)
        s.setObjectName("muted")
        s.setWordWrap(True)
        s.setAlignment(Qt.AlignCenter)
        v.addWidget(s)
    if action is not None:
        v.addSpacing(10)
        h = QHBoxLayout()
        h.addStretch()
        h.addWidget(action)
        h.addStretch()
        v.addLayout(h)
    return f
