"""Firmware manager for one board: releases, flashing, history."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QMessageBox,
    QPlainTextEdit, QProgressBar, QPushButton, QSplitter, QTableWidget, QTableWidgetItem,
    QTabWidget, QTextBrowser, QVBoxLayout, QWidget, QFrame,
)

from ..config import BACKENDS, TRANSPORTS
from ..github import Release, version_key
from .state import AppState
from .theme import MUTED, style_pill
from .workers import FlashRun


def _label_of(pairs, key):
    return dict(pairs).get(key, key)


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
        outer.setContentsMargins(24, 16, 24, 16)

        # header -------------------------------------------------------------
        head = QHBoxLayout()
        back = QPushButton("← All boards")
        back.clicked.connect(self._go_back)
        head.addWidget(back)
        head.addSpacing(12)
        tbox = QVBoxLayout()
        self.title = QLabel()
        self.title.setObjectName("h1")
        self.subtitle = QLabel()
        self.subtitle.setObjectName("muted")
        self.subtitle.setTextFormat(Qt.RichText)
        self.subtitle.setOpenExternalLinks(True)
        tbox.addWidget(self.title)
        tbox.addWidget(self.subtitle)
        head.addLayout(tbox)
        head.addStretch()
        self.refresh_btn = QPushButton("Refresh releases")
        self.refresh_btn.clicked.connect(lambda: self.board_id and self.state.refresh_releases(self.board_id))
        head.addWidget(self.refresh_btn)
        edit = QPushButton("Edit board…")
        edit.clicked.connect(lambda: self.board_id and self.edit_board.emit(self.board_id))
        head.addWidget(edit)
        outer.addLayout(head)

        # current firmware panel --------------------------------------------
        cur = QFrame()
        cur.setObjectName("panel")
        cl = QHBoxLayout(cur)
        cl.setContentsMargins(16, 12, 16, 12)
        self.pill = QLabel()
        cl.addWidget(self.pill, 0, Qt.AlignVCenter)
        cl.addSpacing(10)
        self.current_lbl = QLabel()
        self.current_lbl.setTextFormat(Qt.RichText)
        cl.addWidget(self.current_lbl, 1)
        self.link_lbl = QLabel()
        self.link_lbl.setObjectName("muted")
        self.link_lbl.setTextFormat(Qt.RichText)
        cl.addWidget(self.link_lbl)
        change = QPushButton("Connection…")
        change.clicked.connect(self.open_settings)
        cl.addWidget(change)
        outer.addWidget(cur)

        # tabs -----------------------------------------------------------------
        self.tabs = QTabWidget()
        outer.addWidget(self.tabs, 1)

        rel = QWidget()
        rl = QVBoxLayout(rel)
        split = QSplitter(Qt.Horizontal)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Version", "Published", "File", ""])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for c in (1, 2, 3):
            self.table.horizontalHeader().setSectionResizeMode(c, QHeaderView.ResizeToContents)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.table.doubleClicked.connect(lambda _i: self._flash_selected())
        split.addWidget(self.table)
        self.notes = QTextBrowser()
        self.notes.setOpenExternalLinks(True)
        split.addWidget(self.notes)
        split.setSizes([520, 380])
        rl.addWidget(split, 1)
        self.empty_lbl = QLabel()
        self.empty_lbl.setObjectName("muted")
        self.empty_lbl.setWordWrap(True)
        rl.addWidget(self.empty_lbl)
        self.tabs.addTab(rel, "Releases")

        self.hist = QTableWidget(0, 7)
        self.hist.setHorizontalHeaderLabels(["When", "Version", "Result", "Via", "By", "SHA-256", "Message"])
        self.hist.horizontalHeader().setSectionResizeMode(6, QHeaderView.Stretch)
        self.hist.verticalHeader().hide()
        self.hist.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tabs.addTab(self.hist, "Flash history")

        # flash bar ------------------------------------------------------------
        bar = QHBoxLayout()
        self.flash_btn = QPushButton("Flash selected release")
        self.flash_btn.setObjectName("primary")
        self.flash_btn.clicked.connect(self._flash_selected)
        bar.addWidget(self.flash_btn)
        self.local_btn = QPushButton("Flash local file…")
        self.local_btn.clicked.connect(self._flash_local)
        bar.addWidget(self.local_btn)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setObjectName("danger")
        self.cancel_btn.clicked.connect(self._cancel)
        self.cancel_btn.hide()
        bar.addWidget(self.cancel_btn)
        self.progress = QProgressBar()
        self.progress.setFormat("%p%")
        bar.addWidget(self.progress, 1)
        self.phase_lbl = QLabel("Idle")
        self.phase_lbl.setMinimumWidth(110)
        bar.addWidget(self.phase_lbl)
        outer.addLayout(bar)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)
        self.log.setFixedHeight(150)
        self.log.setStyleSheet("font-family: Consolas, 'Courier New', monospace; font-size: 9pt;")
        outer.addWidget(self.log)

        state.releases_changed.connect(self._maybe_reload)
        state.history_changed.connect(self._maybe_reload)
        state.boards_changed.connect(lambda: self.board_id and self.show_board(self.board_id))

    # ------------------------------------------------------------------ data
    @property
    def board(self):
        return self.state.board(self.board_id) if self.board_id else None

    def show_board(self, board_id: str) -> None:
        if self.run is None:
            self.log.clear()
            self.progress.setValue(0)
            self.phase_lbl.setText("Idle")
        self.board_id = board_id
        b = self.board
        if b is None:
            self.back.emit()
            return
        self.title.setText(b.name)
        self.subtitle.setText(
            f"{b.description} · <a style='color:{MUTED}' href='https://github.com/{b.repo}'>{b.repo}</a>"
            + (f" · {b.mcu}" if b.mcu else "")
        )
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
        cur = self.state.history.current(b.id)
        if cur:
            text = (f"<span style='font-size:13pt'>On car: <b>{cur.tag}</b></span>"
                    f"<br><span style='color:{MUTED}'>flashed {cur.finished_at.astimezone():%d %b %Y %H:%M}"
                    f" by {cur.user or '?'} via {cur.transport.upper()}</span>")
        else:
            text = ("<span style='font-size:13pt'>On car: <b>unknown</b></span>"
                    f"<br><span style='color:{MUTED}'>not flashed with this tool on this PC yet</span>")
        wanted, ok = self.state.suite_match(b.id)
        if wanted:
            text += f"<br>Active suite wants <b>{wanted}</b> {'✓' if ok else '✗'}"
        style_pill(self.pill, st.label, st.color)
        self.current_lbl.setText(text)

        if s.transport == "can":
            link = (f"{_label_of(TRANSPORTS, 'can')} · {s.can_device} ch{s.can_channel} · "
                    f"{s.can_bitrate // 1000} kbit/s · tx 0x{b.can.tx_id:X} / rx 0x{b.can.rx_id:X}")
        elif s.transport == "usb":
            link = _label_of(TRANSPORTS, "usb")
        elif s.transport == "net":
            link = f"TCP/IP {s.net_address}:{s.net_port}"
        else:
            link = f"Serial {s.serial_port} @ {s.serial_baud}"
        self.link_lbl.setText(f"{link}<br>Backend: {_label_of(BACKENDS, s.backend)}")

        self._fill_releases()
        self._fill_history()
        self._update_buttons()

    def _fill_releases(self) -> None:
        b = self.board
        releases = self.state.releases.get(b.id) or []
        cur = self.state.history.current(b.id)
        wanted, _ = self.state.suite_match(b.id)
        from ..status import latest_release

        latest = latest_release(releases)
        selected_tag = self._selected_release().tag if self._selected_release() else None
        self.table.setRowCount(0)
        for r in releases:
            row = self.table.rowCount()
            self.table.insertRow(row)
            asset = r.pick_asset(b.asset)
            tags = []
            if cur and cur.tag == r.tag:
                tags.append("● on car")
            if latest and latest.tag == r.tag:
                tags.append("latest")
            if r.prerelease:
                tags.append("pre-release")
            if wanted == r.tag:
                tags.append("suite")
            name = r.tag if r.name in ("", r.tag) else f"{r.tag}  —  {r.name}"
            items = [
                QTableWidgetItem(name),
                QTableWidgetItem(r.published_at.astimezone().strftime("%d %b %Y") if r.published_at else ""),
                QTableWidgetItem(asset.name if asset else "no flashable file"),
                QTableWidgetItem("  ".join(tags)),
            ]
            items[0].setData(Qt.UserRole, r.tag)
            if not asset:
                for it in items:
                    it.setForeground(QColor("#64748b"))
                    it.setToolTip("This release has no .srec/.zip asset, so it can't be flashed.")
            for c, it in enumerate(items):
                self.table.setItem(row, c, it)
            if r.tag == selected_tag:
                self.table.selectRow(row)

        if b.id in self.state.loading:
            self.empty_lbl.setText("Checking GitHub for releases…")
        elif b.id in self.state.release_errors:
            self.empty_lbl.setText("Could not load releases: " + self.state.release_errors[b.id])
        elif not releases:
            self.empty_lbl.setText(
                f"{b.repo} has no releases yet. Push a version tag so CI publishes one, "
                "or use “Flash local file…”."
            )
        else:
            self.empty_lbl.setText("")
        self.empty_lbl.setVisible(bool(self.empty_lbl.text()))
        if self.table.currentRow() < 0 and releases:
            default = latest.tag if latest else releases[0].tag
            self.table.selectRow(next(i for i, r in enumerate(releases) if r.tag == default))
        self._selection_changed()

    def _fill_history(self) -> None:
        recs = self.state.history.for_board(self.board_id)
        self.hist.setRowCount(len(recs))
        for i, r in enumerate(recs):
            vals = [
                r.finished_at.astimezone().strftime("%d %b %Y %H:%M"), r.tag,
                "OK" if r.success else "FAILED", f"{r.transport}/{r.backend}",
                f"{r.user}@{r.host}", r.sha256[:12], r.message,
            ]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if c == 2:
                    it.setForeground(Qt.green if r.success else Qt.red)
                if c == 5:
                    it.setToolTip(r.sha256)
                self.hist.setItem(i, c, it)
        self.hist.resizeColumnsToContents()
        self.tabs.setTabText(1, f"Flash history ({len(recs)})")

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
        r = self._selected_release()
        if r:
            assets = "".join(f"<li>{a.name} ({a.size // 1024} KiB)</li>" for a in r.assets)
            self.notes.setMarkdown(
                f"### {r.name or r.tag}\n\n{r.body or '_No release notes._'}\n\n"
                f"[Open on GitHub]({r.html_url})"
            )
            self.notes.append(f"<p style='color:{MUTED}'>Assets:</p><ul>{assets or '<li>none</li>'}</ul>")
        else:
            self.notes.clear()
        self._update_buttons()

    def _update_buttons(self) -> None:
        busy = self.run is not None
        r = self._selected_release()
        b = self.board
        self.flash_btn.setEnabled(not busy and bool(r and b and r.pick_asset(b.asset)))
        if r:
            self.flash_btn.setText(f"Flash {r.tag}")
        else:
            self.flash_btn.setText("Flash selected release")
        self.local_btn.setEnabled(not busy)
        self.refresh_btn.setEnabled(not busy)
        self.cancel_btn.setVisible(busy)

    # ------------------------------------------------------------------ flash
    def _confirm(self, what: str, release: Release | None) -> bool:
        b = self.board
        s = self.state.settings
        cur = self.state.history.current(b.id)
        lines = [f"Flash <b>{what}</b> to <b>{b.name}</b>?"]
        if cur:
            lines.append(f"Currently on car: {cur.tag}")
            if release and not cur.tag.startswith("local:") and version_key(release.tag) < version_key(cur.tag):
                lines.append("<span style='color:#f2994a'><b>This is a downgrade.</b></span>")
        if release and release.prerelease:
            lines.append("<span style='color:#f2994a'>This is a pre-release.</span>")
        lines.append(f"Via {_label_of(BACKENDS, s.backend)} over {_label_of(TRANSPORTS, s.transport)}.")
        if s.backend != "simulated":
            lines.append("Make sure the car is safe (tractive system off) and LV power stays on.")
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle("Confirm flash")
        box.setTextFormat(Qt.RichText)
        box.setText("<br>".join(lines))
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.Cancel)
        box.setDefaultButton(QMessageBox.Cancel)
        return box.exec() == QMessageBox.Yes

    def _link_ok(self) -> bool:
        b, t = self.board, self.state.settings.transport
        if self.state.settings.backend == "simulated" or b.supports(t):
            return True
        QMessageBox.warning(
            self, "Not supported",
            f"{b.name} can't be flashed over {_label_of(TRANSPORTS, t)}. It supports: "
            + ", ".join(_label_of(TRANSPORTS, x) for x in b.links) + ". Change it under Connection.")
        return False

    def _flash_selected(self) -> None:
        r = self._selected_release()
        b = self.board
        if not r or not b or self.run or not self._link_ok():
            return
        asset = r.pick_asset(b.asset)
        if not asset:
            QMessageBox.warning(self, "No firmware file", f"{r.tag} has no .srec or .zip asset to flash.")
            return
        if self._confirm(r.tag, r):
            self._start(FlashRun(b, self.state.settings, self.state.history, release=r, asset=asset))

    def _flash_local(self) -> None:
        b = self.board
        if not b or self.run or not self._link_ok():
            return
        path, _ = QFileDialog.getOpenFileName(
            self, f"Firmware for {b.name}", "", "S-record (*.srec *.s19 *.s37 *.mot);;All files (*)"
        )
        if path and self._confirm(Path(path).name, None):
            self._start(FlashRun(b, self.state.settings, self.state.history, local_file=Path(path)))

    def _start(self, run: FlashRun) -> None:
        self.run = run
        self.log.clear()
        self.progress.setValue(0)
        run.signals.log.connect(self.log.appendPlainText)
        run.signals.progress.connect(self._on_progress)
        run.signals.finished.connect(self._on_finished)
        run.setAutoDelete(False)
        self._update_buttons()
        self.state.pool.start(run)

    def _on_progress(self, phase: str, pct: int) -> None:
        self.phase_lbl.setText(phase)
        self.progress.setValue(pct)

    def _on_finished(self, ok: bool, msg: str) -> None:
        board_id = self.run.board.id if self.run else self.board_id
        self.run = None
        self.phase_lbl.setText("Done" if ok else "Failed")
        if not ok:
            self.progress.setValue(0)
        self._update_buttons()
        self.state.history_changed.emit(board_id)
        self.state.message.emit(msg)
        self.state.sync()  # share the result with the team
        if ok:
            QMessageBox.information(self, "Flash complete", msg)
        else:
            QMessageBox.critical(self, "Flash failed", msg + "\n\nSee the log for details. The board "
                                 "stays in its bootloader, so you can retry straight away.")

    def _cancel(self) -> None:
        if self.run:
            self.run.cancel()
            self.log.appendPlainText("Cancelling…")

    def _go_back(self) -> None:
        if self.run:
            QMessageBox.information(self, "Flash in progress", "Wait for the flash to finish or cancel it first.")
            return
        self.back.emit()

    def busy(self) -> bool:
        return self.run is not None
