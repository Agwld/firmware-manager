"""Home page: a centred row of board cards (a carousel when they don't fit), then the
latest flashes and the active baseline underneath."""

from __future__ import annotations

import zlib
from datetime import datetime, timezone

from PySide6.QtCore import QPointF, QByteArray, QEasingCurve, QPropertyAnimation, QRectF, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QImage, QLinearGradient, QRadialGradient, QColor, QFont, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QMenu, QPushButton,
    QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from ..config import LINK_NAMES, Board
from . import terms, theme
from .state import AppState

CARD_W, CARD_H, GAP = 211, 262, 24
COLUMN = 1152          # content width at the design size
MIN_SIDE = 64          # left/right margin
DESIGN = (1280, 800)   # window size the card sizes above are drawn for


def ui_scale(w: int, h: int) -> float:
    """How much to grow cards when the window is bigger than the design size."""
    return max(1.0, min(1.8, w / DESIGN[0], h / DESIGN[1]))


def ago(dt: datetime) -> str:
    secs = (datetime.now(timezone.utc) - dt).total_seconds()
    for unit, n in (("d", 86400), ("h", 3600), ("m", 60)):
        if secs >= n:
            return f"{int(secs // n)}{unit} ago"
    return "just now"


def day(dt: datetime) -> str:
    """'Today', 'Yesterday', '16 Dec', or '16 Dec 2025' for another year, local time. The one
    date style used everywhere in the app."""
    local = dt.astimezone()
    today = datetime.now().astimezone().date()
    days = (today - local.date()).days
    if days == 0:
        return "Today"
    if days == 1:
        return "Yesterday"
    text = f"{local.day} {local:%b}"
    return text if local.year == today.year else f"{text} {local.year}"


def when(dt: datetime) -> str:
    """'Today 14:52', 'Yesterday 18:40', '16 Dec 09:15' or '16 Dec 2025 09:15', local time."""
    return f"{day(dt)} {dt.astimezone():%H:%M}"


def board_chip(state, board_id: str) -> tuple[str, str]:
    """(text, chip colour key) saying what's on a board: the same on its tile and its page."""
    from ..status import State

    if board_id in state.loading and board_id not in state.releases:
        return "Checking…", "na"
    if state.off_tool(board_id):
        return "Unrecorded version", "failed"
    st = state.status(board_id)
    if st.state is State.UP_TO_DATE:   # just what's on it; newer builds are a hint, not a verdict
        n = state.newer_builds(board_id)
        return (f"{n} newer build{'s' if n != 1 else ''}", "na") if n else ("Latest", "ok")
    if st.state is State.LAST_FLASH_FAILED:
        return "Last programming failed", "failed"
    kind, _bl = state.bootloader_state(board_id)
    if kind == "none":
        return "No bootloader", "local"
    if kind == "outdated":
        return "Bootloader out of date", "local"
    if st.state is State.LOCAL_BUILD:
        from ..localbuild import LABELS
        return LABELS.get(state.local_state(board_id), "Local build"), "local"
    if st.state is State.NEVER_FLASHED:
        return "No record", "na"
    return "Offline", "na"


# ------------------------------------------------------------------ board art
def placeholder_svg(variant: int) -> str:
    """Stand-in for a board render: an isometric PCB on a transparent background."""
    mask, edge, trace = "#1d2a3d", "#0d1520", "#4f9cff"
    comps = (
        '<polygon points="120,62 150,77 120,92 90,77" fill="#111"/><polygon points="90,77 120,92 120,97 90,82" '
        'fill="#000"/><polygon points="120,92 150,77 150,82 120,97" fill="#222"/><polygon points="60,70 75,77 '
        '60,84 45,77" fill="#c9cdd3"/><polygon points="170,92 190,102 178,108 158,98" fill="#e8e8e8"/>',
        '<polygon points="80,55 150,90 128,101 58,66" fill="#0a0f18"/><polygon points="84,58 146,89 128,98 '
        '66,67" fill="#1d3b66"/><polygon points="160,105 172,111 162,116 150,110" fill="#111"/>',
        '<polygon points="110,66 132,77 110,88 88,77" fill="#111"/><polygon points="88,77 110,88 110,92 88,81" '
        'fill="#000"/><polygon points="150,86 175,98 160,106 135,94" fill="#d9d9d9"/><polygon points="60,74 '
        '70,79 60,84 50,79" fill="#b38b2d"/>',
        '<polygon points="70,64 100,79 80,89 50,74" fill="#2b2b2b"/><polygon points="120,80 160,100 140,110 '
        '100,90" fill="#2b2b2b"/><polygon points="150,70 162,76 152,81 140,75" fill="#111"/>',
    )[variant % 4]
    traces = "".join(
        f'<line x1="{60 + k * 14}" y1="{95 + k * 7}" x2="{100 + k * 14}" y2="{75 + k * 7}" stroke="{trace}" '
        'stroke-opacity=".35" stroke-width="1"/>' for k in range(5))
    pads = "".join(f'<circle cx="{x}" cy="{y}" r="3" fill="#c9a227"/>'
                   for x, y in ((62, 75), (178, 75), (120, 45), (120, 105)))
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 160"><defs>'
        '<radialGradient id="sh" cx=".5" cy=".5" r=".5"><stop offset="0" stop-color="#000" stop-opacity=".5"/>'
        '<stop offset="1" stop-color="#000" stop-opacity="0"/></radialGradient>'
        f'<linearGradient id="top" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{mask}"/>'
        f'<stop offset="1" stop-color="{edge}"/></linearGradient></defs>'
        '<ellipse cx="120" cy="118" rx="100" ry="26" fill="url(#sh)"/>'
        '<polygon points="120,30 210,75 120,120 30,75" fill="url(#top)"/>'
        f'<polygon points="30,75 120,120 120,126 30,81" fill="{edge}"/>'
        '<polygon points="120,120 210,75 210,81 120,126" fill="#05070a"/>'
        f'{traces}{comps}{pads}</svg>')


