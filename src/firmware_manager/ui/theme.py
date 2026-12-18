"""Visual style: near-black canvas, white type, almost no chrome."""

BG = "#141414"
SURFACE = "#1f1f1f"
SURFACE_HI = "#2a2a2a"
LINE = "#2f2f2f"
TEXT = "#ffffff"
SOFT = "#b3b3b3"
MUTED = "#808080"
ACCENT = "#e50914"

FONT = "'Segoe UI Variable Display', 'Segoe UI', 'Inter', 'Helvetica Neue', Arial, sans-serif"

STYLESHEET = f"""
* {{ font-family: {FONT}; }}
QWidget {{ background: {BG}; color: {TEXT}; font-size: 10.5pt; }}
QLabel {{ background: transparent; }}
QLabel#muted {{ color: {MUTED}; }}
QLabel#soft {{ color: {SOFT}; }}
QLabel#brand {{ font-size: 13pt; font-weight: 800; letter-spacing: 1px; color: {TEXT}; }}
QLabel#question {{ font-size: 30pt; font-weight: 500; }}
QLabel#hero {{ font-size: 34pt; font-weight: 800; }}
QLabel#section {{ font-size: 14pt; font-weight: 700; }}
QLabel#tileName {{ color: {MUTED}; font-size: 12pt; }}
QLabel#tileStatus {{ color: {MUTED}; font-size: 9pt; }}

QPushButton {{
    background: transparent; color: {SOFT}; border: 1px solid {MUTED};
    padding: 8px 22px; font-size: 10.5pt; letter-spacing: 1px;
}}
QPushButton:hover {{ color: {TEXT}; border-color: {TEXT}; }}
QPushButton:disabled {{ color: #555; border-color: #444; }}
QPushButton#play {{
    background: {TEXT}; color: #000; border: none; border-radius: 4px;
    padding: 10px 28px; font-size: 12pt; font-weight: 700; letter-spacing: 0;
}}
QPushButton#play:hover {{ background: #d9d9d9; }}
QPushButton#play:disabled {{ background: #5a5a5a; color: #2a2a2a; }}
QPushButton#secondary {{
    background: rgba(109,109,110,0.7); color: {TEXT}; border: none; border-radius: 4px;
    padding: 10px 24px; font-size: 12pt; font-weight: 600; letter-spacing: 0;
}}
QPushButton#secondary:hover {{ background: rgba(109,109,110,0.45); }}
QPushButton#secondary:disabled {{ color: #777; }}
QPushButton#link {{ border: none; padding: 4px 8px; color: {SOFT}; letter-spacing: 0; }}
QPushButton#link:hover {{ color: {TEXT}; }}
QPushButton#tabOn {{ border: none; border-bottom: 2px solid {ACCENT}; padding: 6px 2px; margin-right: 22px;
    color: {TEXT}; font-weight: 700; letter-spacing: 0; }}
QPushButton#tabOff {{ border: none; border-bottom: 2px solid transparent; padding: 6px 2px; margin-right: 22px;
    color: {MUTED}; font-weight: 700; letter-spacing: 0; }}
QPushButton#tabOff:hover {{ color: {SOFT}; }}

QLineEdit, QComboBox, QSpinBox, QPlainTextEdit, QTextBrowser, QListWidget {{
    background: {SURFACE}; border: 1px solid {LINE}; border-radius: 4px; padding: 5px;
    selection-background-color: #404040;
}}
QComboBox::drop-down {{ border: none; }}
QComboBox QAbstractItemView {{ background: {SURFACE}; border: 1px solid {LINE}; }}
QGroupBox {{ border: 1px solid {LINE}; border-radius: 6px; margin-top: 14px; padding-top: 10px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 4px; color: {MUTED}; }}
QCheckBox {{ background: transparent; }}

QTableWidget {{ border: none; background: transparent; gridline-color: transparent; outline: 0; }}
QTableWidget::item {{ padding: 12px 8px; border-bottom: 1px solid {LINE}; }}
QTableWidget::item:selected {{ background: {SURFACE_HI}; color: {TEXT}; }}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{ background: transparent; color: {MUTED}; border: none; padding: 6px 8px;
    font-size: 9pt; }}

QProgressBar {{ background: #3a3a3a; border: none; border-radius: 0; max-height: 4px; }}
QProgressBar::chunk {{ background: {ACCENT}; }}
QScrollArea {{ border: none; }}
QScrollBar:vertical {{ background: transparent; width: 10px; }}
QScrollBar::handle:vertical {{ background: #3a3a3a; border-radius: 5px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
QStatusBar {{ background: {BG}; color: {MUTED}; }}
QDialog, QMessageBox {{ background: {SURFACE}; }}
QDialog QWidget, QMessageBox QWidget {{ background: {SURFACE}; }}
QToolTip {{ background: {SURFACE_HI}; color: {TEXT}; border: 1px solid {LINE}; }}
"""


def style_pill(label, text: str, color: str) -> None:
    """A small coloured dot followed by the status text."""
    label.setText(f'<span style="color:{color};">●</span>&nbsp;<span style="color:{SOFT};">{text}</span>')


def apply_palette(app) -> None:
    from PySide6.QtGui import QColor, QPalette

    pal = app.palette()
    pal.setColor(QPalette.Link, QColor(TEXT))
    pal.setColor(QPalette.LinkVisited, QColor(SOFT))
    app.setPalette(pal)
