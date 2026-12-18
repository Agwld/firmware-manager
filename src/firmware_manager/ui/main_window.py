"""Main window: home page and per-board firmware manager in a stack."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFileDialog, QHBoxLayout, QLabel, QMainWindow, QMessageBox, QPushButton, QStackedWidget,
    QVBoxLayout, QWidget,
)

from .. import __version__
from ..config import APP_NAME, BACKENDS, TRANSPORTS
from .board_page import BoardPage
from .dialogs import BoardDialog, SettingsDialog, SuitesDialog
from .home import HomePage
from .state import AppState
from .theme import ACCENT, MUTED


class MainWindow(QMainWindow):
    def __init__(self, state: AppState):
        super().__init__()
        self.state = state
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.resize(1240, 820)

        # slim header: wordmark left, a few quiet links right
        header = QWidget()
        header.setFixedHeight(58)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(56, 0, 40, 0)
        brand = QPushButton("SUFST")
        brand.setObjectName("link")
        brand.setCursor(Qt.PointingHandCursor)
        brand.setStyleSheet(f"color:{ACCENT}; font-size:17pt; font-weight:900; letter-spacing:2px; padding:0;")
        brand.clicked.connect(self.go_home)
        hl.addWidget(brand)
        sub = QLabel("FIRMWARE")
        sub.setStyleSheet(f"color:{MUTED}; font-size:9pt; font-weight:700; letter-spacing:3px; padding-top:6px;")
        hl.addWidget(sub)
        hl.addStretch()
        self.sync_lbl = QLabel()
        self.sync_lbl.setObjectName("muted")
        hl.addWidget(self.sync_lbl)
        hl.addSpacing(10)
        for text, tip, fn in (
            ("Sync", "Pull the team's changes now", lambda: self.state.sync()),
            ("Check for updates", "Look for new releases on GitHub", lambda: self.state.refresh_releases()),
            ("Export", "Export the flash history as CSV", self._export),
            ("Settings", "Connection, GitHub and sharing", self.open_settings),
        ):
            b = QPushButton(text)
            b.setObjectName("link")
            b.setToolTip(tip)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(fn)
            hl.addWidget(b)
        self.link_lbl = QLabel()  # kept for status text; shown in the status bar
        state.sync_status.connect(self.sync_lbl.setText)

        self.stack = QStackedWidget()
        self.home = HomePage(state)
        self.page = BoardPage(state)
        self.stack.addWidget(self.home)
        self.stack.addWidget(self.page)
        central = QWidget()
        cl = QVBoxLayout(central)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        cl.addWidget(header)
        cl.addWidget(self.stack, 1)
        self.setCentralWidget(central)

        self.home.open_board.connect(self.open_board)
        self.home.add_board.connect(self.add_board)
        self.home.edit_board.connect(self.edit_board)
        self.home.manage_suites.connect(lambda: SuitesDialog(self.state, self).exec())
        self.page.back.connect(self.go_home)
        self.page.edit_board.connect(self.edit_board)
        self.page.open_settings.connect(self.open_settings)
        state.message.connect(lambda m: self.statusBar().showMessage(m, 8000))

        self._update_link_label()
        self.statusBar().setSizeGripEnabled(False)
        state.refresh_releases()
        state.sync()

    def _update_link_label(self) -> None:
        s = self.state.settings
        t = dict(TRANSPORTS).get(s.transport, s.transport)
        extra = f" · {s.can_device} @ {s.can_bitrate // 1000}k" if s.transport == "can" else ""
        self.link_lbl.setText(f"  {t}{extra} · {dict(BACKENDS).get(s.backend, s.backend)}")

    def go_home(self) -> None:
        if self.page.busy():
            return
        self.home.refresh_all()
        self.stack.setCurrentWidget(self.home)

    def open_board(self, board_id: str) -> None:
        self.page.show_board(board_id)
        self.stack.setCurrentWidget(self.page)

    def open_settings(self) -> None:
        if self.page.busy():
            QMessageBox.information(self, "Busy", "Settings can't change during a flash.")
            return
        dlg = SettingsDialog(self.state.settings, self)
        if dlg.exec():
            self.state.settings = dlg.apply()
            self._update_link_label()
            if self.page.board_id:
                self.page.reload()
            self.state.refresh_releases()
            self.state.sync()

    def add_board(self) -> None:
        dlg = BoardDialog(None, list(self.state.boards), self)
        if dlg.exec() and dlg.result_board:
            self.state.set_boards(self.state.boards + [dlg.result_board])
            self.state.refresh_releases(dlg.result_board.id)

    def edit_board(self, board_id: str) -> None:
        board = self.state.board(board_id)
        if not board:
            return
        others = [b for b in self.state.boards if b.id != board_id]
        dlg = BoardDialog(board, others, self)
        if not dlg.exec():
            return
        if dlg.deleted:
            self.state.set_boards(others)
            self.go_home()
            return
        new = dlg.result_board
        boards = [new if b.id == board_id else b for b in self.state.boards]
        self.state.set_boards(boards)
        if new.id != board_id:
            self.page.board_id = new.id
        self.state.refresh_releases(new.id)

    def _export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export flash history", "flash-history.csv", "CSV (*.csv)")
        if path:
            self.state.history.export_csv(path)
            self.statusBar().showMessage(f"Saved {path}", 5000)

    def closeEvent(self, e):
        if self.page.busy():
            QMessageBox.warning(self, "Flash in progress",
                                "A board is being flashed. Wait for it to finish or cancel it first.")
            e.ignore()
            return
        super().closeEvent(e)