_svg_cache: dict[int, QSvgRenderer] = {}


SHADOW_PAD = 26
_shadow_cache: dict[tuple, QPixmap] = {}


def _mix(a: str, b: str, t: float) -> QColor:
    ca, cb = theme.qcolor(a), theme.qcolor(b)
    return QColor.fromRgbF(*(x + (y - x) * t for x, y in zip(ca.getRgbF(), cb.getRgbF())))


def card_shadow(w: int, h: int, alpha: int, dpr: float) -> QPixmap:
    """A soft drop shadow for a w x h card, drawn once and kept."""
    key = (w, h, alpha, round(dpr, 2))
    pm = _shadow_cache.get(key)
    if pm is None:
        if len(_shadow_cache) > 32:
            _shadow_cache.clear()
        W, H = w + 2 * SHADOW_PAD, h + 2 * SHADOW_PAD
        pm = QPixmap(round(W * dpr), round(H * dpr))
        pm.fill(Qt.transparent)
        q = QPainter(pm)
        q.setRenderHint(QPainter.Antialiasing)
        q.scale(dpr, dpr)
        q.setPen(Qt.NoPen)
        steps = 14
        for i in range(steps):   # stacked rounded rects, faint at the edge, denser inside
            inset = SHADOW_PAD * i / steps
            q.setBrush(QColor(0, 0, 0, max(1, round(alpha * 2.2 / steps * (i + 1) / steps))))
            q.drawRoundedRect(QRectF(inset, inset, W - 2 * inset, H - 2 * inset), 6 + SHADOW_PAD - inset,
                              6 + SHADOW_PAD - inset)
        q.end()
        pm.setDevicePixelRatio(dpr)
        _shadow_cache[key] = pm
    return pm


class RailHost(QWidget):
    """Holds the cards and paints their shadows underneath them."""

    def __init__(self, rail):
        super().__init__()
        self.rail = rail

    def paintEvent(self, e):
        p = QPainter(self)
        dpr = self.devicePixelRatioF()
        for c in self.rail.cards:
            if not c.has_shadow:
                continue
            g = c.geometry()
            alpha = theme.P.shadow + round(25 * c.hv)
            p.drawPixmap(g.x() - SHADOW_PAD, g.y() - SHADOW_PAD + 8, card_shadow(g.width(), g.height(), alpha, dpr))
        p.end()


_art_cache: dict[tuple, QPixmap] = {}


def paint_glow(p: QPainter, rect: QRectF) -> None:
    """A soft pool of light behind a board, so the PCB stands out from the card. The gradient
    fades to nothing before the edge of what's painted, so there is no visible rim."""
    c = rect.center()
    radius = min(rect.width(), rect.height() * 1.6) * 0.55
    g = QRadialGradient(c, radius)
    if theme.P.dark:
        stops = ((0.0, 52), (0.35, 30), (0.7, 9), (1.0, 0))
        base = (225, 232, 245)
    else:
        stops = ((0.0, 210), (0.35, 120), (0.7, 35), (1.0, 0))
        base = (255, 255, 255)
    for at, alpha in stops:
        g.setColorAt(at, QColor(*base, alpha))
    p.save()
    p.setPen(Qt.NoPen)
    p.setBrush(g)
    p.drawRect(QRectF(c.x() - radius, c.y() - radius, radius * 2, radius * 2))
    p.restore()


def paint_board_art(p: QPainter, rect: QRectF, board: Board | None) -> None:
    """The board's picture, rendered once per size and kept (painting it fresh was slow)."""
    dpr = (p.device().devicePixelRatioF() if p.device() else 1.0) * p.transform().m11()
    path = board.image_path() if board else None
    mtime = path.stat().st_mtime if path and path.exists() else 0
    key = (board.id if board else "", str(path), mtime, round(rect.width()), round(rect.height()), round(dpr, 2))
    pm = _art_cache.get(key)
    if pm is None:
        if len(_art_cache) > 64:
            _art_cache.clear()
        pm = QPixmap(max(1, round(rect.width() * dpr)), max(1, round(rect.height() * dpr)))
        pm.fill(Qt.transparent)
        q = QPainter(pm)
        q.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        q.scale(dpr, dpr)
        _paint_board_art(q, QRectF(0, 0, rect.width(), rect.height()), board, dpr)
        q.end()
        pm.setDevicePixelRatio(dpr)
        _art_cache[key] = pm
    p.drawPixmap(rect.topLeft(), pm)


_trim_cache: dict = {}


