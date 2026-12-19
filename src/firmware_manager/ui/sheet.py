"""Building blocks for dialogs, in the same style as the main pages.

A Sheet is a dialog with a title, optional subtitle, one or more rounded sections
(the same cards as the home page), and a footer with the main action on the right.
Rows can be hidden when they don't apply, and rarely-needed rows go in an "Advanced"
section that starts collapsed.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout,
    QWidget,
)

from . import theme


class Section(QFrame):
    """A rounded card holding label/field rows."""

    def __init__(self, title: str = "", hint: str = ""):
        super().__init__()
        self.setObjectName("panel")
        self.outer = QVBoxLayout(self)
        self.outer.setContentsMargins(20, 14, 20, 14)
        self.outer.setSpacing(6)
        if title:
            t = QLabel(title)
            t.setObjectName("panelTitle")
            self.outer.addWidget(t)
        if hint:
            h = QLabel(hint)
            h.setObjectName("muted")
            h.setWordWrap(True)
            self.outer.addWidget(h)
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(18)
        self.grid.setVerticalSpacing(10)
        self.grid.setColumnMinimumWidth(0, 120)
        self.grid.setColumnStretch(1, 1)
        self.outer.addLayout(self.grid)
        self.rows: dict[str, tuple[QLabel, QWidget]] = {}

    def row(self, key: str, label: str, field: QWidget, hint: str = "") -> QWidget:
        r = self.grid.rowCount()
        if isinstance(field, QLabel):
            field.setMinimumHeight(24)
        lbl = QLabel(label)
        lbl.setMinimumHeight(24)
        lbl.setObjectName("muted")
        lbl.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        holder = field
        if hint:
            holder = QWidget()
            v = QVBoxLayout(holder)
            v.setContentsMargins(0, 0, 0, 0)
            v.setSpacing(3)
            v.addWidget(field)
            h = QLabel(hint)
            h.setObjectName("muted")
            h.setWordWrap(True)
            h.setStyleSheet("font-size:9pt;")
            v.addWidget(h)
            lbl.setAlignment(Qt.AlignLeft | Qt.AlignTop)
            lbl.setContentsMargins(0, 6, 0, 0)
        self.grid.addWidget(lbl, r, 0)
        self.grid.addWidget(holder, r, 1)
        self.rows[key] = (lbl, holder)
        return field

    def full(self, widget: QWidget) -> QWidget:
        self.grid.addWidget(widget, self.grid.rowCount(), 0, 1, 2)
        return widget

    def show_row(self, key: str, visible: bool) -> None:
        lbl, w = self.rows[key]
        lbl.setVisible(visible)
        w.setVisible(visible)


class Expander(QWidget):
    """'Advanced ›' link that shows or hides a section."""

    def __init__(self, text: str, section: QWidget):
        super().__init__()
        self.text, self.section = text, section
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 0, 0, 0)
        self.btn = QPushButton()
        self.btn.setObjectName("link")
        self.btn.setCursor(Qt.PointingHandCursor)
        self.btn.clicked.connect(self.toggle)
        lay.addWidget(self.btn)
        lay.addStretch()
        section.hide()
        self._label()

    def toggle(self) -> None:
        self.section.setVisible(not self.section.isVisible())
        self._label()
        self.window().adjustSize()

    def _label(self) -> None:
        self.btn.setText(f"{self.text}  {'⌃' if self.section.isVisible() else '⌄'}")


class Segmented(QWidget):
    """A row of mutually exclusive pill buttons. `more` options sit behind a "More" menu pill,
    which takes the chosen option's name while it is selected."""

    changed = Signal(str)

    def __init__(self, options: list[tuple[str, str]], current: str, more: list[tuple[str, str]] = ()):
        super().__init__()
        self.value = current
        self.more = list(more)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.buttons: dict[str, QPushButton] = {}
        for key, label in options:
            b = QPushButton(label)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setObjectName("seg")
            b.clicked.connect(lambda _c=False, k=key: self.set(k, emit=True))
            lay.addWidget(b)
            self.buttons[key] = b
        self.more_btn = None
        if self.more:
            from PySide6.QtWidgets import QMenu

            self.more_btn = QPushButton()
            self.more_btn.setCheckable(True)
            self.more_btn.setCursor(Qt.PointingHandCursor)
            self.more_btn.setObjectName("seg")
            menu = QMenu(self.more_btn)
            for key, label in self.more:
                menu.addAction(label, lambda k=key: self.set(k, emit=True))
            self.more_btn.clicked.connect(lambda: (self.more_btn.setChecked(self.value in dict(self.more)),
                                                   menu.exec(self.more_btn.mapToGlobal(
                                                       self.more_btn.rect().bottomLeft()))))
            lay.addWidget(self.more_btn)
        lay.addStretch()
        self.set(current)

    def set(self, key: str, emit: bool = False) -> None:
        self.value = key
        for k, b in self.buttons.items():
            b.setChecked(k == key)
        if self.more_btn is not None:
            extra = dict(self.more).get(key)
            self.more_btn.setChecked(extra is not None)
            self.more_btn.setText(f"{extra}  ⌄" if extra else "More  ⌄")
        if emit:
            self.changed.emit(key)


