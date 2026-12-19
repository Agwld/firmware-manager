"""Opening animation: two carbon doors meet across the page like a vault door. They
unlock with a small jolt, the seam lights up, then they drive apart at a constant
speed and slide in behind the header and footer."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QWidget

from . import theme

HOLD = 300        # closed
KICK = 70         # bolts release: doors jump apart a few px
PAUSE = 260       # sit unlocked while the seam lights up
TRAVEL = 560      # constant speed, no easing
TOTAL = HOLD + KICK + PAUSE + TRAVEL
KICK_PX = 7


class VaultIntro(QWidget):
    """Covers the page area between the bars and plays once. Clicks go straight through."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.t = 0.0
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

    def _phase(self) -> tuple[float, float]:
        """(gap opened by the kick in px, travel 0..1). Linear, so it moves like a machine."""
        t = self.t
        kick = KICK_PX * min(1.0, max(0.0, (t - HOLD) / KICK))
        travel = min(1.0, max(0.0, (t - HOLD - KICK - PAUSE) / TRAVEL))
        return kick, travel

    def paintEvent(self, _e):
        P = theme.P
        kick, travel = self._phase()
        w, h = self.width(), self.height()
        half = h / 2
        shift = kick + (half - kick) * travel           # how far each door has moved off the seam
        top = QRectF(0, -shift, w, half)
        bottom = QRectF(0, half + shift, w, half)

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        self._door(p, top, up=True)
        self._door(p, bottom, up=False)

        # light spills through the crack once the bolts let go, and is gone as the doors start to move
        glow = (kick / KICK_PX) * max(0.0, 1.0 - travel * 6)
        if glow > 0:
            c = QColor(theme.ACCENT_LIGHT if P.dark else theme.ACCENT)
            gap = QRectF(0, top.bottom(), w, bottom.top() - top.bottom())
            c.setAlphaF(0.9 * glow)
            p.fillRect(gap, c)
            for spread, a in ((14, 0.08), (5, 0.16)):   # bloom onto the door lips
                c.setAlphaF(a * glow)
                p.fillRect(QRectF(0, top.bottom() - spread, w, spread), c)
                p.fillRect(QRectF(0, bottom.top(), w, spread), c)
        p.end()

    def _door(self, p: QPainter, r: QRectF, up: bool) -> None:
        if r.bottom() <= 0 or r.top() >= self.height():
            return
        P = theme.P
        p.fillRect(r, QColor(P.bar))
        brush = QBrush(theme.carbon_tile())
        brush.setTransform(brush.transform().translate(0, r.top()))   # the weave travels with the door
        p.save()
        p.setOpacity(P.carbon_alpha)
        p.fillRect(r, brush)
        p.restore()
        edge = r.bottom() if up else r.top()
        # darker towards the leading edge, like a thick steel lip
        g = QLinearGradient(QPointF(0, edge), QPointF(0, edge + (-70 if up else 70)))
        g.setColorAt(0, QColor(0, 0, 0, 80 if P.dark else 28))
        g.setColorAt(1, QColor(0, 0, 0, 0))
        p.fillRect(r, g)
        p.setPen(QPen(QColor(P.line), 1))
        y = edge - 0.5 if up else edge + 0.5
        p.drawLine(QPointF(0, y), QPointF(r.right(), y))