def _trimmed(pix: QPixmap) -> QPixmap:
    """The picture without its transparent margins, so every render fills its space the same
    way however much empty border it was exported with."""
    if pix.isNull() or not pix.hasAlphaChannel():
        return pix
    img = pix.toImage().convertToFormat(QImage.Format_ARGB32)
    w, h = img.width(), img.height()
    step = max(1, max(w, h) // 600)   # a coarse scan is plenty for finding the edges
    xs, ys = [], []
    for y in range(0, h, step):
        for x in range(0, w, step):
            if img.pixelColor(x, y).alpha() > 16:
                xs.append(x)
                ys.append(y)
    if not xs:
        return pix
    x0, x1 = max(0, min(xs) - step), min(w - 1, max(xs) + step)
    y0, y1 = max(0, min(ys) - step), min(h - 1, max(ys) + step)
    return pix.copy(x0, y0, x1 - x0 + 1, y1 - y0 + 1)


def _paint_board_art(p: QPainter, rect: QRectF, board: Board | None, dpr: float) -> None:
    """The board's own picture (ideally a transparent 3D render), else a stand-in."""
    pix = None
    if board and board.image_path():
        path = board.image_path()
        key = (str(path), path.stat().st_mtime if path.exists() else 0)
        pix = _trim_cache.get(key)
        if pix is None:
            pix = _trim_cache[key] = _trimmed(QPixmap(str(path)))
    if pix and not pix.isNull():
        rect = rect.adjusted(rect.width() * 0.04, rect.height() * 0.04, -rect.width() * 0.04, -rect.height() * 0.04)
        target = rect.size() * dpr
        scaled = pix.scaled(int(target.width()), int(target.height()), Qt.KeepAspectRatio,
                            Qt.SmoothTransformation)
        scaled.setDevicePixelRatio(dpr)
        w, h = scaled.width() / dpr, scaled.height() / dpr
        p.drawPixmap(QRectF(rect.x() + (rect.width() - w) / 2, rect.y() + (rect.height() - h) / 2, w, h),
                     scaled, QRectF(scaled.rect()))
        return
    variant = zlib.crc32((board.id if board else "").encode()) % 4
    if variant not in _svg_cache:
        _svg_cache[variant] = QSvgRenderer(QByteArray(placeholder_svg(variant).encode()))
    ar = 240 / 160
    w = min(rect.width(), rect.height() * ar)
    h = w / ar
    _svg_cache[variant].render(p, QRectF(rect.x() + (rect.width() - w) / 2,
                                         rect.y() + (rect.height() - h) / 2, w, h))


# ------------------------------------------------------------------ cards
class Card(QWidget):
    """Base for the board and add cards: rounded, soft shadow, hover lift."""

    clicked = Signal(str)

    def __init__(self):
        super().__init__()
        self.k = 1.0
        self.setFixedSize(CARD_W, CARD_H)
        self.setCursor(Qt.PointingHandCursor)
        self.hover = False
        self.hv = 0.0   # hover amount 0..1, animated so the highlight fades in and out
        self.anim = QVariantAnimation(self, duration=140, startValue=0.0, endValue=1.0)
        self.anim.setEasingCurve(QEasingCurve.OutCubic)
        self.anim.valueChanged.connect(self._hover_step)
        self.has_shadow = True   # painted by the rail underneath (a graphics effect was too slow)
        self.restyle()

    def _hover_step(self, v) -> None:
        self.hv = float(v)
        self.update()
        host = self.parentWidget()
        if host is not None and self.has_shadow:
            host.update(self.geometry().adjusted(-SHADOW_PAD, -SHADOW_PAD, SHADOW_PAD, SHADOW_PAD + 8))

    def _animate(self, to: float) -> None:
        self.anim.stop()
        self.anim.setStartValue(self.hv)
        self.anim.setEndValue(to)
        self.anim.start()

    def set_scale(self, k: float) -> None:
        self.k = k
        self.setFixedSize(round(CARD_W * k), round(CARD_H * k))
        self.update()

    def _painter(self) -> QPainter:
        """Painter in design units: everything is drawn for a 211 x 262 card, then scaled."""
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        p.scale(self.width() / CARD_W, self.height() / CARD_H)
        return p

    def restyle(self) -> None:
        self.update()

    def enterEvent(self, e):
        self.hover = True
        self._animate(1.0)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self.hover = False
        self._animate(0.0)
        super().leaveEvent(e)

    def _frame(self, p: QPainter) -> QRectF:
        P = theme.P
        r = QRectF(0, 0, CARD_W, CARD_H).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(r, 6, 6)
        p.fillPath(path, _mix(P.card, P.button if P.dark else "#ffffff", self.hv))   # lifts on hover, no outline
        return r


class BoardCard(Card):
    def __init__(self, board: Board, state: AppState):
        self.board, self.state = board, state
        super().__init__()
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.refresh()

    def refresh(self) -> None:
        b = self.board
        cur = self.state.history.current(b.id)
        presence = self.state.presence(b.id)
        rep = self.state.reported.get(b.id)
        lines = [f"{b.name}: {b.description}" if b.description else b.name,
                 {"online": f"On the bus, running {rep.version if rep else '?'}",
                  "offline": "Not answering on the bus", "unknown": ""}[presence],
                 f"Programmed {cur.tag} {ago(cur.finished_at)}" if cur else "Nothing programmed yet"]
        newer = self.state.newer_builds(b.id)
        if newer:
            lines.append(f"{newer} newer build{'s' if newer != 1 else ''} on GitHub")
        self.setToolTip("\n".join(x for x in lines if x))
        # worked out here, not in paintEvent: each needs database lookups, and hover repaints often
        self._version = self.state.version_on_car(b.id) or "—"
        self._chip = self.chip()
        self.update()

    def chip(self) -> tuple[str, str]:
        """(text, state key) for the status chip."""
        return board_chip(self.state, self.board.id)

    def paintEvent(self, _e):
        P = theme.P
        p = self._painter()
        r = self._frame(p)
        paint_glow(p, QRectF(r.x() + 8, r.y() + 14, r.width() - 16, 140))
        if P.dark:   # brighter top edge, as if lit from above
            lg = QLinearGradient(r.left(), 0, r.right(), 0)
            lg.setColorAt(0, QColor(255, 255, 255, 0))
            lg.setColorAt(0.5, QColor(255, 255, 255, 60))
            lg.setColorAt(1, QColor(255, 255, 255, 0))
            p.setPen(QPen(lg, 1))
            p.drawLine(QPointF(r.left() + 6, r.top() + 0.5), QPointF(r.right() - 6, r.top() + 0.5))
        paint_board_art(p, QRectF(r.x() + 8, r.y() + 14, r.width() - 16, 140), self.board)

        presence = self.state.presence(self.board.id)
        if presence != "unknown":  # live dot: answering on the bus, or silent
            dot = QRectF(r.x() + 16, r.y() + 16, 9, 9)
            if presence == "online":
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(theme.GOOD))
            else:
                p.setPen(QPen(QColor(P.muted), 1.4))
                p.setBrush(Qt.NoBrush)
            p.drawEllipse(dot)

        x, w = r.x() + 18, r.width() - 36
        f = QFont(p.font())
        f.setPointSizeF(theme.SUB)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        p.setPen(QColor(P.fg))
        p.drawText(QRectF(x, 168, w, 24), Qt.AlignLeft | Qt.AlignVCenter,
                   p.fontMetrics().elidedText(self.board.name, Qt.ElideRight, int(w)))
        f.setPointSizeF(theme.SMALL)
        f.setWeight(QFont.Normal)
        p.setFont(f)
        p.setPen(QColor(P.muted))
        p.drawText(QRectF(x, 192, w, 18), Qt.AlignLeft | Qt.AlignVCenter,
                   p.fontMetrics().elidedText(self.board.description, Qt.ElideRight, int(w)))

        f.setPointSizeF(theme.BODY)
        f.setWeight(QFont.Medium)
        p.setFont(f)
        p.setPen(QColor(P.fg))
        version = getattr(self, "_version", None) or "—"
        if version.startswith("local:"):   # the chip says what it is; show the base commit
            version = version[len("local:"):].replace("+modified", "").replace("unknown", "—")
        text, key = getattr(self, "_chip", None) or self.chip()
        # the version has its own line, so it's never cut short; colour is kept for problems
        if version == "—":   # nothing recorded and the board hasn't said: say so, quietly
            version = "No record"
            p.setPen(QColor(P.muted))
        p.drawText(QRectF(x, 212, w, 20), Qt.AlignLeft | Qt.AlignVCenter,
                   p.fontMetrics().elidedText(version, Qt.ElideRight, int(w)))
        cf = QFont(f)
        cf.setPointSizeF(theme.SMALL)
        if key in ("ok", "na", ""):
            p.setFont(cf)
            p.setPen(QColor(P.muted))
            p.drawText(QRectF(x, 234, w, 18), Qt.AlignLeft | Qt.AlignVCenter,
                       p.fontMetrics().elidedText(text, Qt.ElideRight, int(w)))
        else:
            cf.setWeight(QFont.DemiBold)
            p.setFont(cf)
            cw = min(p.fontMetrics().horizontalAdvance(text) + 18, w)
            chip = QRectF(x, 233, cw, 21)
            bg, fg = theme.chip_colors(key)
            p.setPen(Qt.NoPen)
            p.setBrush(theme.qcolor(bg))
            p.drawRoundedRect(chip, 3, 3)
            p.setPen(QColor(fg))
            p.drawText(chip, Qt.AlignCenter, text)
        p.end()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit(self.board.id)
        super().mouseReleaseEvent(e)