class Sheet(QDialog):
    """Base dialog: title, sections, footer."""

    def __init__(self, title: str, subtitle: str = "", parent=None, width: int = 560, scroll: bool = False):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setObjectName("sheet")
        self.setMinimumWidth(width)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 20)
        lay.setSpacing(0)
        t = QLabel(title)
        t.setObjectName("sheetTitle")
        t.setWordWrap(True)
        lay.addWidget(t)
        self.subtitle = QLabel(subtitle)
        self.subtitle.setObjectName("muted")
        self.subtitle.setWordWrap(True)
        self.subtitle.setVisible(bool(subtitle))
        for lbl in (t, self.subtitle):  # word-wrapped labels need a width to size their height
            lbl.setMinimumWidth(width - 56)
            lbl.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        lay.addSpacing(4)
        lay.addWidget(self.subtitle)
        lay.addSpacing(16)

        self.body = QVBoxLayout()
        self.body.setSpacing(12)
        if scroll:
            host = QWidget()
            host.setLayout(self.body)
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setWidget(host)
            area.setFrameShape(QFrame.NoFrame)
            area.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            lay.addWidget(area, 1)
        else:
            lay.addLayout(self.body)
        lay.addSpacing(18)

        self.footer = QHBoxLayout()
        self.footer.setSpacing(10)
        self.footer_left = QHBoxLayout()
        self.footer.addLayout(self.footer_left)
        self.footer.addStretch()
        lay.addLayout(self.footer)

    def add(self, w: QWidget) -> QWidget:
        self.body.addWidget(w)
        return w

    def showEvent(self, e):
        super().showEvent(e)
        self.adjustSize()  # wrapped labels know their real height once the dialog has a width

    def button(self, text: str, slot=None, primary: bool = False, danger: bool = False,
               left: bool = False) -> QPushButton:
        b = QPushButton(text)
        b.setCursor(Qt.PointingHandCursor)
        if primary:
            b.setObjectName("primary")
            b.setDefault(True)
        elif danger:
            b.setObjectName("dangerLink")
        if slot:
            b.clicked.connect(slot)
        (self.footer_left if left else self.footer).addWidget(b)
        return b


def notify(parent, title: str, text: str, kind: str = "info") -> None:
    """A small message sheet with one button. kind: info, ok, error."""
    colour = {"ok": theme.GOOD, "error": theme.BAD}.get(kind)
    s = Sheet(title, parent=parent, width=420)
    body = QLabel(text)
    body.setWordWrap(True)
    body.setTextFormat(Qt.RichText if "<" in text else Qt.PlainText)
    if colour:
        dot = QLabel(f"<span style='color:{colour}; font-size:14pt'>●</span>")
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(dot, 0, Qt.AlignTop)
        h.addWidget(body, 1)
        s.add(row)
    else:
        s.add(body)
    s.button("OK", s.accept, primary=True)
    s.exec()


def ask(parent, title: str, text: str, yes: str, no: str = "Cancel", danger: bool = False) -> bool:
    s = Sheet(title, parent=parent, width=420)
    body = QLabel(text)
    body.setWordWrap(True)
    body.setObjectName("muted")
    s.add(body)
    s.button(no, s.reject)
    b = s.button(yes, s.accept, primary=not danger)
    if danger:
        b.setObjectName("danger")
    return s.exec() == QDialog.Accepted
