"""Board page: the board, what is on it, one flash button, and its versions and history."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLabel, QPlainTextEdit,
    QProgressBar, QPushButton, QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..config import KNOWN_CAN_DEVICES, TRANSPORTS
from ..github import Release, version_key
from ..localbuild import display_tag, flashed_locally_note, git_info
from ..status import latest_release
from . import terms, theme
from .home import ago, paint_board_art
from .state import AppState
from .sheet import SafetyBox, Sheet, notify
from .workers import FlashRun


def _label_of(pairs, key):
    return dict(pairs).get(key, key)


def _first_line(text: str) -> str:
    for line in (text or "").splitlines():
        line = line.strip().lstrip("#*-• ").strip()
        if line:
            return line if len(line) < 90 else line[:87] + "…"
    return ""


class BoardArt(QWidget):
    """The board render (or stand-in), borderless."""

    def __init__(self, board, w: int = 280, h: int = 190):
        super().__init__()
        self.board = board
        self.setFixedSize(w, h)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        paint_board_art(p, QRectF(self.rect()), self.board)
        p.end()


class BoardPage(QWidget):
    back = Signal()
    edit_board = Signal(str)
    open_settings = Signal()

    def __init__(self, state: AppState):
        super().__init__()
        self.state = state
        self.board_id: str | None = None
        self.run: FlashRun | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(64, 18, 64, 20)
        outer.setSpacing(0)

        # top row -------------------------------------------------------------
        top = QHBoxLayout()
        back = QPushButton("‹  All boards")
        back.setObjectName("link")
        back.clicked.connect(self._go_back)
        top.addWidget(back)
        top.addStretch()
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.setObjectName("link")
        self.refresh_btn.clicked.connect(lambda: self.board_id and self.state.refresh_releases(self.board_id))
        top.addWidget(self.refresh_btn)
        code = QPushButton("Open code")
        code.setObjectName("link")
        code.setToolTip("Opens the board's firmware in VS Code. The first time, it clones the repo and installs the tools.")
        code.clicked.connect(self._open_code)
        top.addWidget(code)
        edit = QPushButton("Edit board")
        edit.setObjectName("link")
        edit.clicked.connect(lambda: self.board_id and self.edit_board.emit(self.board_id))
        top.addWidget(edit)
        outer.addLayout(top)
        outer.addSpacing(22)

        # hero ------------------------------------------------------------------
        self.hero_box = QFrame()
        self.hero_box.setObjectName("panel")
        hero = QHBoxLayout(self.hero_box)
        hero.setContentsMargins(24, 22, 28, 22)
        hero.setSpacing(30)
        self.art_holder = QVBoxLayout()
        hero.addLayout(self.art_holder)
        info = QVBoxLayout()
        info.setSpacing(8)
        self.title = QLabel()
        self.title.setObjectName("hero")
        info.addWidget(self.title)
        self.pill = QLabel()
        self.current_lbl = QLabel()
        self.current_lbl.setTextFormat(Qt.RichText)
        meta = QHBoxLayout()
        meta.setSpacing(18)
        meta.addWidget(self.pill)
        meta.addWidget(self.current_lbl)
        meta.addStretch()
        info.addLayout(meta)
        self.subtitle = QLabel()
        self.subtitle.setObjectName("soft")
        self.subtitle.setTextFormat(Qt.RichText)
        self.subtitle.setOpenExternalLinks(True)
        self.subtitle.setWordWrap(True)
        info.addWidget(self.subtitle)
        info.addSpacing(14)

        buttons = QHBoxLayout()
        buttons.setSpacing(12)
        self.flash_btn = QPushButton()
        self.flash_btn.setObjectName("primary")
        self.flash_btn.setMinimumWidth(170)
        self.flash_btn.setCursor(Qt.PointingHandCursor)
        self.flash_btn.clicked.connect(self._flash_selected)
        buttons.addWidget(self.flash_btn)
        self.local_btn = QPushButton("Flash a local build")
        self.local_btn.setCursor(Qt.PointingHandCursor)
        self.local_btn.clicked.connect(self._flash_local)
        buttons.addWidget(self.local_btn)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self._cancel)
        self.cancel_btn.hide()
        buttons.addWidget(self.cancel_btn)
        buttons.addStretch()
        info.addLayout(buttons)
        info.addSpacing(10)

        self.link_btn = QPushButton()
        self.link_btn.setObjectName("link")
        self.link_btn.setStyleSheet("padding-left:0; text-align:left;")
        self.link_btn.setCursor(Qt.PointingHandCursor)
        self.link_btn.setToolTip("Change how the PC connects to the car")
        self.link_btn.clicked.connect(self.open_settings)
        info.addWidget(self.link_btn, 0, Qt.AlignLeft)

        # progress (only while flashing)
        self.flash_box = QWidget()
        fb = QVBoxLayout(self.flash_box)
        fb.setContentsMargins(0, 10, 0, 0)
        fb.setSpacing(6)
        prow = QHBoxLayout()
        self.phase_lbl = QLabel("Idle")
        self.phase_lbl.setObjectName("soft")
        prow.addWidget(self.phase_lbl)
        prow.addStretch()
        self.log_btn = QPushButton("Show log")
        self.log_btn.setObjectName("link")
        self.log_btn.clicked.connect(self._toggle_log)
        prow.addWidget(self.log_btn)
        fb.addLayout(prow)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(4)
        fb.addWidget(self.progress)
        self.flash_box.hide()
        info.addWidget(self.flash_box)
        hero.addLayout(info, 1)
        outer.addWidget(self.hero_box)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)
        self.log.setFixedHeight(150)
        self.log.setStyleSheet("font-family: Consolas, 'Cascadia Mono', monospace; font-size: 9pt;")
        self.log.hide()
        outer.addSpacing(10)
        outer.addWidget(self.log)
        outer.addSpacing(20)

        # versions / history --------------------------------------------------
        self.list_box = QFrame()
        self.list_box.setObjectName("panel")
        box = QVBoxLayout(self.list_box)
        box.setContentsMargins(22, 12, 22, 12)
        tabs = QHBoxLayout()
        self.tab_versions = QPushButton("Versions")
        self.tab_history = QPushButton("History")
        for i, b in enumerate((self.tab_versions, self.tab_history)):
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _c=False, i=i: self._show_tab(i))
            tabs.addWidget(b)
        tabs.addStretch()
        box.addLayout(tabs)
        box.addSpacing(4)

        self.pages = QStackedWidget()
        rel = QWidget()
        rl = QVBoxLayout(rel)
        rl.setContentsMargins(0, 0, 0, 0)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["", "", "", ""])
        self.table.horizontalHeader().hide()
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.Stretch)
        hh.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setFocusPolicy(Qt.NoFocus)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.table.doubleClicked.connect(lambda _i: self._flash_selected())
        rl.addWidget(self.table)
        self.empty_lbl = QLabel()
        self.empty_lbl.setObjectName("muted")
        self.empty_lbl.setWordWrap(True)
        rl.addWidget(self.empty_lbl)
        self.pages.addWidget(rel)

        self.hist = QTableWidget(0, 6)
        self.hist.setHorizontalHeaderLabels(["When", "Version", "Result", "Via", "By", "Message"])
        self.hist.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)
        self.hist.verticalHeader().hide()
        self.hist.setShowGrid(False)
        self.hist.setFocusPolicy(Qt.NoFocus)
        self.hist.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.hist.setSelectionMode(QAbstractItemView.NoSelection)
        self.pages.addWidget(self.hist)
        box.addWidget(self.pages, 1)
        outer.addWidget(self.list_box, 1)
        self._show_tab(0)

        state.releases_changed.connect(self._maybe_reload)
        state.history_changed.connect(self._maybe_reload)
        state.boards_changed.connect(lambda: self.board_id and self.show_board(self.board_id))

    # ------------------------------------------------------------------ layout
    def _show_tab(self, i: int) -> None:
        self.pages.setCurrentIndex(i)
        for j, b in enumerate((self.tab_versions, self.tab_history)):
            b.setObjectName("tabOn" if i == j else "tabOff")
            b.style().unpolish(b)
            b.style().polish(b)

    def _toggle_log(self) -> None:
        self.log.setVisible(not self.log.isVisible())
        self.log_btn.setText("Hide log" if self.log.isVisible() else "Show log")

    # ------------------------------------------------------------------ data
    @property
    def board(self):
        return self.state.board(self.board_id) if self.board_id else None

    def show_board(self, board_id: str) -> None:
        if self.run is None:
            self.log.clear()
            self.log.hide()
            self.log_btn.setText("Show log")
            self.progress.setValue(0)
            self.phase_lbl.setText("Idle")
            self.flash_box.hide()
        self.board_id = board_id
        b = self.board
        if b is None:
            self.back.emit()
            return
        while self.art_holder.count():
            w = self.art_holder.takeAt(0).widget()
            if w:
                w.deleteLater()
        self.art_holder.addWidget(BoardArt(b), 0, Qt.AlignVCenter)
        self.art_holder.addStretch()
        self.title.setText(b.name)
        bits = [b.description] if b.description else []
        bits.append(f"<a style='color:{theme.P.muted}; text-decoration:none' "
                    f"href='https://github.com/{b.repo}'>{b.repo}</a>")
        if b.mcu:
            bits.append(b.mcu)
        self.subtitle.setText("  ·  ".join(bits))
        if b.id not in self.state.releases and b.id not in self.state.loading:
            self.state.refresh_releases(b.id)
        self.reload()

    def _maybe_reload(self, board_id: str) -> None:
        if board_id == self.board_id:
            self.reload()

    def reload(self) -> None:
        b = self.board
        if not b:
            return
        s = self.state.settings
        st = self.state.status(b.id)
        cur = self.state.current(b.id)   # a tagged local build reads as its release
        P = theme.P
        bg, fg = theme.chip_colors(st.state.value)
        build = self.state.local_build(b.id)
        self.pill.setText("Local build (modified)" if st.state.value == "local" and build and build.dirty
                          else st.label)
        self.pill.setStyleSheet(f"QLabel {{ background:{bg}; color:{fg}; border:1px solid transparent; "
                                "border-radius:3px; padding:0 11px; font-size:9pt; font-weight:600; }")
        self.pill.setFixedHeight(24)
        rep = self.state.reported.get(b.id)
        presence = self.state.presence(b.id)
        if rep:
            text = (f"<span style='color:{theme.GOOD}'>●</span>&nbsp;<span style='color:{P.fg}; font-weight:600'>"
                    f"{rep.version}</span><span style='color:{P.muted}'>&nbsp;&nbsp;running now"
                    + (f" · build {rep.commit}" + (" (uncommitted changes)" if rep.dirty else "") if rep.commit else "")
                    + "</span>")
            if self.state.off_tool(b.id):
                text += (f"<span style='color:{theme.BAD}'> · not what the records say"
                         f"{f' ({display_tag(cur.tag, cur.build)})' if cur else ''}</span>")
        elif cur:
            # the pill already says local build / modified, so here just the commit and branch
            shown = (f"{build.short}" + (f"</span><span style='color:{P.muted}'> from {build.branch}" if build.branch else "")
                     if cur.tag.startswith("local:") and build and build.commit else display_tag(cur.tag, cur.build))
            text = (("<span style='color:%s'>○</span>&nbsp;" % P.muted if presence == "offline" else "")
                    + f"<span style='color:{P.fg}; font-weight:600'>{shown}</span>"
                    f"<span style='color:{P.muted}'>&nbsp;&nbsp;on the car · flashed {ago(cur.finished_at)}"
                    f" by {cur.user or '?'}{flashed_locally_note(cur.tag, cur.build)}</span>")
        else:
            text = f"<span style='color:{P.muted}'>No flash recorded yet</span>"
        wanted, ok = self.state.suite_match(b.id)
        if wanted and not ok:
            name = self.state.suites.active.name
            text += f"<span style='color:{P.muted}'> · {name} {terms.set_}: {wanted}</span>"
        self.current_lbl.setText(text)

        if s.transport == "can":
            slot = f" · 0x{b.can.tx_id:X} / 0x{b.can.rx_id:X}"
            dev = dict(KNOWN_CAN_DEVICES).get(s.can_device, s.can_device).split(" (")[0]
            rate = f"{s.can_bitrate / 1e6:g} Mbit/s" if s.can_bitrate >= 1_000_000 else f"{s.can_bitrate // 1000} kbit/s"
            link = f"CAN · {dev} · {rate}{slot}"
        elif s.transport == "usb":
            link = "USB"
        elif s.transport == "net":
            link = f"OTA · Wi-Fi · {s.net_address}:{s.net_port}"
        else:
            link = f"Serial {s.serial_port} @ {s.serial_baud}"
        backend = " · simulator" if s.backend == "simulated" else ""
        self.link_btn.setText(f"{link}{backend}  ·  Change")

        self._fill_releases()
        self._fill_history()
        self._update_buttons()

    def _fill_releases(self) -> None:
        b = self.board
        releases = self.state.releases.get(b.id) or []
        cur = self.state.history.current(b.id)
        wanted, _ = self.state.suite_match(b.id)
        latest = latest_release(releases)
        sel = self._selected_release()
        selected_tag = sel.tag if sel else None
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        for r in releases:
            row = self.table.rowCount()
            self.table.insertRow(row)
            asset = r.pick_asset(b.asset)
            tags = []
            if cur and cur.tag == r.tag:
                tags.append("On car")
            if latest and latest.tag == r.tag:
                tags.append("Latest")
            if r.prerelease:
                tags.append("Pre-release")
            if wanted == r.tag:
                tags.append(f"In {terms.set_}")
            if not asset:
                tags.append("No file")
            title = r.tag if r.name in ("", r.tag) else f"{r.tag}   {r.name}"
            items = [
                QTableWidgetItem(title),
                QTableWidgetItem(r.published_at.astimezone().strftime("%d %b %Y") if r.published_at else ""),
                QTableWidgetItem(_first_line(r.body)),
                QTableWidgetItem("  ·  ".join(tags)),
            ]
            items[0].setData(Qt.UserRole, r.tag)
            f = items[0].font()
            f.setBold(True)
            items[0].setFont(f)
            for it in items[1:]:
                it.setForeground(QColor(theme.P.muted))
            items[3].setForeground(QColor(theme.accent_text()))
            tip = (r.body or "No release notes.") + "\n\nFiles: " + (", ".join(a.name for a in r.assets) or "none")
            for it in items:
                it.setToolTip(tip)
            if not asset:
                for it in items:
                    it.setForeground(QColor(theme.P.line))
            for c, it in enumerate(items):
                self.table.setItem(row, c, it)
        self.table.blockSignals(False)

        if b.id in self.state.loading:
            self.empty_lbl.setText("Checking GitHub…")
        elif b.id in self.state.release_errors:
            self.empty_lbl.setText("Couldn't load versions: " + self.state.release_errors[b.id])
        elif not releases:
            self.empty_lbl.setText(f"{b.repo} hasn't published any releases yet. "
                                   "You can still flash a file.")
        else:
            self.empty_lbl.setText("")
        self.empty_lbl.setVisible(bool(self.empty_lbl.text()))

        if releases:
            want = selected_tag or (latest.tag if latest else releases[0].tag)
            idx = next((i for i, r in enumerate(releases) if r.tag == want), 0)
            self.table.selectRow(idx)
        self._selection_changed()

    def _fill_history(self) -> None:
        recs = self.state.history.for_board(self.board_id)
        self.hist.setRowCount(len(recs))
        for i, r in enumerate(recs):
            vals = [
                r.finished_at.astimezone().strftime("%d %b %Y  %H:%M"), display_tag(r.tag, r.build),
                "Verified" if r.success else "Failed", dict(TRANSPORTS).get(r.transport, r.transport),
                f"{r.user} on {r.host}", r.message,
            ]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if c == 2:
                    it.setForeground(QColor(theme.GOOD if r.success else theme.BAD))
                elif c != 1:
                    it.setForeground(QColor(theme.P.muted))
                if c == 1:
                    it.setToolTip(f"SHA-256 {r.sha256}")
                self.hist.setItem(i, c, it)
        self.hist.resizeColumnsToContents()
        self.tab_history.setText("History")

    def _selected_release(self) -> Release | None:
        row = self.table.currentRow()
        if row < 0 or not self.board_id:
            return None
        item = self.table.item(row, 0)
        if not item:
            return None
        tag = item.data(Qt.UserRole)
        return next((r for r in self.state.releases.get(self.board_id) or [] if r.tag == tag), None)

    def _selection_changed(self) -> None:
        self._update_buttons()

    def _update_buttons(self) -> None:
        busy = self.run is not None
        r = self._selected_release()
        b = self.board
        cur = self.state.history.current(b.id) if b else None
        self.flash_btn.setEnabled(not busy and bool(r and b and r.pick_asset(b.asset)))
        if busy:
            self.flash_btn.setText("Flashing…")
        elif r and cur and cur.tag == r.tag:
            self.flash_btn.setText(f"Reflash {r.tag}")
        elif r:
            self.flash_btn.setText(f"Flash {r.tag}")
        else:
            self.flash_btn.setText("Flash")
        self.local_btn.setEnabled(not busy)
        self.refresh_btn.setEnabled(not busy)
        self.cancel_btn.setVisible(busy)
        self.local_btn.setVisible(not busy)

    def _open_code(self) -> None:
        from .devenv_sheet import open_dev_environment

        if self.board:
            open_dev_environment(self.board, self.state.settings, self)

    # ------------------------------------------------------------------ flash
    def _link_text(self) -> str:
        s, b = self.state.settings, self.board
        if s.backend == "simulated":
            return "Simulator (no hardware)"
        if s.transport == "can":
            dev = dict(KNOWN_CAN_DEVICES).get(s.can_device, s.can_device).split(" (")[0]
            return f"CAN · {dev} · 0x{b.can.tx_id:X} / 0x{b.can.rx_id:X}"
        return {"usb": "USB", "net": f"OTA · {s.net_address}:{s.net_port}"}.get(
            s.transport, f"Serial {s.serial_port}")

    def _confirm(self, what: str, release: Release | None) -> bool:
        b = self.board
        cur = self.state.history.current(b.id)
        sheet = Sheet(f"Flash {what} to {b.name}?", parent=self, width=540)
        warn = ""
        if cur and release and not cur.tag.startswith("local:") and version_key(release.tag) < version_key(cur.tag):
            warn = f"This is a downgrade from {cur.tag}."
        elif release and release.prerelease:
            warn = "This is a pre-release."
        if warn:
            w = QLabel(warn)
            w.setStyleSheet(f"color:{theme.BAD}; font-weight:600;")
            sheet.add(w)
        sheet.add(SafetyBox(width=540 - 56))
        sheet.button("Cancel", sheet.reject)
        sheet.button(f"Flash {what}" if len(what) < 18 else "Flash", sheet.accept, primary=True)
        return sheet.exec() == QDialog.Accepted

    def _link_ok(self) -> bool:
        b, t = self.board, self.state.settings.transport
        if self.state.settings.backend == "simulated" or b.supports(t):
            return True
        notify(self, f"{b.name} can't use {_label_of(TRANSPORTS, t).split(' (')[0]}",
               "It can be flashed over " + ", ".join(_label_of(TRANSPORTS, x).split(" (")[0] for x in b.links)
               + ". Change the link in Settings.")
        return False

    def _flash_selected(self) -> None:
        r = self._selected_release()
        b = self.board
        if not r or not b or self.run or not self._link_ok():
            return
        asset = r.pick_asset(b.asset)
        if not asset:
            notify(self, "No firmware file", f"{r.tag} has no .srec or .zip file attached to flash.")
            return
        if self._confirm(r.tag, r):
            self._start(FlashRun(b, self.state.settings, self.state.history, release=r, asset=asset))

    def _flash_local(self) -> None:
        b = self.board
        if not b or self.run or not self._link_ok():
            return
        path, _ = QFileDialog.getOpenFileName(
            self, f"Build for {b.name}", self.state.settings.workspaces.get(b.id, ""),
            "S-record (*.srec *.s19 *.s37 *.mot);;All files (*)"
        )
        if not path:
            return
        build = git_info(Path(path))   # commit, branch and modified state of the repo it was built in
        name = build.describe() if build else Path(path).name
        if self._confirm(name, None):
            self._start(FlashRun(b, self.state.settings, self.state.history, local_file=Path(path), build=build))

    def _start(self, run: FlashRun) -> None:
        self.run = run
        self.log.clear()
        self.progress.setValue(0)
        self.phase_lbl.setText("Starting…")
        self.flash_box.show()
        run.signals.log.connect(self.log.appendPlainText)
        run.signals.progress.connect(self._on_progress)
        run.signals.finished.connect(self._on_finished)
        run.setAutoDelete(False)
        self._update_buttons()
        self.state.pool.start(run)

    def _on_progress(self, phase: str, pct: int) -> None:
        self.phase_lbl.setText(f"{phase}  {pct}%")
        self.progress.setValue(pct)

    def _on_finished(self, ok: bool, msg: str) -> None:
        board_id = self.run.board.id if self.run else self.board_id
        self.run = None
        self.phase_lbl.setText("Done" if ok else "Failed")
        if not ok:
            self.progress.setValue(0)
            self.log.show()
            self.log_btn.setText("Hide log")
        self._update_buttons()
        self.state.history_changed.emit(board_id)
        self.state.message.emit(msg)
        self.state.sync()  # share the result with the team
        if ok:
            notify(self, "Flash complete", msg, "ok")
        else:
            notify(self, "Flash failed", msg + "\n\nThe log has the details. The board stays in its "
                   "bootloader, so you can try again straight away.", "error")

    def _cancel(self) -> None:
        if self.run:
            self.run.cancel()
            self.log.appendPlainText("Cancelling…")

    def _go_back(self) -> None:
        if self.run:
            notify(self, "Flash in progress", "Wait for the flash to finish, or cancel it first.")
            return
        self.back.emit()

    def restyle(self) -> None:
        if self.board_id:
            self.show_board(self.board_id)

    def busy(self) -> bool:
        return self.run is not None
