"""Window chrome: background, carbon top and bottom bars, light/dark switch."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen, QPixmap, QRadialGradient
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from . import theme

BAR_H = 52
# where the carbon shows, as fractions of the bar width (fade in, full, full, fade out)
HEADER_BAND = (0.30, 0.45, 0.55, 0.68)
FOOTER_BAND = (0.38, 0.58, 0.70, 0.82)


class Background(QWidget):
    """Window background. Dark mode gets a very faint blue glow from the top left."""

    def paintEvent(self, e):
        P = theme.P
        key = (P.name, self.width(), self.height(), self.devicePixelRatioF())
        if getattr(self, "_key", None) != key:   # drawn once per size and mode, then reused
            self._key = key
            dpr = self.devicePixelRatioF()
            self._pm = QPixmap(max(1, round(self.width() * dpr)), max(1, round(self.height() * dpr)))
            self._pm.setDevicePixelRatio(dpr)
            q = QPainter(self._pm)
            self._paint_bg(q)
            q.end()
        p = QPainter(self)
        p.drawPixmap(QRectF(e.rect()), self._pm, QRectF(e.rect().x() * self._pm.devicePixelRatio(),
                                                 e.rect().y() * self._pm.devicePixelRatio(),
                                                 e.rect().width() * self._pm.devicePixelRatio(),
                                                 e.rect().height() * self._pm.devicePixelRatio()))
        p.end()

    def _paint_bg(self, p: QPainter) -> None:
        P = theme.P
        r = QRectF(self.rect())
        g = QLinearGradient(r.topLeft(), r.bottomLeft())
        g.setColorAt(0, QColor(P.bg))
        g.setColorAt(1, QColor(P.bg2))
        p.fillRect(r, g)
        if theme.qcolor(P.glow).alpha():
            glow = QRadialGradient(QPointF(r.width() * 0.2, r.height() * 0.1), max(r.width(), 1) * 0.75)
            c = theme.qcolor(P.glow)
            glow.setColorAt(0, c)
            c2 = QColor(c)
            c2.setAlpha(0)
            glow.setColorAt(0.7, c2)
            p.fillRect(r, glow)


class WindowEdge(QWidget):
    """A thin edge round the whole window when it isn't maximised, drawn on top of everything
    (the carbon bars included) so it's clear where the window ends. Clicks go through it."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        parent.installEventFilter(self)
        self.setGeometry(parent.rect())
        self.raise_()

    def eventFilter(self, obj, e):
        if e.type() in (e.Type.Resize, e.Type.ChildAdded):
            self.setGeometry(obj.rect())
            self.raise_()
        return False

    def paintEvent(self, _e):
        win = self.window()
        if win.isMaximized() or win.isFullScreen():
            return
        p = QPainter(self)
        p.setPen(QPen(theme.qcolor(theme.P.window_edge), 1))
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))
        p.end()


class CarbonBar(QWidget):
    """A 52 px bar in the card colour with a band of carbon twill and a hairline edge."""

    def __init__(self, band: tuple, edge: str):
        super().__init__()
        self.band, self.edge = band, edge
        self.setFixedHeight(BAR_H)
        self.setAttribute(Qt.WA_StyledBackground, False)

    def paintEvent(self, _e):
        P = theme.P
        p = QPainter(self)
        r = QRectF(self.rect())
        p.fillRect(r, QColor(P.bar))
        theme.paint_carbon_band(p, r, *self.band)
        p.setPen(QPen(QColor(P.line), 1))
        y = r.bottom() - 0.5 if self.edge == "bottom" else 0.5
        p.drawLine(QPointF(0, y), QPointF(r.right(), y))
        p.end()


class Logo(QLabel):
    def __init__(self, height: int = 42):
        super().__init__()
        self.h = height
        self.refresh()

    def refresh(self) -> None:
        self.setPixmap(theme.logo_pixmap(self.h, max(2.0, self.devicePixelRatioF())))


