"""Building blocks for dialogs, in the same style as the main pages.

A Sheet is a dialog with a title, optional subtitle, one or more rounded sections
(the same cards as the home page), and a footer with the main action on the right.
Rows can be hidden when they don't apply, and rarely-needed rows go in an "Advanced"
section that starts collapsed.
"""

from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt, QTimer, Signal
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
        self.grid.setColumnMinimumWidth(0, 175)
        self.grid.setColumnStretch(1, 1)
        self.outer.addLayout(self.grid)
        self.rows: dict[str, tuple[QWidget, QWidget]] = {}

    def row(self, key: str, label: str, field: QWidget, hint: str = "") -> QWidget:
        """Add a label/field row. A hint shows as an ⓘ next to the label, with the text on hover."""
        r = self.grid.rowCount()
        if isinstance(field, QLabel):
            field.setMinimumHeight(24)
        lbl = QWidget()
        lh = QHBoxLayout(lbl)
        lh.setContentsMargins(0, 0, 0, 0)
        lh.setSpacing(5)
        text = QLabel(label)
        text.setObjectName("muted")
        text.setMinimumHeight(24)
        lh.addWidget(text)
        if hint:
            lh.addWidget(info_icon(hint))
        lh.addStretch()
        self.grid.addWidget(lbl, r, 0, Qt.AlignLeft | Qt.AlignVCenter)
        self.grid.addWidget(field, r, 1)
        self.rows[key] = (lbl, field)
        return field

    def full(self, widget: QWidget) -> QWidget:
        self.grid.addWidget(widget, self.grid.rowCount(), 0, 1, 2)
        return widget

    def reserve(self, height: int) -> None:
        """Keep this card at least `height` tall, rows at the top, so showing or hiding rows
        doesn't move anything below it."""
        if not getattr(self, "_stretched", False):
            self.outer.addStretch(1)
            self._stretched = True
        self.setMinimumHeight(height)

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
    """A row of mutually exclusive pill buttons."""

    changed = Signal(str)

    def __init__(self, options: list[tuple[str, str]], current: str):
        super().__init__()
        self.value = current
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
            b.setMinimumWidth(b.sizeHint().width())   # never squeezed into clipped text
            lay.addWidget(b)
            self.buttons[key] = b
        lay.addStretch()
        self.set(current)

    def set(self, key: str, emit: bool = False) -> None:
        self.value = key
        for k, b in self.buttons.items():
            b.setChecked(k == key)
        if emit:
            self.changed.emit(key)


def info_icon(text: str) -> QLabel:
    """A small ⓘ that explains something on hover."""
    i = QLabel("i")
    i.setObjectName("info")
    i.setAlignment(Qt.AlignCenter)
    i.setFixedSize(16, 16)
    i.setToolTip(text)
    i.setCursor(Qt.WhatsThisCursor)
    return i


SAFETY = (
    "Ensure the car is powered on",
    "Do not program while the tractive system is active",
    "Do not unplug the umbilical during programming",
)


class SafetyBox(QFrame):
    """Red box with the rules for programming the car."""

    def __init__(self, lines=SAFETY, width: int = 460):
        super().__init__()
        self.setObjectName("safety")
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 12, 16, 12)
        v.setSpacing(6)
        head = QLabel("Before you program")
        head.setObjectName("safetyTitle")
        head.setMinimumHeight(22)
        v.addWidget(head)
        for line in lines:
            row = QLabel(f"•  {line}")
            row.setObjectName("safetyText")
            row.setWordWrap(True)
            row.setMinimumWidth(width - 32)
            row.setMinimumHeight(22)  # wrapped labels need a width to size their height
            row.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
            v.addWidget(row)