class AddCard(Card):
    def __init__(self):
        super().__init__()
        self.has_shadow = False
        self.setToolTip("Add a board")

    def restyle(self) -> None:
        self.update()

    def paintEvent(self, _e):
        P = theme.P
        p = self._painter()
        r = QRectF(0, 0, CARD_W, CARD_H).adjusted(1, 1, -1, -1)
        p.setPen(Qt.NoPen)   # no dashed outline: a faint fill that firms up on hover
        bg = _mix(P.card, P.button if P.dark else "#ffffff", self.hv)
        bg.setAlphaF(0.45 + 0.55 * self.hv)
        p.setBrush(bg)
        p.drawRoundedRect(r, 6, 6)
        c = r.center()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(P.toggle_on if P.dark else P.card))
        p.drawEllipse(QRectF(c.x() - 22, c.y() - 40, 44, 44))
        f = QFont(p.font())
        f.setPointSizeF(theme.PAGE)
        p.setFont(f)
        p.setPen(QColor(P.fg))
        p.drawText(QRectF(c.x() - 22, c.y() - 40, 44, 44), Qt.AlignCenter, "+")
        f.setPointSizeF(theme.BODY)
        p.setFont(f)
        p.setPen(_mix(P.muted, P.fg, self.hv))
        p.drawText(QRectF(r.x(), c.y() + 12, r.width(), 22), Qt.AlignCenter, "Add board")
        p.end()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit("")
        super().mouseReleaseEvent(e)