class ModeSwitch(QWidget):
    """Two-segment Light | Dark pill."""

    changed = Signal(str)

    def __init__(self, mode: str):
        super().__init__()
        self.mode = mode
        self.setFixedSize(104, 30)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Light or dark mode")

    def set_mode(self, mode: str) -> None:
        self.mode = mode
        self.update()

    def mousePressEvent(self, e):
        mode = "light" if e.position().x() < self.width() / 2 else "dark"
        if mode != self.mode:
            self.mode = mode
            self.changed.emit(mode)
            self.update()

    def paintEvent(self, _e):
        P = theme.P
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(P.toggle))
        p.drawRoundedRect(r, 4, 4)
        half = r.width() / 2
        on = QRectF(3 if self.mode == "light" else half, 3, half - 3, r.height() - 6)
        p.setBrush(QColor(P.toggle_on))
        p.drawRoundedRect(on, 3, 3)
        f = p.font()
        f.setPointSizeF(8.5)
        p.setFont(f)
        for i, (label, m) in enumerate((("Light", "light"), ("Dark", "dark"))):
            p.setPen(QColor(P.fg if self.mode == m else P.muted))
            p.drawText(QRectF(i * half, 0, half, r.height()), Qt.AlignCenter, label)
        p.end()


class WinButton(QPushButton):
    """Minimise / maximise / close, drawn to match the bar instead of the Windows default."""

    def __init__(self, kind: str):
        super().__init__()
        self.kind = kind
        self.setFixedSize(46, BAR_H)
        self.setFocusPolicy(Qt.NoFocus)
        self.setObjectName("winBtn")
        self.setToolTip({"min": "Minimise", "max": "Maximise", "close": "Close"}[kind])

    def paintEvent(self, _e):
        P = theme.P
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        hover = self.underMouse()
        if hover:
            p.fillRect(self.rect(), QColor("#e81123") if self.kind == "close" else QColor(P.hover))
        p.setPen(QPen(QColor("#ffffff" if hover and self.kind == "close" else P.fg), 1.1))
        c = QRectF(self.rect()).center()
        if self.kind == "min":
            p.drawLine(QPointF(c.x() - 5, c.y()), QPointF(c.x() + 5, c.y()))
        elif self.kind == "max":
            if self.window().isMaximized():
                p.drawRect(QRectF(c.x() - 5, c.y() - 3, 8, 8))
                p.drawPolyline([QPointF(c.x() - 3, c.y() - 5), QPointF(c.x() + 5, c.y() - 5),
                                QPointF(c.x() + 5, c.y() + 3)])
            else:
                p.drawRect(QRectF(c.x() - 5, c.y() - 5, 10, 10))
        else:
            p.drawLine(QPointF(c.x() - 5, c.y() - 5), QPointF(c.x() + 5, c.y() + 5))
            p.drawLine(QPointF(c.x() + 5, c.y() - 5), QPointF(c.x() - 5, c.y() + 5))
        p.end()

    def enterEvent(self, e):
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self.update()
        super().leaveEvent(e)


def toggle_max(w: QWidget) -> None:
    w.showNormal() if w.isMaximized() else w.showMaximized()


class Header(CarbonBar):
    home = Signal()
    nav = Signal(str)          # key of the nav link clicked
    mode_changed = Signal(str)

    def __init__(self, links: list[tuple[str, str]], mode: str):
        super().__init__(HEADER_BAND, "bottom")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(64, 0, 0, 0)
        lay.setSpacing(0)
        self.logo = Logo(42)
        self.logo.setCursor(Qt.PointingHandCursor)
        self.logo.mousePressEvent = lambda _e: self.home.emit()
        lay.addWidget(self.logo)
        lay.addSpacing(12)
        brand = QLabel("SUFST")
        brand.setStyleSheet("font-size:12pt; font-weight:800; letter-spacing:0.5px;")
        lay.addWidget(brand)
        lay.addSpacing(10)
        sub = QLabel("Firmware")
        sub.setObjectName("muted")
        sub.setStyleSheet("font-size:12pt; font-weight:500;")
        lay.addWidget(sub)
        lay.addStretch()
        self.buttons: dict[str, QPushButton] = {}
        for key, text in links:
            b = QPushButton(text)
            b.setObjectName("nav")
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _c=False, k=key: self.nav.emit(k))
            lay.addWidget(b)
            lay.addSpacing(22)
            self.buttons[key] = b
        lay.addSpacing(8)
        self.switch = ModeSwitch(mode)
        self.switch.changed.connect(self.mode_changed)
        lay.addWidget(self.switch)
        lay.addSpacing(28)
        self.win_buttons = {k: WinButton(k) for k in ("min", "max", "close")}
        self.win_buttons["min"].clicked.connect(lambda: self.window().showMinimized())
        self.win_buttons["max"].clicked.connect(lambda: toggle_max(self.window()))
        self.win_buttons["close"].clicked.connect(lambda: self.window().close())
        for b in self.win_buttons.values():
            lay.addWidget(b)

    # The header is the title bar: drag to move (keeps Windows snapping), double-click to maximise.
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self.window().windowHandle():
            self.window().windowHandle().startSystemMove()
        super().mousePressEvent(e)

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton:
            toggle_max(self.window())

    def refresh(self) -> None:
        self.logo.refresh()
        self.switch.update()
        self.update()


