"""Opening animation: the carbon top and bottom bars start closed over the window like a
vault door, the seam lights up, then they slide apart into the header and footer."""

from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QWidget

from . import theme
from .chrome import BAR_H

HOLD, GLOW, OPEN, FADE = 280, 220, 820, 220   # ms for each phase
TOTAL = HOLD + GLOW + OPEN + FADE
LOGO_H = 96


class VaultIntro(QWidget):
    """Covers its parent and plays once. Clicks go straight through to the app."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.t = 0.0
        self._ease = QEasingCurve(QEasingCurve.InOutCubic)
        self.anim = QVariantAnimation(self, startValue=0.0, endValue=float(TOTAL), duration=TOTAL)
        self.anim.valueChanged.connect(self.set_time)
        self.anim.finished.connect(self.deleteLater)
        parent.installEventFilter(self)
        self.setGeometry(parent.rect())
        self.raise_()

    def play(self) -> None:
        self.show()
        self.anim.start()

    def set_time(self, ms: float) -> None:
        self.t = float(ms)
        self.update()

    def eventFilter(self, obj, e):
        if e.type() == e.Type.Resize:
            self.setGeometry(obj.rect())
        return False

    # ------------------------------------------------------------ painting
    def _phase(self) -> tuple[float, float, float]:
        """(seam glow 0..1, opening 0..1 eased, overlay opacity 0..1)."""
        t = self.t
        glow = min(1.0, max(0.0, (t - HOLD) / GLOW))
        opening = self._ease.valueForProgress(min(1.0, max(0.0, (t - HOLD - GLOW) / OPEN)))
        fade = 1.0 - min(1.0, max(0.0, (t - HOLD - GLOW - OPEN) / FADE))
        return glow, opening, fade

    def paintEvent(self, _e):
        P = theme.P
        glow, opening, fade = self._phase()
        w, h = self.width(), self.height()
        mid = h / 2
        top_edge = mid - (mid - BAR_H) * opening        # bottom edge of the top door
        bot_edge = mid + (h - BAR_H - mid) * opening    # top edge of the bottom door

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.setOpacity(fade)
        self._door(p, QRectF(0, 0, w, top_edge), top_edge, up=True)
        self._door(p, QRectF(0, bot_edge, w, h - bot_edge), bot_edge, up=False)

        # the stag sits across the seam and splits as the doors part
        logo = theme.logo_pixmap(LOGO_H, max(2.0, self.devicePixelRatioF()))
        lw = logo.width() / logo.devicePixelRatio()
        for edge, clip in ((top_edge, QRectF(0, 0, w, top_edge)), (bot_edge, QRectF(0, bot_edge, w, h - bot_edge))):
            p.save()
            p.setOpacity(fade * max(0.0, 1.0 - opening * 1.6))   # gone before the doors reach the bars
            p.setClipRect(clip)
            p.drawPixmap(QPointF(w / 2 - lw / 2, edge - LOGO_H / 2), logo)
            p.restore()

        # the seam lights up blue just before the doors open, then fades as they part
        seam = glow * (1.0 - opening)
        if seam > 0:
            c = QColor(theme.ACCENT_LIGHT if P.name == "dark" else theme.ACCENT)
            for edge in (top_edge, bot_edge):
                for spread, a in ((10, 0.10), (4, 0.25), (1, 0.9)):
                    c.setAlphaF(a * seam)
                    p.setPen(QPen(c, spread))
                    p.drawLine(QPointF(0, edge), QPointF(w, edge))
        p.end()

    def _door(self, p: QPainter, r: QRectF, edge: float, up: bool) -> None:
        if r.height() <= 0:
            return
        P = theme.P
        p.fillRect(r, QColor(P.bar))
        brush = QBrush(theme.carbon_tile())
        brush.setTransform(brush.transform().translate(0, edge))   # the weave travels with the door
        p.save()
        p.setOpacity(p.opacity() * P.carbon_alpha)
        p.fillRect(r, brush)
        p.restore()
        # a little depth: darker towards the seam, like the door's edge
        g = QLinearGradient(QPointF(0, edge), QPointF(0, edge + (-60 if up else 60)))
        g.setColorAt(0, QColor(0, 0, 0, 70 if P.name == "dark" else 25))
        g.setColorAt(1, QColor(0, 0, 0, 0))
        p.fillRect(r, g)
        p.setPen(QPen(QColor(P.line), 1))
        y = edge - 0.5 if up else edge + 0.5
        p.drawLine(QPointF(0, y), QPointF(r.right(), y))
