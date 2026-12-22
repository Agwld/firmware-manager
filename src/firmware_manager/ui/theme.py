"""Visual style: SUFST blues, carbon and white, with a dark and a light mode.

Colours live in a Palette. `P` is the active one; custom-painted widgets read it at paint
time, and `apply(app, mode)` swaps it and rebuilds the stylesheet, so the whole window
follows a mode switch without being rebuilt.
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib import resources

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPixmap

FONT = "'Segoe UI Variable Text', 'Segoe UI', 'Inter', 'Helvetica Neue', Arial, sans-serif"

ACCENT = "#2a56c6"       # SUFST blue
ACCENT_DEEP = "#1f43a0"
ACCENT_LIGHT = "#8fb0ff"  # same hue, for small text on dark backgrounds
# One type scale for the whole app (pt). Nothing else: odd sizes read as accidental.
SMALL, BODY, SUB, TITLE, PAGE, HERO = 9, 10, 12, 15, 18, 26

GOOD = "#34c759"
BAD = "#ff5a52"


def amber() -> str:
    """Text colour for amber notes: worth a second look, not an error."""
    return "#f2b552" if P.dark else "#93580a"


@dataclass(frozen=True)
class Palette:
    name: str
    dark: bool
    bg: str            # window background (top)
    bg2: str           # window background (bottom), for the dark-mode gradient
    glow: str          # faint blue glow, top left (dark mode only)
    fg: str
    muted: str
    card: str
    card_line: str
    bar: str           # top and bottom bars
    line: str          # hairlines
    hover: str
    field: str         # inputs
    chip_ok_bg: str
    chip_ok_fg: str
    chip_na_bg: str
    chip_na_fg: str
    chip_bad_bg: str
    safety_bg: str     # red warning box
    safety_line: str
    safety_fg: str
    toggle: str
    toggle_on: str
    carbon: tuple      # (base, shadow, highlight) of the twill
    carbon_alpha: float
    shadow: int        # card drop-shadow alpha
    logo: str          # stag colour
    window_edge: str = "#3a3f48"   # thin edge round the window when it isn't maximised
    button: str = "#22262d"        # secondary buttons: a fill, no outline
    button_hover: str = "#2b3038"


DARK = Palette(
    name="dark", dark=True, bg="#0f1115", bg2="#0b0c0f", glow="rgba(47,127,240,0.07)",
    fg="#f4f6f9", muted="#8b94a3", card="#181b20", card_line="#23272e", bar="#14171b",
    line="#23272e", hover="#1f2329", field="#21252c",
    chip_ok_bg="rgba(52,199,89,0.13)", chip_ok_fg="#5fd37f",
    chip_na_bg="#23272e", chip_na_fg="#8b94a3", chip_bad_bg="rgba(255,90,82,0.14)",
    safety_bg="rgba(255,90,82,0.10)", safety_line="rgba(255,90,82,0.45)", safety_fg="#ff8a84",
    toggle="#1b1f25", toggle_on="#2a2f37",
    carbon=("#15171b", "#0c0d10", "#2a2e35"), carbon_alpha=0.55, shadow=90, logo="#ffffff",
)

LIGHT = Palette(
    name="light", dark=False, bg="#e9edf2", bg2="#e6e9f0", glow="rgba(42,86,198,0.06)",
    fg="#0b1b33", muted="#5f6f85", card="#f9fafc", card_line="#dbe1e9", bar="#f4f6f9",
    line="#d6dde6", hover="#eef2f7", field="#eaeef3",
    chip_ok_bg="#e2f5e7", chip_ok_fg="#1f7a3a",
    chip_na_bg="#eef1f5", chip_na_fg="#6a7a90", chip_bad_bg="#ffecea",
    safety_bg="#fff1f0", safety_line="#f5b5b0", safety_fg="#b3261e",
    toggle="#e2e7ee", toggle_on="#ffffff",
    carbon=("#eef1f5", "#e6eaf0", "#f8f9fb"), carbon_alpha=1.0, window_edge="#b9c0ca", shadow=22, logo="#111317",
    button="#dde3eb", button_hover="#d2d9e3",
)

PALETTES = {"dark": DARK, "light": LIGHT}
P: Palette = DARK


def qcolor(css: str) -> QColor:
    """QColor from '#rrggbb' or 'rgba(r,g,b,a)' with a 0..1 alpha."""
    css = css.strip()
    if css.startswith("rgba"):
        r, g, b, a = (x.strip() for x in css[css.index("(") + 1:-1].split(","))
        return QColor(int(r), int(g), int(b), int(float(a) * 255))
    return QColor(css)


# ---------------------------------------------------------------- textures
_carbon_cache: dict[str, QPixmap] = {}
_logo_cache: dict[tuple, QPixmap] = {}


def carbon_tile() -> QPixmap:
    """A 2x2 twill tile, 24x24 logical px, drawn at 2x for high-DPI screens."""
    key = P.name
    if key in _carbon_cache:
        return _carbon_cache[key]
    base, shade, hi = (QColor(c) for c in P.carbon)
    cell, n, scale = 6, 4, 2
    pm = QPixmap(cell * n * scale, cell * n * scale)
    pm.setDevicePixelRatio(scale)
    pm.fill(base)
    p = QPainter(pm)
    for i in range(n):
        for j in range(n):
            r = QRectF(i * cell, j * cell, cell, cell)
            warp = (i + j) % 4 in (0, 1)
            if warp:   # fibres run left-right: light band across the middle
                g = QLinearGradient(r.topLeft(), r.bottomLeft())
                g.setColorAt(0, base)
                g.setColorAt(0.5, hi)
                g.setColorAt(1, base)
            else:      # fibres run up-down
                g = QLinearGradient(r.topLeft(), r.topRight())
                g.setColorAt(0, shade)
                g.setColorAt(0.5, base)
                g.setColorAt(1, shade)
            p.fillRect(r, g)
    p.end()
    _carbon_cache[key] = pm
    return pm


_band_cache: dict[tuple, QImage] = {}


def paint_carbon_band(p: QPainter, rect: QRectF, start: float, mid1: float, mid2: float,
                      end: float) -> None:
    """Carbon twill across `rect`, faded in and out horizontally (fractions of the width)."""
    if P.carbon_alpha <= 0:
        return
    w, h = max(1, int(rect.width())), max(1, int(rect.height()))
    key = (P.name, w, h, start, mid1, mid2, end)
    img = _band_cache.get(key)
    if img is not None:   # built once per size: rebuilding it on every repaint made resizing slow
        p.drawImage(rect.topLeft(), img)
        return
    if len(_band_cache) > 8:
        _band_cache.clear()
    img = QImage(w * 2, h * 2, QImage.Format_ARGB32_Premultiplied)
    img.setDevicePixelRatio(2)
    img.fill(Qt.transparent)
    q = QPainter(img)
    q.fillRect(QRectF(0, 0, w, h), carbon_tile())
    q.setCompositionMode(QPainter.CompositionMode_DestinationIn)
    mask = QLinearGradient(QPointF(0, 0), QPointF(w, 0))
    for pos, a in ((0, 0), (start, 0), (mid1, 1), (mid2, 1), (end, 0), (1, 0)):
        mask.setColorAt(pos, QColor(0, 0, 0, int(255 * a * P.carbon_alpha)))
    q.fillRect(QRectF(0, 0, w, h), mask)
    q.end()
    _band_cache[key] = img
    p.drawImage(rect.topLeft(), img)


def logo_pixmap(height: int, dpr: float = 2.0) -> QPixmap:
    """The SUFST stag in the mode's logo colour, `height` logical px tall."""
    key = (P.logo, height, dpr)
    if key in _logo_cache:
        return _logo_cache[key]
    data = resources.files("firmware_manager").joinpath("resources/stag.png").read_bytes()
    src = QImage.fromData(data)
    src = src.scaledToHeight(int(height * dpr), Qt.SmoothTransformation)
    tinted = QImage(src.size(), QImage.Format_ARGB32_Premultiplied)
    tinted.fill(QColor(P.logo))
    q = QPainter(tinted)
    q.setCompositionMode(QPainter.CompositionMode_DestinationIn)
    q.drawImage(0, 0, src)
    q.end()
    pm = QPixmap.fromImage(tinted)
    pm.setDevicePixelRatio(dpr)
    _logo_cache[key] = pm
    return pm