class Sheet(QDialog):
    """Base dialog: title, sections, footer."""

    def __init__(self, title: str, subtitle: str = "", parent=None, width: int = 560, scroll: bool = False):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setObjectName("sheet")
        # No Windows title bar: the sheet draws its own title and close button, and drags from anywhere empty.
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setMinimumWidth(width)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 22, 18, 20)
        lay.setSpacing(0)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        t = QLabel(title)
        t.setObjectName("sheetTitle")
        t.setWordWrap(True)
        top.addWidget(t, 1)
        self.close_btn = QPushButton("✕")
        self.close_btn.setObjectName("sheetClose")
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.setFocusPolicy(Qt.NoFocus)
        self.close_btn.setFixedSize(30, 30)
        self.close_btn.clicked.connect(self.reject)
        top.addWidget(self.close_btn, 0, Qt.AlignTop)
        lay.addLayout(top)
        self.title_lbl = t
        self.subtitle = QLabel(subtitle)
        self.subtitle.setObjectName("muted")
        self.subtitle.setWordWrap(True)
        self.subtitle.setContentsMargins(0, 0, 10, 0)
        for lbl in (t, self.subtitle):  # word-wrapped labels need a width to size their height
            lbl.setMinimumWidth(width - 56 - (40 if lbl is t else 0))
            lbl.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        lay.addSpacing(4)
        lay.addWidget(self.subtitle)
        self.subtitle.setVisible(bool(subtitle))   # only once it's inside the sheet, or it flashes up as its own window
        lay.addSpacing(16)

        self.body = QVBoxLayout()
        self.body.setSpacing(12)
        self.body.setContentsMargins(0, 0, 10, 0)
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
        self.footer.setContentsMargins(0, 0, 10, 0)
        self.footer_left = QHBoxLayout()
        self.footer.addLayout(self.footer_left)
        self.footer.addStretch()
        lay.addStretch(1)   # spare height (see settle) goes here, so the footer never moves
        lay.addLayout(self.footer)

    def add(self, w: QWidget) -> QWidget:
        self.body.addWidget(w)
        return w

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self.windowHandle():
            self.windowHandle().startSystemMove()
        super().mousePressEvent(e)

    def settle(self, states: list) -> None:
        """Make the sheet tall enough for its tallest state, so choosing an option shows or hides
        rows inside it instead of resizing the window under the mouse. Each state is a callable
        that puts the sheet in that state; the last one should restore the current state."""
        tallest, cards = 0, {}
        for put in states:
            put()
            for sec in self.findChildren(Section):
                sec.layout().invalidate()
                sec.layout().activate()
            self.layout().invalidate()
            self.layout().activate()
            tallest = max(tallest, self.sizeHint().height())
            for sec in self.findChildren(Section):   # and each card for its own tallest state
                if sec.isVisibleTo(self):
                    cards[sec] = max(cards.get(sec, 0), sec.sizeHint().height())
        for sec, h in cards.items():
            sec.layout().activate()
            if h > sec.sizeHint().height() or sec in getattr(self, "_varies", ()):
                sec.reserve(h)
        self.setMinimumHeight(tallest)

    def _prepare(self) -> None:
        """Size and place the sheet before it's on screen, and start it invisible: showing it
        first and resizing after was the split-second glitchy window."""
        self.ensurePolished()
        for w in self.findChildren(QWidget):   # styled sizes (fonts, padding) before measuring
            w.ensurePolished()
        for lay in self.findChildren(QVBoxLayout) + self.findChildren(QGridLayout) + [self.layout()]:
            lay.invalidate()
            lay.activate()
        self.adjustSize()
        par = self.parentWidget().window() if self.parentWidget() else None
        if par is not None:
            c = par.geometry().center()
            self.move(c.x() - self.width() // 2, c.y() - self.height() // 2)
        self.setWindowOpacity(0.0)
        self._faded = False
        if not getattr(self, "_rounded", False):
            from .chrome import native_round
            self._rounded = True
            self._native = native_round(self, theme.P.card_line)
            self.setProperty("native", self._native)   # Windows draws the edge: drop the stylesheet one
            self.style().unpolish(self)
            self.style().polish(self)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if not getattr(self, "_native", False):        # no system rounding: round with a mask
            from .chrome import rounded_region
            self.setMask(rounded_region(self))

    def paintEvent(self, e):
        super().paintEvent(e)
        if not getattr(self, "_faded", True):
            # Fade only once the first frame is drawn: busy sheets (history, packages) take
            # longer than the fade to paint, so starting earlier made them just pop up.
            self._faded = True
            QTimer.singleShot(0, self._fade.start)

    def exec(self) -> int:
        self._prepare()
        return super().exec()

    def show(self) -> None:
        self._prepare()
        super().show()

    def showEvent(self, e):
        super().showEvent(e)
        size = self.size()
        self.adjustSize()  # wrapped labels know their real height once the dialog has a width
        par = self.parentWidget().window() if self.parentWidget() else None
        if par is not None and self.size() != size:
            c = par.geometry().center()
            self.move(c.x() - self.width() // 2, c.y() - self.height() // 2)
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(160)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.setEasingCurve(QEasingCurve.OutCubic)
        QTimer.singleShot(150, self._fade_anyway)

    def _fade_anyway(self) -> None:
        """In case no paint arrives while the sheet is invisible."""
        if not self._faded:
            self._faded = True
            self._fade.start()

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
        dot = QLabel(f"<span style='color:{colour}; font-size:{theme.TITLE}pt'>●</span>")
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


class SafetyOrLog(QWidget):
    """The safety box before programming starts; in exactly its place afterwards, the progress
    and the log. Same height either way, so starting a run moves nothing."""

    def __init__(self, width: int, progress: bool = True):
        from PySide6.QtWidgets import QPlainTextEdit, QProgressBar, QStackedLayout

        super().__init__()
        self.stack = QStackedLayout(self)
        self.safety = SafetyBox(width=width)
        self.stack.addWidget(self.safety)
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 2, 0, 0)
        v.setSpacing(8)
        row = QHBoxLayout()
        self.phase = QLabel("Starting…")
        self.phase.setObjectName("soft")
        row.addWidget(self.phase)
        row.addStretch()
        self.pct = QLabel("")
        self.pct.setObjectName("muted")
        row.addWidget(self.pct)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(4)
        if progress:
            v.addLayout(row)
            v.addWidget(self.bar)
        else:
            self.phase.hide()
            self.pct.hide()
            self.bar.hide()
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)
        self.log.setObjectName("runLog")
        v.addWidget(self.log, 1)
        self.stack.addWidget(page)

    def begin(self) -> None:
        self.log.clear()
        self.bar.setValue(0)
        self._phase = None
        if hasattr(self, "phase"):   # a second attempt starts clean
            self.phase.setStyleSheet("")
            self.phase.setText("Starting…")
            self.pct.setText("")
        self.stack.setCurrentIndex(1)

    def progress(self, phase: str, pct: int) -> None:
        import time

        now = time.monotonic()
        if phase != getattr(self, "_phase", None) or pct < getattr(self, "_last_pct", 0):
            self._phase, self._t0 = phase, now   # each phase (download, erase, program) times itself
        self._last_pct = pct
        self.phase.setText(phase)
        left = ""
        elapsed = now - self._t0
        if 8 <= pct < 100 and elapsed > 2:   # enough to go on: say roughly how long is left
            secs = elapsed * (100 - pct) / pct
            left = f"  ·  about {max(1, round(secs))} s left" if secs < 90 else \
                f"  ·  about {round(secs / 60)} min left"
        self.pct.setText(f"{pct}%{left}")
        self.bar.setValue(pct)

    def result(self, ok: bool, text: str) -> None:
        self.phase.setText(text)
        self.phase.setStyleSheet(f"color:{theme.GOOD if ok else theme.BAD}; font-weight:600;")
        self.pct.setText("")
        if ok:
            self.bar.setValue(100)