class Fade(QWidget):
    """Fades one edge of the carousel into the window background. It paints the window's own
    background (glow included) with a soft alpha ramp, so there's no flat band, and caches the
    result per size and theme."""

    def __init__(self, parent, side: str = "right"):
        super().__init__(parent)
        self.side = side
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._key, self._pm = None, None

    def _backdrop(self):
        w = self.parentWidget()
        while w is not None and not hasattr(w, "_paint_bg"):
            w = w.parentWidget()
        return w

    def paintEvent(self, _e):
        from PySide6.QtGui import QLinearGradient, QPixmap

        bg = self._backdrop()
        dpr = self.devicePixelRatioF()
        origin = self.mapTo(bg, self.rect().topLeft()) if bg else None
        key = (theme.P.name, self.size().toTuple(), dpr, origin.toTuple() if origin else None,
               bg.size().toTuple() if bg else None)
        if key != self._key:
            self._key = key
            pm = QPixmap(max(1, round(self.width() * dpr)), max(1, round(self.height() * dpr)))
            pm.setDevicePixelRatio(dpr)
            pm.fill(Qt.transparent)
            q = QPainter(pm)
            if bg is not None and getattr(bg, "_pm", None) is not None:
                src = bg._pm
                k = src.devicePixelRatio()
                q.drawPixmap(QRectF(0, 0, self.width(), self.height()), src,
                             QRectF(origin.x() * k, origin.y() * k, self.width() * k, self.height() * k))
            else:
                q.fillRect(self.rect(), QColor(theme.P.bg))
            r = QRectF(self.rect())
            g = QLinearGradient(r.topLeft(), r.topRight())
            solid, clear = QColor(0, 0, 0, 255), QColor(0, 0, 0, 0)
            if self.side == "right":
                g.setColorAt(0, clear)
                g.setColorAt(0.8, solid)
                g.setColorAt(1, solid)
            else:
                g.setColorAt(0, solid)
                g.setColorAt(0.2, solid)
                g.setColorAt(1, clear)
            q.setCompositionMode(QPainter.CompositionMode_DestinationIn)
            q.fillRect(r, g)
            q.end()
            self._pm = pm
        p = QPainter(self)
        p.drawPixmap(0, 0, self._pm)
        p.end()