# ---------------------------------------------------------------- stylesheet
def _res(name: str) -> str:
    return str(resources.files("firmware_manager").joinpath("resources", name)).replace("\\", "/")


def stylesheet() -> str:
    chevron = _res(f"chevron-{P.name}.svg")
    check = _res("check.svg")
    menu_hover = accent_tint()
    return f"""
* {{ font-family: {FONT}; }}
QWidget {{ color: {P.fg}; font-size: {BODY}pt; }}
QMainWindow, QStackedWidget, QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; }}
QLabel {{ background: transparent; }}
QLabel#muted {{ color: {P.muted}; }}
QLabel#h1 {{ font-size: {PAGE}pt; font-weight: 600; }}
QLabel#hero {{ font-size: {HERO}pt; font-weight: 700; }}
QLabel#panelTitle {{ font-size: {BODY}pt; font-weight: 600; }}
QLabel#big {{ font-size: {TITLE}pt; font-weight: 600; }}

QPushButton {{
    background: {P.button}; color: {P.fg}; border: 1px solid transparent; border-radius: 4px;
    padding: 7px 16px; font-weight: 600;
}}
QPushButton:hover {{ background: {P.button_hover}; }}
QPushButton:disabled {{ color: {P.muted}; }}
QPushButton#primary {{ background: {ACCENT}; color: #ffffff; }}
QPushButton#primary:hover {{ background: #3566d6; }}
QPushButton#primary:disabled {{ background: {P.chip_na_bg}; color: {P.muted}; }}
QPushButton#link {{ border: none; background: transparent; padding: 4px 6px; color: {P.muted}; font-weight: 500; }}
QPushButton#link:hover {{ color: {P.fg}; background: transparent; }}
QPushButton#nav {{ border: none; background: transparent; padding: 4px 4px; color: {P.muted}; font-weight: 500; }}
QPushButton#nav:hover {{ color: {P.fg}; background: transparent; }}
QPushButton#navOn {{ border: none; border-bottom: 2px solid {accent_text()}; border-radius: 0; background: transparent;
    padding: 4px 4px 2px 4px; color: {P.fg}; font-weight: 600; }}
QPushButton#arrow {{ background: {P.button}; border-radius: 4px;
    padding: 0; min-width: 28px; max-width: 28px; min-height: 28px; max-height: 28px; font-size: {SUB}pt; }}
QPushButton#arrow:disabled {{ color: {P.line}; background: transparent; }}
QPushButton#tabOn {{ border: none; background: transparent; border-radius: 0; border-bottom: 2px solid {accent_text()}; padding: 6px 2px;
    margin-right: 22px; color: {P.fg}; }}
QPushButton#tabOff {{ border: none; background: transparent; border-radius: 0; border-bottom: 2px solid transparent; padding: 6px 2px;
    margin-right: 22px; color: {P.muted}; }}
QPushButton#tabOff:hover {{ color: {P.fg}; background: transparent; }}

QFrame#panel {{ background: {P.card}; border: none; border-radius: 6px; }}
QFrame#panel QLabel {{ background: transparent; }}

QLineEdit, QComboBox, QSpinBox, QPlainTextEdit, QTextBrowser, QListWidget {{
    background: {P.field}; border: 1px solid transparent; border-radius: 4px; padding: 6px 9px;
    selection-background-color: {ACCENT}; selection-color: #ffffff; min-height: 18px;
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{ border-color: {accent_text()}; }}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled {{ color: {P.muted}; }}
QComboBox {{ padding-right: 26px; }}
QComboBox::drop-down {{ border: none; width: 26px; subcontrol-origin: padding; subcontrol-position: center right; }}
QComboBox::down-arrow {{ image: url("{chevron}"); width: 12px; height: 12px; }}
QComboBox QAbstractItemView {{ background: {P.card}; border: 1px solid {P.card_line}; border-radius: 4px;
    padding: 4px; outline: 0; selection-background-color: {P.hover}; selection-color: {P.fg}; }}
QSpinBox::up-button, QSpinBox::down-button {{ width: 0; border: none; }}
QGroupBox {{ border: 1px solid {P.line}; border-radius: 4px; margin-top: 14px; padding-top: 10px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 4px; color: {P.muted}; }}
QCheckBox {{ background: transparent; spacing: 8px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 2px; border: 1px solid {P.line};
    background: {P.field}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; image: url("{check}"); }}
QDialog#sheet {{ background: {P.bg}; border: 1px solid {P.card_line}; border-radius: 8px; }}
QDialog#sheet[native="true"] {{ border: none; border-radius: 0; }}
QPlainTextEdit#runLog {{ background: {P.field}; border: none; border-radius: 4px; color: {P.muted}; font-size: {SMALL}pt; padding: 6px; }}
QPushButton#sheetClose {{ border: none; background: transparent; border-radius: 4px; padding: 0; color: {P.muted}; font-size: {SUB}pt;
    font-weight: 500; }}
QPushButton#sheetClose:hover {{ background: {P.hover}; color: {P.fg}; }}
QLabel#sheetTitle {{ font-size: {TITLE}pt; font-weight: 600; }}
QPushButton#seg {{ border: none; border-radius: 3px; padding: 5px 15px; color: {P.muted};
    background: {P.button}; font-weight: 500; }}
QPushButton#seg:hover {{ color: {P.fg}; }}
QPushButton#seg:checked {{ color: {"#ffffff" if P.dark else ACCENT_DEEP}; background: {accent_tint()}; font-weight: 600; }}
QPushButton#danger {{ background: {BAD}; color: #ffffff; }}
QPushButton#dangerLink {{ border: none; background: transparent; color: {BAD}; padding: 7px 4px; font-weight: 500; }}
QPushButton#dangerLink:hover {{ background: transparent; text-decoration: underline; }}
QPushButton#rowLink {{ border: none; background: transparent; padding: 2px 6px; color: {P.muted}; font-weight: 500; }}
QPushButton#rowLink:hover {{ color: {accent_text()}; background: transparent; }}
QLabel#amberNote {{ color: {amber()}; font-weight: 600; }}
QPushButton#rowButton {{ padding: 4px 16px; font-weight: 600; }}
QLabel#info {{ border: 1px solid {P.muted}; border-radius: 8px; color: {P.muted}; font-size: 8pt;
    font-weight: 700; font-family: Georgia, serif; font-style: italic; background: transparent; }}
QLabel#info:hover {{ border-color: {accent_text()}; color: {accent_text()}; }}
QFrame#safety {{ background: {P.safety_bg}; border: none; border-radius: 4px; }}
QFrame#safety QLabel {{ background: transparent; }}
QLabel#safetyTitle {{ color: {P.safety_fg}; font-weight: 700; }}
QLabel#safetyText {{ color: {P.safety_fg}; }}

QTableWidget {{ border: none; background: transparent; gridline-color: transparent; outline: 0; }}
QTableWidget::item {{ padding: 9px 8px; border-top: 1px solid {P.line}; }}
QTableWidget::item:selected {{ background: {P.hover}; color: {P.fg}; }}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{ background: transparent; color: {P.muted}; border: none; padding: 6px 8px; font-size: {SMALL}pt; }}

QProgressBar {{ background: {P.chip_na_bg}; border: none; border-radius: 2px; max-height: 4px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 2px; }}
QScrollArea {{ border: none; }}
QScrollBar:vertical {{ background: transparent; width: 10px; }}
QScrollBar::handle:vertical {{ background: {P.line}; border-radius: 5px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QDialog, QMessageBox {{ background: {P.bg}; }}
QToolTip {{ background: {P.card}; color: {P.fg}; border: 1px solid {P.line}; padding: 6px 8px; }}
QMenu {{ background: {P.card}; border: 1px solid {P.card_line}; padding: 5px; }}
QMenu[native="false"] {{ border-radius: 6px; }}
QMenu::item {{ padding: 7px 26px 7px 12px; border-radius: 3px; color: {P.fg}; background: transparent; }}
QMenu::item:selected {{ background: {menu_hover}; color: {P.fg}; }}
QMenu::item:disabled {{ color: {P.muted}; }}
QMenu::separator {{ height: 1px; background: {P.line}; margin: 5px 8px; }}
"""


