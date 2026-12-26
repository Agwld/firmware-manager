"""Main window: carbon header, home page or board page, carbon status bar."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QFileDialog, QMainWindow, QStackedWidget, QVBoxLayout

from ..config import APP_NAME, KNOWN_CAN_DEVICES, TRANSPORTS
from ..image import FORMATS
from . import terms, theme
from .batch import BatchFlashDialog
from .board_page import BoardPage
from .chrome import Background, Footer, Header, ResizeGrips, ThemeFade, Toast, WindowEdge
from .dialogs import BoardDialog, SettingsDialog
from .home import BoardCard, HomePage
from .libraries import LibrariesPage
from .sheet import notify
from .state import AppState


class MainWindow(QMainWindow):
    def __init__(self, state: AppState):
        super().__init__()
        self.state = state
        self.setWindowTitle(APP_NAME)
        self.setWindowFlags(self.windowFlags() | Qt.FramelessWindowHint)  # the carbon header is the title bar
        self.resize(1280, 800)
        self.setMinimumSize(980, 680)
        theme.apply(QApplication.instance(), state.settings.theme)
        theme.install_cursor_guard(QApplication.instance())

        self.header = Header([("packages", terms.SETS), ("libraries", "Tools and libraries"),
                              ("bootloaders", "Bootloaders"), ("history", "History"), ("team", "Team"),
                              ("settings", "Settings")],
                             state.settings.theme)
        self.header.home.connect(self.go_home)
        self.header.nav.connect(self._nav)
        self.header.mode_changed.connect(self.set_mode)

        self.stack = QStackedWidget()
        self.home = HomePage(state)
        self.page = BoardPage(state)
        self.stack.addWidget(self.home)
        self.stack.addWidget(self.page)
        self.libraries = LibrariesPage(state)
        self.libraries.back.connect(self.go_home)
        self.stack.addWidget(self.libraries)
        from .bootloaders import BootloadersPage
        self.bootloaders = BootloadersPage(state)
        self.bootloaders.back.connect(self.go_home)
        self.stack.addWidget(self.bootloaders)
        from .team import TeamPage
        self.team = TeamPage(state)
        self.team.back.connect(self.go_home)
        self.stack.addWidget(self.team)
        from .pages import HistoryPage, PackagesPage
        self.packages = PackagesPage(state)
        self.packages.back.connect(self.go_home)
        self.packages.load.connect(self.load_package)
        self.stack.addWidget(self.packages)
        self.history = HistoryPage(state)
        self.history.back.connect(self.go_home)
        self.stack.addWidget(self.history)
        state.team_changed.connect(self._apply_role)
        self._apply_role()
        self.footer = Footer()

        central = Background()
        cl = QVBoxLayout(central)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        cl.addWidget(self.header)
        cl.addWidget(self.stack, 1)
        cl.addWidget(self.footer)
        self.setCentralWidget(central)
        self.toast = Toast(central, self.footer)
        self.edge = WindowEdge(central)
        self.edge.setup()
        self.grips = ResizeGrips(self)
        self.setAcceptDrops(True)   # drop a build file on a board tile, or on a board's page, to program it
        self._drop_card: BoardCard | None = None

        self.home.open_board.connect(self.open_board)
        self.home.add_board.connect(self.add_board)
        self.home.edit_board.connect(self.edit_board)
        self.home.program_build.connect(self.program_build)
        self.home.install_bootloader.connect(lambda bid: (self.open_board(bid), self.page._install_bootloader()))
        self.home.manage_packages.connect(self.open_packages)
        self.home.open_history.connect(self.open_history)
        self.home.plan_package.connect(self.plan_package)
        self.home.load_package.connect(self.load_package)
        self.page.back.connect(self.go_home)
        self.page.edit_board.connect(self.edit_board)
        self.page.open_settings.connect(self.open_settings)
        state.sync_status.connect(self._sync_status)
        self.footer.clicked.connect(self._footer_clicked)
        state.message.connect(self._toast)
        state.packages_changed.connect(self._update_footer)
        state.history_changed.connect(lambda _b: self._update_footer())

        self._batch_running = False
        state.busy = lambda: self.page.busy() or self._batch_running
        state.bus_changed.connect(self._bus_changed)

        # F5 checks GitHub and syncs; Esc (or the mouse's back button) goes back to the boards
        QShortcut(QKeySequence(Qt.Key_F5), self, self.refresh_now)
        QShortcut(QKeySequence(Qt.Key_Escape), self, self.go_home)
        QShortcut(QKeySequence.Open, self, self._open_file)   # Ctrl+O: program a file on the open board

        self._update_footer()
        state.refresh_releases()
        state.sync()
        state.detect_adapters()
        state.probe()

    # ------------------------------------------------------------------ chrome
    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.grips.place()
        if hasattr(self, "toast") and self.toast.isVisible():
            self.toast.place()

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.WindowStateChange:
            self.grips.place()
            self.header.win_buttons["max"].update()
            self.edge.reshape()   # rounded with an edge only when not maximised
        elif e.type() == QEvent.ActivationChange and self.isActiveWindow() and self.page.board_id \
                and not self.page.busy():
            self.page.find_workspace_build()   # back from VS Code: offer the build just made

    def _bus_changed(self) -> None:
        self.home.refresh_all()
        if self.page.board_id:
            self.page.reload()
        self._update_footer()

    def _footer_clicked(self, part: str) -> None:
        if part == "target":
            self.open_packages()
        elif part == "sync" and self.state.settings.github_token:
            self.state.sync()
        else:   # the connection, or sync before signing in
            self.open_settings()

    # routine news stays in the footer's tooltip; anything someone should act on pops up
    QUIET = ("Shared ", "Synced:", "Downloading ")

    def _sync_status(self, text: str) -> None:
        """Footer sync text; the reason for a failure is on hover, and a click tries again."""
        self.footer.sync.setText(text)
        err = self.state.sync_error
        self.footer.sync.setToolTip(f"{err}\nClick to try again." if err and not text.startswith(("Synced", "Syncing"))
                                    else "Click to sync now.")

    def _toast(self, text: str) -> None:
        self.footer.target.setToolTip(text)
        if not text or text.startswith(self.QUIET) or " is now running " in text:
            return   # the program dialog already said how it went
        if self.toast.isVisible() and self.toast.text == text:
            self.toast.timer.start()   # same news again (e.g. every board offline): don't flicker
            return
        self.toast.show_text(text)

    def _update_footer(self) -> None:
        s = self.state.settings
        if s.backend == "simulated":
            self.footer.set_link("Simulator", "no hardware", None)
        elif s.transport == "can":
            name = dict(KNOWN_CAN_DEVICES).get(s.can_device, s.can_device).split(" (")[0]
            ads = self.state.adapters
            if ads is not None and not any(a.device == s.can_device and a.channel == s.can_channel for a in ads):
                self.footer.set_link(name, "not connected", False)
            else:
                n = len(self.state.reported)
                detail = f"{n} board{'s' if n != 1 else ''} on the bus" if self.state.probed else f"channel {s.can_channel}"
                self.footer.set_link(name, detail, True if ads is not None or self.state.probed else None)
        else:
            self.footer.set_link(dict(TRANSPORTS).get(s.transport, s.transport), "", None)
        if s.transport == "can":
            self.footer.bus.setText(f"CAN · {s.can_bitrate / 1e6:g} Mbit/s" if s.can_bitrate >= 1e6
                                    else f"CAN · {s.can_bitrate // 1000} kbit/s")
        elif s.transport == "net":
            self.footer.bus.setText(f"TCP {s.net_address}:{s.net_port}")
        elif s.transport == "rs232":
            self.footer.bus.setText(f"{s.serial_port} · {s.serial_baud} baud")
        else:
            self.footer.bus.setText("USB")

    def set_mode(self, mode: str) -> None:
        self.state.settings.theme = mode
        self.state.settings.save()
        fade = ThemeFade(self) if self.isVisible() else None
        theme.apply(QApplication.instance(), mode)
        self.edge.setup()
        self.header.refresh()
        self.footer.restyle()
        self._update_footer()
        self.home.restyle()
        self.page.restyle()
        self.centralWidget().update()
        if fade:
            fade.raise_()
            fade.start()

    def _nav(self, key: str) -> None:
        {"packages": self.open_packages, "libraries": self.open_libraries,
         "bootloaders": self.open_bootloaders, "history": self.open_history, "team": self.open_team,
         "settings": self.open_settings}[key]()

    # ------------------------------------------------------------------ pages
    def _show_page(self, page) -> None:
        """Switch pages with a short cross-fade (a picture of the old page fading out on top)."""
        if page is self.stack.currentWidget():
            return
        fade = ThemeFade(self, duration=170, area=self.stack) if self.isVisible() else None
        self.stack.setCurrentWidget(page)
        if fade:
            fade.raise_()
            fade.start()

    def go_home(self) -> None:
        if self.page.busy():
            return
        self.home.refresh_all()
        self._show_page(self.home)
        self.header.set_active(None)

    def open_board(self, board_id: str) -> None:
        self.page.show_board(board_id)
        self._show_page(self.page)
        self.header.set_active(None)

    def program_build(self, board_id: str) -> None:
        self.open_board(board_id)
        if self.page.ws_build:
            self.page._flash_local(self.page.ws_build)

    def refresh_now(self) -> None:
        self.state.refresh_releases(self.page.board_id if self.stack.currentWidget() is self.page else None)
        self.state.sync()

    def mousePressEvent(self, e):
        if e.button() == Qt.BackButton:
            self.go_home()
            return
        super().mousePressEvent(e)

    def bring_to_front(self) -> None:
        if self.isMinimized():
            self.showNormal()
        self.raise_()
        self.activateWindow()

    def handle_request(self, req: dict) -> None:
        """A later launch: come to the front, and for --program open the program dialog for the
        newest build of the board whose repo the command ran in (see handoff.py)."""
        from .. import handoff

        self.bring_to_front()
        if not req.get("program"):
            return
        if not self.state.can("program"):
            notify(self, "Not allowed", "Programming requires the Programmer role.")
            return
        if self.page.busy() or QApplication.activeModalWidget() is not None:
            notify(self, "Busy", "Another dialog is open.")
            return
        t = handoff.resolve(self.state.boards, req.get("target"), req.get("cwd") or ".", req.get("file"))
        if isinstance(t, str):
            notify(self, "Board not found", t)
            return
        if t.workspace and not self.state.settings.workspaces.get(t.board_id):
            self.state.settings.workspaces[t.board_id] = str(t.workspace)   # "Program your build" from now on
            self.state.settings.save()
        self.open_board(t.board_id)
        if t.file is None:
            notify(self, "No build", f"No build found in {t.workspace}.")
            return
        self.page._flash_local(t.file)

    def _open_file(self) -> None:
        if self.stack.currentWidget() is self.page and not self.page.busy() \
                and QApplication.activeModalWidget() is None:
            self.page._flash_local(None)

    # ------------------------------------------------------------------ drag and drop
    @staticmethod
    def _dropped_file(e) -> Path | None:
        urls = e.mimeData().urls() if e.mimeData().hasUrls() else []
        if len(urls) != 1 or not urls[0].isLocalFile():
            return None
        path = Path(urls[0].toLocalFile())
        return path if path.suffix.lower() in FORMATS else None

    def _drop_target(self, pos) -> BoardCard | None:
        w = self.childAt(pos)
        while w is not None and not isinstance(w, BoardCard):
            w = w.parentWidget()
        return w

    def _highlight(self, card: BoardCard | None) -> None:
        if card is self._drop_card:
            return
        if self._drop_card is not None:
            self._drop_card._animate(0.0)
        self._drop_card = card
        if card is not None:
            card._animate(1.0)

    def _can_drop_here(self, pos) -> bool:
        if self.page.busy() or self._batch_running or QApplication.activeModalWidget() is not None:
            return False
        if not self.state.can("program"):
            return False
        if self.stack.currentWidget() is self.page:
            return True
        return self.stack.currentWidget() is self.home and self._drop_target(pos) is not None

    def dragEnterEvent(self, e):
        if self._dropped_file(e) is not None:
            e.acceptProposedAction()   # keep it: the board under the pointer decides in dragMoveEvent

    def dragMoveEvent(self, e):
        pos = e.position().toPoint()
        on_home = self.stack.currentWidget() is self.home
        self._highlight(self._drop_target(pos) if on_home else None)
        if self._dropped_file(e) is not None and self._can_drop_here(pos):
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragLeaveEvent(self, e):
        self._highlight(None)

    def dropEvent(self, e):
        path, pos = self._dropped_file(e), e.position().toPoint()
        card = self._drop_target(pos) if self.stack.currentWidget() is self.home else None
        self._highlight(None)
        if path is None or not self._can_drop_here(pos):
            return
        e.acceptProposedAction()
        if card is not None:
            self.open_board(card.board.id)
        self.bring_to_front()
        self.page._flash_local(path)

    def open_bootloaders(self) -> None:
        if self.page.busy():
            return
        self._show_page(self.bootloaders)
        self.header.set_active("bootloaders")

    def open_team(self) -> None:
        if self.page.busy() or not self.state.can("admin"):
            return
        self._show_page(self.team)
        self.header.set_active("team")

    def _apply_role(self) -> None:
        """Show only what the signed-in person's role allows."""
        self.header.show_link("team", self.state.can("admin"))
        if self.stack.currentWidget() is self.team and not self.state.can("admin"):
            self.go_home()

    def open_libraries(self) -> None:
        if self.page.busy():
            return
        if not self.state.library_info:
            self.state.refresh_libraries()
        self._show_page(self.libraries)
        self.header.set_active("libraries")

    def open_packages(self) -> None:
        if self.page.busy():
            return
        self._show_page(self.packages)
        self.header.set_active("packages")

    def open_history(self) -> None:
        if self.page.busy():
            return
        self._show_page(self.history)
        self.header.set_active("history")

    def load_package(self, package_id: str) -> None:
        package = self.state.packages.get(package_id)
        if package is None or not self.page.allowed("program"):
            return
        if self.page.busy():
            notify(self, "Busy", "A board is being programmed already.")
            return
        self._batch_running = True
        try:
            BatchFlashDialog(self.state, package, self).exec()
        finally:
            self._batch_running = False

    def plan_package(self) -> None:
        if not self.page.allowed("admin"):
            return
        from ..packages import Package
        from . import terms
        from .dialogs import PackageEditor

        dlg = PackageEditor(Package(id="", name=""), self.state.boards, self.state.releases, self,
                          self.state.local_builds())
        if dlg.exec():
            self.state.packages.upsert(dlg.package)
            self.state.packages_edited(f"Save {terms.set_} {dlg.package.name}")
            self.state.keep_package(dlg.package)

    def open_settings(self) -> None:
        if self.page.busy():
            notify(self, "Busy", "Settings are locked while programming.")
            return
        dlg = SettingsDialog(self.state.settings, self, self.state.adapters)
        if dlg.exec():
            self.state.settings = dlg.apply()
            self.state.team_changed.emit()   # signing in or out can change the role
            self._update_footer()
            if self.page.board_id:
                self.page.reload()
            self.state.refresh_releases()
            self.state.sync()

    def add_board(self) -> None:
        if not self.state.can("admin"):
            return
        dlg = BoardDialog(None, list(self.state.boards), self)
        if dlg.exec() and dlg.result_board:
            self.state.set_boards(self.state.boards + [dlg.result_board])
            self.state.refresh_releases(dlg.result_board.id)

    def edit_board(self, board_id: str) -> None:
        board = self.state.board(board_id)
        if not board or not self.state.can("admin"):
            return
        others = [b for b in self.state.boards if b.id != board_id]
        dlg = BoardDialog(board, others, self, can_remove=True)   # admins only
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

    def export_history(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export programming history", "programming-history.csv", "CSV (*.csv)")
        if path:
            self.state.history.export_csv(path)

    def closeEvent(self, e):
        if self.state.busy():   # a single board or a whole package
            notify(self, "Programming in progress", "A board is being programmed. Finish or cancel it first.")
            e.ignore()
            return
        super().closeEvent(e)