class Rail(QScrollArea):
    """One row of cards. Centred when they fit; otherwise it runs off the right edge."""

    moved = Signal()

    def __init__(self):
        super().__init__()
        self.setWidgetResizable(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFrameShape(QFrame.NoFrame)
        self.setFixedHeight(CARD_H + 40)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.cards: list[Card] = []
        self.host = RailHost(self)
        self.host.setAttribute(Qt.WA_TranslucentBackground)
        self.setWidget(self.host)
        self.viewport().setAutoFillBackground(False)
        self.fade = Fade(self.viewport(), "right")
        self.fade_l = Fade(self.viewport(), "left")
        self.anim = QPropertyAnimation(self.horizontalScrollBar(), b"value", self)
        self.anim.setDuration(320)
        self.anim.setEasingCurve(QEasingCurve.OutCubic)
        self.horizontalScrollBar().valueChanged.connect(lambda _v: (self._place_fades(), self.moved.emit()))
        self.side = MIN_SIDE
        self.k = 1.0

    def set_scale(self, k: float) -> None:
        if abs(k - self.k) < 0.01:
            return
        self.k = k
        self.side = round(MIN_SIDE * k)
        self.setFixedHeight(round(CARD_H * k) + 40)
        for c in self.cards:
            c.set_scale(k)
        self.relayout()

    @property
    def cw(self) -> int:
        return round(CARD_W * self.k)

    @property
    def gap(self) -> int:
        return round(GAP * self.k)

    def set_cards(self, cards: list[Card]) -> None:
        for c in self.cards:
            c.setParent(None)
            c.deleteLater()
        self.cards = cards
        for c in cards:
            c.setParent(self.host)
            c.set_scale(self.k)
            c.show()
        self.relayout()

    @property
    def overflowing(self) -> bool:
        n = len(self.cards)
        return n * self.cw + (n - 1) * self.gap > self.viewport().width() - 2 * self.side

    def relayout(self) -> None:
        n = len(self.cards)
        vw = self.viewport().width()
        row = n * self.cw + max(0, n - 1) * self.gap
        over = self.overflowing
        left = self.side if over else max(self.side, (vw - row) // 2)
        width = left + row + (self.side if over else 0)
        self.host.resize(max(vw, width), self.height())
        for i, c in enumerate(self.cards):
            c.move(left + i * (self.cw + self.gap), 12)
        self._place_fades()
        self.moved.emit()

    def _place_fades(self) -> None:
        sb = self.horizontalScrollBar()
        over = self.overflowing
        vw, vh = self.viewport().width(), self.viewport().height()
        fw = max(40, self.side)   # just the margin: whole cards are never faded, only the one peeking in
        self.fade.setGeometry(vw - fw, 0, fw, vh)
        self.fade_l.setGeometry(0, 0, fw, vh)
        self.fade.setVisible(over and sb.value() < sb.maximum())
        self.fade_l.setVisible(over and sb.value() > 0)
        self.fade.raise_()
        self.fade_l.raise_()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.relayout()

    def page(self, direction: int) -> None:
        sb = self.horizontalScrollBar()
        per = max(1, (self.viewport().width() - 2 * self.side + self.gap) // (self.cw + self.gap))
        step = per * (self.cw + self.gap)
        target = max(0, min(sb.maximum(), sb.value() + direction * step))
        self.anim.stop()
        self.anim.setStartValue(sb.value())
        self.anim.setEndValue(target)
        self.anim.start()

    def wheelEvent(self, e):
        if not self.overflowing:
            e.ignore()
            return
        d = e.angleDelta()
        delta = d.x() if abs(d.x()) > abs(d.y()) else d.y()
        sb = self.horizontalScrollBar()
        sb.setValue(sb.value() - delta)
        e.accept()

    def visible_range(self) -> tuple[int, int]:
        """1-based first and last card index fully in view."""
        x0 = self.horizontalScrollBar().value()
        vw = self.viewport().width()
        shown = [i + 1 for i, c in enumerate(self.cards) if c.x() >= x0 and c.x() + self.cw <= x0 + vw]
        return (shown[0], shown[-1]) if shown else (0, 0)

    def paintEvent(self, e):
        pass  # transparent: the window background shows through


# ------------------------------------------------------------------ panels
def panel() -> tuple[QFrame, QVBoxLayout]:
    f = QFrame()
    f.setObjectName("panel")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(22, 16, 22, 16)
    lay.setSpacing(0)
    return f, lay


def panel_head(title: str, link: str, on_link) -> tuple[QHBoxLayout, QPushButton]:
    row = QHBoxLayout()
    t = QLabel(title)
    t.setObjectName("panelTitle")
    row.addWidget(t)
    row.addStretch()
    b = QPushButton(link)
    b.setObjectName("link")
    b.setCursor(Qt.PointingHandCursor)
    b.clicked.connect(on_link)
    row.addWidget(b)
    return row, b


def hairline() -> QFrame:
    line = QFrame()
    line.setFixedHeight(1)
    line.setStyleSheet(f"background:{theme.P.line}; border:none;")
    line.setProperty("hairline", True)
    return line


class RecentPanel(QFrame):
    open_history = Signal()
    open_board = Signal(str)
    ROWS = 6

    def __init__(self, state: AppState):
        super().__init__()
        self.state = state
        self.setObjectName("panel")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 16, 22, 14)
        lay.setSpacing(8)
        head, _ = panel_head("Recently programmed", "View all", self.open_history.emit)
        lay.addLayout(head)
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(0)
        self.grid.setVerticalSpacing(0)
        lay.addLayout(self.grid)
        lay.addStretch()
        self.refresh()

    def refresh(self) -> None:
        while self.grid.count():
            w = self.grid.takeAt(0).widget()
            if w:
                w.deleteLater()
        P = theme.P
        names = {b.id: b.name for b in self.state.boards}
        recs = self.state.history.recent(self.ROWS)
        if not recs:
            empty = QLabel("No programming records.")
            empty.setObjectName("muted")
            empty.setStyleSheet(f"color:{P.muted}; padding-top:10px;")
            self.grid.addWidget(empty, 0, 0)
            return
        for i, r in enumerate(recs):
            if r.success:
                result, color = "Verified", theme.GOOD
            else:
                msg = r.message.split(":")[0].strip() if r.message else "Failed"
                result, color = (msg if len(msg) < 26 else "Failed"), theme.BAD
            cells = [
                (names.get(r.board_id, r.board_id), P.fg, 500),
                (self.state.describe(r)[0], P.muted, 400),
                (r.user or "?", P.muted, 400),
                (LINK_NAMES.get(r.transport, r.transport), P.muted, 400),
                (when(r.finished_at), P.muted, 400),
                (result, color, 500),
            ]
            for c, (text, col, weight) in enumerate(cells):
                lbl = QLabel(text)
                lbl.setStyleSheet(f"color:{col}; font-weight:{weight}; padding:8px 18px 8px 0; "
                                  f"border-top:1px solid {P.line};")
                lbl.setToolTip(r.message or "")
                if c == 5:
                    lbl.setStyleSheet(lbl.styleSheet().replace("8px 18px 8px 0", "8px 0"))
                    lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.grid.addWidget(lbl, i, c)
        self.grid.setColumnStretch(4, 1)


class TargetPanel(QFrame):
    """Car state: which package the car matches, or what changed since the last one saved or
    loaded. Packages are save points, so nothing here says the car is wrong."""

    change = Signal()          # open the packages list
    plan = Signal()            # plan a new package
    load = Signal(str)         # load a package by id

    def __init__(self, state: AppState):
        super().__init__()
        self.state = state
        self.setObjectName("panel")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 16, 22, 16)
        lay.setSpacing(0)
        head, self.change_btn = panel_head("Car state", terms.SETS, self.change.emit)
        lay.addLayout(head)
        lay.addSpacing(8)
        self.name = QLabel()
        self.name.setObjectName("big")
        lay.addWidget(self.name)
        self.sub = QLabel()
        self.sub.setObjectName("muted")
        lay.addWidget(self.sub)
        lay.addSpacing(10)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(0)
        lay.addLayout(self.rows)
        lay.addStretch()
        lay.addSpacing(12)
        btns = QHBoxLayout()
        btns.setSpacing(10)
        self.save_btn = QPushButton(f"Plan a {terms.set_}…")
        self.save_btn.setCursor(Qt.PointingHandCursor)
        self.save_btn.clicked.connect(self.plan.emit)
        self.load_btn = QPushButton()
        self.load_btn.setObjectName("primary")
        self.load_btn.setCursor(Qt.PointingHandCursor)
        self.load_btn.clicked.connect(lambda: self.load.emit(self._back) if self._back else self.change.emit())
        sp = self.load_btn.sizePolicy()
        sp.setRetainSizeWhenHidden(True)
        self.load_btn.setSizePolicy(sp)
        btns.addWidget(self.save_btn, 1)
        btns.addWidget(self.load_btn, 1)
        lay.addLayout(btns)
        self._back = ""
        self.setContextMenuPolicy(Qt.CustomContextMenu)   # right-click: copy what the car runs
        self.customContextMenuRequested.connect(self._menu)
        self.refresh()

    def _menu(self, _pos) -> None:
        from PySide6.QtGui import QCursor, QGuiApplication

        m = QMenu(self)
        m.addAction("Copy car state", lambda: QGuiApplication.clipboard().setText(self.state.car_summary()))
        theme.round_menu(m)
        m.exec(QCursor.pos())

    def refresh(self) -> None:
        self._refresh()
        self.save_btn.setVisible(self.state.can("admin"))
        if self._back and not self.state.can("program"):   # viewers can look at packages, not load them
            self._back = ""
            self.load_btn.setText(f"Open {terms.sets_}")

    def _refresh(self) -> None:
        while self.rows.count():
            w = self.rows.takeAt(0).widget()
            if w:
                w.setParent(None)
                w.deleteLater()
        P = theme.P
        cs = self.state.car_state()
        self._back = ""
        if cs is None:
            self.name.setText(f"No {terms.sets_}")
            self.sub.setText("")
            self.load_btn.setText(f"Open {terms.sets_}")
            return
        kind, package, changed = cs
        if kind == "other":
            self.name.setText(f"Not a saved {terms.set_}")
            self.sub.setText(f"Load a {terms.set_}, or plan one for this state.")
            self.load_btn.setText(f"Load a {terms.set_}…")
            return
        if kind == "matches":
            self.name.setText(package.name)
            self.sub.setText(f"The car matches this {terms.set_}")
            self.load_btn.setText(f"Load a {terms.set_}…")
            return
        self.name.setText(f"Changed since {package.name}")
        self.sub.setText(f"{len(changed)} board{'s' if len(changed) != 1 else ''} differ")
        for bid in changed[:3]:
            b = self.state.board(bid)
            row = QLabel(f"<span style='color:{P.fg}; font-weight:500'>{b.name if b else bid}</span>")
            have = self.state.version_on_car(bid) or "No record"
            if have.startswith("local:"):
                have = "Local build"
            right = QLabel(f"{package.label(bid)} → {have}")
            right.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            w = QWidget()
            hl = QHBoxLayout(w)
            hl.setContentsMargins(0, 7, 0, 7)
            hl.addWidget(row)
            hl.addStretch()
            hl.addWidget(right)
            w.setStyleSheet(f"QWidget{{border-top:1px solid {P.line};}} QLabel{{border:none; color:{P.muted};}}")
            self.rows.addWidget(w)
        if len(changed) > 3:
            more = QLabel(f"and {len(changed) - 3} more")
            more.setObjectName("muted")
            self.rows.addWidget(more)
        self._back = package.id
        self.load_btn.setText(f"Back to {package.name}" if len(package.name) < 16 else "Load it again")


# ------------------------------------------------------------------ page
class HomePage(QWidget):
    open_board = Signal(str)
    add_board = Signal()
    edit_board = Signal(str)
    program_build = Signal(str)   # program the newest build in the board's workspace
    install_bootloader = Signal(str)
    manage_packages = Signal()
    plan_package = Signal()
    load_package = Signal(str)
    open_history = Signal()

    def __init__(self, state: AppState):
        super().__init__()
        self.state = state
        self.tiles: dict[str, BoardCard] = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 30, 0, 24)
        outer.setSpacing(0)
        outer.addStretch(1)  # keeps the content vertically centred in a big window

        head = QHBoxLayout()
        head.setContentsMargins(MIN_SIDE, 0, MIN_SIDE, 0)
        title = QLabel("Boards")
        title.setObjectName("h1")
        head.addWidget(title)
        head.addStretch()
        self.prev_btn = QPushButton("‹")
        self.next_btn = QPushButton("›")
        self.count = QLabel()
        self.count.setObjectName("muted")
        for w in (self.prev_btn, self.count, self.next_btn):
            if isinstance(w, QPushButton):
                w.setObjectName("arrow")
                w.setCursor(Qt.PointingHandCursor)
            head.addWidget(w)
            head.addSpacing(8)
        self.prev_btn.clicked.connect(lambda: self.rail.page(-1))
        self.next_btn.clicked.connect(lambda: self.rail.page(1))
        self.head = head
        outer.addLayout(head)
        outer.addSpacing(6)

        self.rail = Rail()
        self.rail.moved.connect(self._update_nav)
        outer.addWidget(self.rail)
        outer.addSpacing(14)

        self.panels = QWidget()
        pl = QHBoxLayout(self.panels)
        pl.setContentsMargins(MIN_SIDE, 0, MIN_SIDE, 0)
        pl.setSpacing(GAP)
        self.recent = RecentPanel(state)
        self.target = TargetPanel(state)
        pl.addWidget(self.recent, 2)
        pl.addWidget(self.target, 1)
        outer.addWidget(self.panels)
        outer.addStretch(1)

        self.recent.open_history.connect(self.open_history)
        self.recent.open_board.connect(self.open_board)
        self.target.change.connect(self.manage_packages)
        self.target.plan.connect(self.plan_package)
        self.target.load.connect(self.load_package)

        state.boards_changed.connect(self.rebuild)
        state.releases_changed.connect(self._refresh_one)
        state.history_changed.connect(self._history_changed)
        state.packages_changed.connect(self.refresh_all)
        state.team_changed.connect(self.rebuild)
        self.rebuild()

    def rebuild(self) -> None:
        self.tiles.clear()
        cards: list[Card] = []
        for b in self.state.boards:
            c = BoardCard(b, self.state)
            c.clicked.connect(self.open_board)
            c.customContextMenuRequested.connect(lambda _pos, bid=b.id: self._menu(bid))
            self.tiles[b.id] = c
            cards.append(c)
        if self.state.can("admin"):
            add = AddCard()
            add.clicked.connect(lambda _id: self.add_board.emit())
            cards.append(add)
        self.rail.set_cards(cards)
        self.target.refresh()
        self.recent.refresh()

    def _menu(self, board_id: str) -> None:
        from PySide6.QtGui import QCursor

        m = QMenu(self)
        from ..localbuild import latest_build

        m.addAction("Open", lambda: self.open_board.emit(board_id))
        if self.state.can("program"):
            if latest_build(self.state.settings.workspaces.get(board_id)):
                m.addAction("Program your build", lambda: self.program_build.emit(board_id))
            m.addAction("Install bootloader…", lambda: self.install_bootloader.emit(board_id))
        if self.state.can("admin"):
            m.addAction("Edit board…", lambda: self.edit_board.emit(board_id))
        m.addSeparator()
        m.addAction("Refresh builds from GitHub", lambda: self.state.refresh_releases(board_id))
        theme.round_menu(m)
        m.exec(QCursor.pos())

    def _update_nav(self) -> None:
        n = len(self.state.boards)
        over = self.rail.overflowing
        for w in (self.prev_btn, self.next_btn):
            w.setVisible(over)
        if over:
            first, last = self.rail.visible_range()
            last = min(last, n)
            self.count.setText(f"{first}–{last} of {n}")
            sb = self.rail.horizontalScrollBar()
            self.prev_btn.setEnabled(sb.value() > 0)
            self.next_btn.setEnabled(sb.value() < sb.maximum())
        else:
            self.count.setText(f"{n} board{'s' if n != 1 else ''}")

    def _refresh_one(self, board_id: str) -> None:
        t = self.tiles.get(board_id)
        if t:
            t.refresh()
        self.target.refresh()

    def _history_changed(self, board_id: str) -> None:
        self._refresh_one(board_id)
        self.recent.refresh()
        self.target.refresh()

    def refresh_all(self) -> None:
        for t in self.tiles.values():
            t.refresh()
        self.target.refresh()
        self.recent.refresh()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        win = self.window()
        k = ui_scale(win.width(), win.height())
        self.rail.set_scale(k)
        if abs(k - getattr(self, "_k", 1.0)) >= 0.05:  # text grows with the cards, once resizing pauses
            self._pending_k = k
            if not hasattr(self, "_restyle_timer"):
                from PySide6.QtCore import QTimer
                self._restyle_timer = QTimer(self, singleShot=True, interval=150)
                self._restyle_timer.timeout.connect(self._apply_text_scale)
            self._restyle_timer.start()
        side = round(MIN_SIDE * k)
        self.head.setContentsMargins(side, 0, side, 0)
        self.panels.layout().setContentsMargins(side, 0, side, 0)
        self.panels.layout().setSpacing(round(GAP * k))
        rows = max(4, min(10, 4 + (win.height() - DESIGN[1]) // 70))  # more recent flashes when there's room
        if rows != self.recent.ROWS:
            self.recent.ROWS = rows
            self.recent.refresh()

    def _apply_text_scale(self) -> None:
        k = self._k = self._pending_k
        self.setStyleSheet(
            f"QWidget {{ font-size: {theme.BODY * k:.1f}pt; }} QLabel#h1 {{ font-size: {theme.PAGE * k:.1f}pt; }}"
            f" QLabel#panelTitle {{ font-size: {theme.BODY * k:.1f}pt; }}"
            f" QLabel#big {{ font-size: {theme.TITLE * k:.1f}pt; }}"
            f" QPushButton#link {{ font-size: {theme.BODY * k:.1f}pt; }}")

    def restyle(self) -> None:
        for c in self.rail.cards:
            c.restyle()
        self.rail.fade.update()
        self.refresh_all()
