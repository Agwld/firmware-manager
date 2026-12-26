"""Window chrome: background, carbon top and bottom bars, light/dark switch."""

from __future__ import annotations

import sys

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient, QRegion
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


RADIUS = 8   # window and dialog corners when not maximised


def native_round(w: QWidget, edge: str) -> bool:
    """Ask Windows 11 to round `w`'s corners and draw its thin edge in `edge` colour. This is the
    system's own anti-aliased rounding, so it costs nothing when drawing or resizing; Windows also
    squares the corners off by itself when the window is maximised. False where it isn't available
    (Windows 10, other systems): then `MaskedCorners` rounds the window instead."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes
        hwnd = wintypes.HWND(int(w.winId()))
        dwm = ctypes.windll.dwmapi
        pref = ctypes.c_int(2)                      # DWMWA_WINDOW_CORNER_PREFERENCE = DWMWCP_ROUND
        if dwm.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), 4) != 0:
            return False
        c = QColor(edge)
        colour = ctypes.c_uint(c.red() | (c.green() << 8) | (c.blue() << 16))
        dwm.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(colour), 4)   # DWMWA_BORDER_COLOR
        return True
    except Exception:  # noqa: BLE001 - old Windows: fall back to the mask
        return False


def rounded_region(w: QWidget) -> QRegion:
    path = QPainterPath()
    path.addRoundedRect(QRectF(w.rect()), RADIUS, RADIUS)
    return QRegion(path.toFillPolygon().toPolygon())


class WindowEdge(QWidget):
    """Where Windows can't round the window itself: rounds it with a mask and draws a thin edge
    round it when it isn't maximised, on top of everything (the carbon bars included) so it's
    clear where the window ends. Clicks go through it. Does nothing where Windows draws the edge."""

    def __init__(self, parent: QWidget, edge_attr: str = "window_edge"):
        super().__init__(parent)
        self.edge_attr = edge_attr
        self.native = False
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        parent.installEventFilter(self)
        self.setGeometry(parent.rect())
        self.raise_()

    def colour(self) -> str:
        return getattr(theme.P, self.edge_attr)

    def setup(self) -> None:
        """Call once the window exists, and again after the theme changes."""
        self.native = native_round(self.window(), self.colour())
        self.setVisible(not self.native)
        self.reshape()

    def _plain(self) -> bool:
        win = self.window()
        return win.isMaximized() or win.isFullScreen()

    def reshape(self) -> None:
        win = self.window()
        if self.native or not win.isWindow():
            return
        if self._plain():
            win.clearMask()
        else:
            win.setMask(rounded_region(win))
        self.update()

    def eventFilter(self, obj, e):
        if e.type() in (e.Type.Resize, e.Type.ChildAdded):
            self.setGeometry(obj.rect())
            self.raise_()
            if e.type() == e.Type.Resize:
                self.reshape()
        return False

    def paintEvent(self, _e):
        if self.native or self._plain():
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(theme.qcolor(self.colour()), 1))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), RADIUS, RADIUS)
        p.end()


class ThemeFade(QWidget):
    """Cross-fade between light and dark: a picture of the window as it was is laid over the
    window, the new theme is applied underneath, and the picture fades out. Only a picture is
    being drawn while it fades, so it stays smooth."""

    def __init__(self, window: QWidget, duration: int = 260, area: QWidget | None = None):
        # `area`: fade only that part (e.g. the pages, not the header and footer), background included
        host = window.centralWidget() if hasattr(window, "centralWidget") else window
        super().__init__(host)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        rect = area.geometry() if area is not None else host.rect()
        self._pm = host.grab(rect)
        self._a = 1.0
        self.setGeometry(rect)
        self.raise_()
        self.show()
        self.anim = QVariantAnimation(self)
        self.anim.setDuration(duration)
        self.anim.setStartValue(1.0)
        self.anim.setEndValue(0.0)
        self.anim.setEasingCurve(QEasingCurve.InOutQuad)
        self.anim.valueChanged.connect(self._step)
        self.anim.finished.connect(self.deleteLater)

    def start(self) -> None:
        self.anim.start()

    def _step(self, v) -> None:
        self._a = float(v)
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setOpacity(self._a)
        p.drawPixmap(0, 0, self._pm)
        p.end()


class Toast(QWidget):
    """A short message in a small card just above the footer, e.g. "packages.json was changed by
    someone else". Fades in, stays a few seconds (longer for longer text), fades out; a click
    dismisses it. Painted with an alpha, no graphics effects."""

    PAD, GAP = 16, 14

    def __init__(self, host: QWidget, above: QWidget):
        super().__init__(host)
        self.host, self.above = host, above
        self.text = ""
        self._a = 0.0
        self.setCursor(Qt.PointingHandCursor)
        self.anim = QVariantAnimation(self)
        self.anim.setDuration(180)
        self.anim.valueChanged.connect(self._step)
        self.anim.finished.connect(lambda: self._a == 0.0 and self.hide())
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.dismiss)
        self.hide()

    def show_text(self, text: str) -> None:
        self.text = text
        f = self.font()
        f.setPointSizeF(theme.BODY)
        self.setFont(f)
        fm = self.fontMetrics()
        width = min(fm.horizontalAdvance(text) + 2 * self.PAD + 6, int(self.host.width() * 0.7))
        lines = max(1, fm.boundingRect(0, 0, width - 2 * self.PAD, 1000, Qt.TextWordWrap, text).height()
                    // fm.lineSpacing())
        self.resize(width, lines * fm.lineSpacing() + 22)
        self.place()
        self.show()
        self.raise_()
        self._fade(1.0)
        self.timer.start(4000 + 40 * len(text))

    def place(self) -> None:
        top = self.above.geometry().top() if self.above.isVisible() else self.host.height()
        self.move((self.host.width() - self.width()) // 2, top - self.height() - self.GAP)

    def dismiss(self) -> None:
        self.timer.stop()
        self._fade(0.0)

    def _fade(self, to: float) -> None:
        self.anim.stop()
        self.anim.setStartValue(self._a)
        self.anim.setEndValue(to)
        self.anim.start()

    def _step(self, v) -> None:
        self._a = float(v)
        self.update()

    def mousePressEvent(self, _e):
        self.dismiss()

    def paintEvent(self, _e):
        P = theme.P
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setOpacity(self._a)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(P.button if P.dark else P.fg))
        p.drawRoundedRect(QRectF(self.rect()), 6, 6)
        p.setPen(QColor(P.fg if P.dark else "#ffffff"))
        p.drawText(self.rect().adjusted(self.PAD, 0, -self.PAD, 0), Qt.AlignCenter | Qt.TextWordWrap, self.text)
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
    """Light or dark mode: one icon, a moon in dark mode and a sun in light; click to switch."""

    changed = Signal(str)

    def __init__(self, mode: str):
        super().__init__()
        self.mode = mode
        self.setFixedSize(30, 30)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Light or dark mode")

    def set_mode(self, mode: str) -> None:
        self.mode = mode
        self.update()

    def mousePressEvent(self, e):
        self.mode = "light" if self.mode == "dark" else "dark"
        self.changed.emit(self.mode)
        self.update()

    def paintEvent(self, _e):
        P = theme.P
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        # one small icon: a moon in dark mode, a sun in light
        from PySide6.QtGui import QPainterPath
        c = r.center()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(P.muted))
        if self.mode == "dark":
            moon = QPainterPath()
            moon.addEllipse(c, 7.5, 7.5)
            cut = QPainterPath()
            cut.addEllipse(c + QPointF(4.5, -3.5), 6.5, 6.5)
            p.drawPath(moon.subtracted(cut))
        else:
            p.drawEllipse(c, 4.2, 4.2)
            import math
            pen = QPen(QColor(P.muted), 1.6)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            for i in range(8):
                a = i * math.pi / 4
                p.drawLine(c + QPointF(math.cos(a) * 7, math.sin(a) * 7), c + QPointF(math.cos(a) * 9.5, math.sin(a) * 9.5))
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
        brand.setStyleSheet(f"font-size:{theme.SUB}pt; font-weight:700; letter-spacing:0.5px;")
        lay.addWidget(brand)
        lay.addSpacing(10)
        sub = QLabel("Firmware")
        sub.setObjectName("muted")
        sub.setStyleSheet(f"font-size:{theme.SUB}pt; font-weight:500;")
        lay.addWidget(sub)
        lay.addStretch()
        self.buttons: dict[str, QPushButton] = {}
        self._gaps: dict = {}
        for key, text in links:
            b = QPushButton(text)
            b.setObjectName("nav")
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _c=False, k=key: self.nav.emit(k))
            lay.addWidget(b)
            lay.addSpacing(22)
            self.buttons[key] = b
            self._gaps[key] = lay.itemAt(lay.count() - 1)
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


    def set_active(self, key: str | None) -> None:
        """Underline the page that's open (None on home and board pages)."""
        for k, b in self.buttons.items():
            b.setObjectName("navOn" if k == key else "nav")
            b.style().unpolish(b)
            b.style().polish(b)

    def show_link(self, key: str, on: bool) -> None:
        """Show or hide a nav link, with its gap, so the others close up."""
        self.buttons[key].setVisible(on)
        self._gaps[key].changeSize(22 if on else 0, 0)
        self.layout().invalidate()


class Footer(CarbonBar):
    """Connection, bus, sync and active-set status. Each part opens what it's about: the
    connection opens Settings, sync syncs now, the car state opens the packages."""

    clicked = Signal(str)   # "link", "sync" or "target"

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
        for name, w in (("link", self.link), ("bus", self.bus), ("sync", self.sync), ("target", self.target)):
            w.setCursor(Qt.PointingHandCursor)
            w.mousePressEvent = lambda e, n=name: self.clicked.emit("link" if n == "bus" else n) \
                if e.button() == Qt.LeftButton else None
        self.restyle()

    def restyle(self) -> None:
        for w in (self.link, self.bus, self.sync, self.target):
            w.setStyleSheet(f"color:{theme.P.muted}; font-size:{theme.SMALL}pt;")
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