class Footer(CarbonBar):
    """Connection, bus, sync and active-set status."""

    def __init__(self):
        super().__init__(FOOTER_BAND, "top")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(64, 0, 64, 0)
        lay.setSpacing(32)
        self.link = QLabel()
        self.bus = QLabel()
        self.sync = QLabel()
        self.target = QLabel()
        for w in (self.link, self.bus, self.sync):
            lay.addWidget(w)
        lay.addStretch()
        lay.addWidget(self.target)
        self.restyle()

    def restyle(self) -> None:
        for w in (self.link, self.bus, self.sync, self.target):
            w.setStyleSheet(f"color:{theme.P.muted}; font-size:9.5pt;")
        self.update()

    def set_link(self, name: str, detail: str, ok: bool | None = None) -> None:
        dot = {True: theme.GOOD, False: theme.BAD, None: theme.P.muted}[ok]
        self.link.setText(f"<span style='color:{dot}'>●</span>&nbsp; "
                          f"<b style='color:{theme.P.fg}'>{name}</b> {detail}")


class ResizeGrips:
    """Thin invisible edges and corners that resize a frameless window."""

    EDGE = 6

    def __init__(self, window: QWidget):
        self.window = window
        E = Qt.Edge
        spec = [(E.LeftEdge, Qt.SizeHorCursor), (E.RightEdge, Qt.SizeHorCursor),
                (E.TopEdge, Qt.SizeVerCursor), (E.BottomEdge, Qt.SizeVerCursor),
                (E.TopEdge | E.LeftEdge, Qt.SizeFDiagCursor), (E.BottomEdge | E.RightEdge, Qt.SizeFDiagCursor),
                (E.TopEdge | E.RightEdge, Qt.SizeBDiagCursor), (E.BottomEdge | E.LeftEdge, Qt.SizeBDiagCursor)]
        self.grips = []
        for edges, cursor in spec:
            g = QWidget(window)
            g.setCursor(cursor)
            g.setAttribute(Qt.WA_TranslucentBackground)
            g.mousePressEvent = lambda e, ed=edges: (
                window.windowHandle().startSystemResize(ed)
                if e.button() == Qt.LeftButton and window.windowHandle() else None)
            self.grips.append((edges, g))
        self.place()

    def place(self) -> None:
        w, h, d = self.window.width(), self.window.height(), self.EDGE
        E = Qt.Edge
        geo = {
            E.LeftEdge: (0, d, d, h - 2 * d), E.RightEdge: (w - d, d, d, h - 2 * d),
            E.TopEdge: (d, 0, w - 2 * d, d), E.BottomEdge: (d, h - d, w - 2 * d, d),
            E.TopEdge | E.LeftEdge: (0, 0, d, d), E.BottomEdge | E.RightEdge: (w - d, h - d, d, d),
            E.TopEdge | E.RightEdge: (w - d, 0, d, d), E.BottomEdge | E.LeftEdge: (0, h - d, d, d),
        }
        hide = self.window.isMaximized() or self.window.isFullScreen()
        for edges, g in self.grips:
            g.setGeometry(*geo[edges])
            g.setVisible(not hide)
            g.raise_()
