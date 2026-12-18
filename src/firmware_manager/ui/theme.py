"""Dark theme shared by every window."""

BG = "#0f172a"
PANEL = "#1e293b"
PANEL_HI = "#273449"
BORDER = "#334155"
TEXT = "#e2e8f0"
MUTED = "#94a3b8"
ACCENT = "#3b82f6"

STYLESHEET = f"""
QWidget {{ background: {BG}; color: {TEXT}; font-size: 10pt; }}
QLabel {{ background: transparent; }}
QLabel#muted {{ color: {MUTED}; }}
QLabel#h1 {{ font-size: 18pt; font-weight: 600; }}
QLabel#h2 {{ font-size: 13pt; font-weight: 600; }}
QFrame#panel, QGroupBox {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 10px; }}
QGroupBox {{ margin-top: 14px; padding-top: 10px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 4px; color: {MUTED}; }}
QFrame#tile {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 12px; }}
QFrame#tile:hover {{ background: {PANEL_HI}; border-color: {ACCENT}; }}
QPushButton {{ background: {PANEL_HI}; border: 1px solid {BORDER}; border-radius: 6px; padding: 6px 14px; }}
QPushButton:hover {{ border-color: {ACCENT}; }}
QPushButton:disabled {{ color: #64748b; }}
QPushButton#primary {{ background: {ACCENT}; border-color: {ACCENT}; color: white; font-weight: 600; }}
QPushButton#primary:disabled {{ background: #1e3a8a; color: #94a3b8; }}
QPushButton#danger {{ background: #7f1d1d; border-color: #b91c1c; }}
QLineEdit, QComboBox, QSpinBox, QPlainTextEdit, QTextBrowser, QTableWidget, QListWidget {{
    background: {PANEL}; border: 1px solid {BORDER}; border-radius: 6px; padding: 4px;
    selection-background-color: {ACCENT};
}}
QHeaderView::section {{ background: {PANEL_HI}; color: {MUTED}; border: none; padding: 6px; }}
QTableWidget {{ gridline-color: {BORDER}; }}
QProgressBar {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 6px; text-align: center; height: 20px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 5px; }}
QTabWidget::pane {{ border: 1px solid {BORDER}; border-radius: 8px; }}
QTabBar::tab {{ background: {PANEL}; padding: 6px 14px; border-top-left-radius: 6px; border-top-right-radius: 6px; }}
QTabBar::tab:selected {{ background: {PANEL_HI}; }}
QToolBar {{ background: {PANEL}; border-bottom: 1px solid {BORDER}; spacing: 6px; padding: 4px; }}
QStatusBar {{ background: {PANEL}; color: {MUTED}; }}
QScrollArea {{ border: none; }}
"""


def style_pill(label, text: str, color: str) -> None:
    """Turn a QLabel into a coloured status pill."""
    label.setText(text)
    label.setStyleSheet(
        f"background:{color}; color:white; border-radius:9px; padding:3px 10px; font-weight:600;"
    )
    from PySide6.QtWidgets import QSizePolicy

    label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)


def apply_palette(app) -> None:
    from PySide6.QtGui import QColor, QPalette

    pal = app.palette()
    pal.setColor(QPalette.Link, QColor("#60a5fa"))
    pal.setColor(QPalette.LinkVisited, QColor("#a78bfa"))
    app.setPalette(pal)