def apply(app, mode: str) -> None:
    """Switch every window to `mode` ('dark' or 'light')."""
    global P
    P = PALETTES.get(mode, DARK)
    from PySide6.QtGui import QPalette

    pal = app.palette()
    for role, c in ((QPalette.Window, P.bg), (QPalette.Base, P.field), (QPalette.Text, P.fg),
                    (QPalette.WindowText, P.fg), (QPalette.Button, P.card), (QPalette.ButtonText, P.fg),
                    (QPalette.Link, accent_text()), (QPalette.Highlight, ACCENT)):
        pal.setColor(role, QColor(c))
    app.setPalette(pal)
    app.setStyleSheet(stylesheet())
    for w in app.topLevelWidgets():
        w.update()


def apply_palette(app) -> None:  # kept for older callers
    apply(app, P.name)


def accent_text() -> str:
    """The accent for text and outlines: the brand blue, lightened on dark backgrounds."""
    if P.dark:
        return "#6f9bff"
    return ACCENT


def round_menu(menu) -> None:
    """Card-style corners for a popup menu: Windows 11 rounds it itself; elsewhere the menu
    is drawn with see-through corners and a rounded stylesheet border."""
    from PySide6.QtCore import Qt
    from .chrome import native_round

    if menu.property("native") is None:
        menu.setWindowFlags(menu.windowFlags() | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        native = native_round(menu, P.card_line)
        if not native:
            menu.setAttribute(Qt.WA_TranslucentBackground)
        menu.setProperty("native", native)
        menu.style().unpolish(menu)
        menu.style().polish(menu)


def accent_tint() -> str:
    """Faint background in the accent hue, for selected pills and chips."""
    return "rgba(70,120,240,0.18)" if P.dark else "#e3eaf9"


def chip_colors(state_value: str) -> tuple[str, str]:
    """(background, text) for a status chip."""
    if state_value == "update":  # tinted, not filled, so it doesn't read as a button
        return accent_tint(), ACCENT_LIGHT if P.dark else ACCENT
    if state_value == "ok":
        return P.chip_ok_bg, P.chip_ok_fg
    if state_value == "failed":
        return P.chip_bad_bg, BAD
    if state_value == "local":  # trackside build: amber so it's never mistaken for a release
        return ("rgba(245,166,35,0.14)", "#f2b552") if P.dark else ("#fbefd9", "#93580a")
    return P.chip_na_bg, P.chip_na_fg


def chip_html(text: str, state_value: str) -> str:
    bg, fg = chip_colors(state_value)
    return (f"<span style='background:{bg}; color:{fg}; font-weight:600; font-size:{SMALL}pt;'>"
            f"&nbsp;&nbsp;{text}&nbsp;&nbsp;</span>")


def style_pill(label, text: str, color: str) -> None:
    """A small coloured dot followed by the status text."""
    label.setText(f'<span style="color:{color};">●</span>&nbsp;<span style="color:{P.muted};">{text}</span>')


def install_cursor_guard(app) -> None:
    """The hand cursor only where a click does something: a disabled button keeps the arrow,
    and gets its hand back when it is enabled again."""
    from PySide6.QtCore import QEvent, QObject, Qt
    from PySide6.QtWidgets import QWidget

    class Guard(QObject):
        def eventFilter(self, obj, ev):
            if ev.type() == QEvent.EnabledChange and isinstance(obj, QWidget):
                if not obj.isEnabled() and obj.testAttribute(Qt.WA_SetCursor) \
                        and obj.cursor().shape() == Qt.PointingHandCursor:
                    obj.setProperty("_hand", True)
                    obj.setCursor(Qt.ArrowCursor)
                elif obj.isEnabled() and obj.property("_hand"):
                    obj.setProperty("_hand", False)
                    obj.setCursor(Qt.PointingHandCursor)
            return False

    if getattr(app, "_cursor_guard", None) is None:
        app._cursor_guard = Guard(app)
        app.installEventFilter(app._cursor_guard)
