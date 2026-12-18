"""Settings, board editor, firmware package and history dialogs.

Firmware packages are stored as "suites" in code and in the shared state repo."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
    QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget, QHeaderView,
)

from ..config import (
    BACKENDS, CAN_ID_LAST, CAN_NODE_COUNT, KNOWN_CAN_DEVICES, TRANSPORTS, Board, CanIds, Settings, can_pair_for_node,
    images_dir, node_of, user_data_dir, validate_boards,
)
from ..suites import IGNORE, Suite
from . import terms

BITRATES = [1_000_000, 500_000, 250_000, 125_000]


def _combo(pairs, current) -> QComboBox:
    c = QComboBox()
    for key, label in pairs:
        c.addItem(label, key)
    i = c.findData(current)
    c.setCurrentIndex(max(0, i))
    return c


class HexSpin(QSpinBox):
    def __init__(self, maximum=0x1FFFFFFF):
        super().__init__()
        self.setRange(0, maximum)
        self.setDisplayIntegerBase(16)
        self.setPrefix("0x")


# --------------------------------------------------------------------------- settings


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumWidth(520)
        self.s = settings
        lay = QVBoxLayout(self)

        conn = QGroupBox("Connection to the car")
        f = QFormLayout(conn)
        self.transport = _combo(TRANSPORTS, settings.transport)
        f.addRow("Link", self.transport)
        self.can_device = QComboBox()
        self.can_device.setEditable(True)
        for key, label in KNOWN_CAN_DEVICES:
            self.can_device.addItem(f"{key}  ({label})", key)
        idx = self.can_device.findData(settings.can_device)
        if idx >= 0:
            self.can_device.setCurrentIndex(idx)
        else:
            self.can_device.setEditText(settings.can_device)
        self.can_device.setToolTip("Any CAN adapter LibOpenBLT supports. Type a custom device name if yours "
                                   "is not listed (on Linux: a SocketCAN interface such as can0).")
        f.addRow("CAN adapter", self.can_device)
        self.can_channel = QSpinBox()
        self.can_channel.setRange(0, 15)
        self.can_channel.setValue(settings.can_channel)
        f.addRow("CAN channel", self.can_channel)
        self.can_bitrate = QComboBox()
        for b in BITRATES:
            self.can_bitrate.addItem(f"{b // 1000} kbit/s", b)
        self.can_bitrate.setCurrentIndex(max(0, self.can_bitrate.findData(settings.can_bitrate)))
        f.addRow("CAN bitrate", self.can_bitrate)
        self.serial_port = QLineEdit(settings.serial_port)
        f.addRow("Serial port", self.serial_port)
        self.serial_baud = QComboBox()
        for b in (57600, 115200, 230400, 460800):
            self.serial_baud.addItem(str(b), b)
        self.serial_baud.setCurrentIndex(max(0, self.serial_baud.findData(settings.serial_baud)))
        f.addRow("Serial baud", self.serial_baud)
        self.net_address = QLineEdit(settings.net_address)
        self.net_address.setPlaceholderText("IP or hostname of the board")
        f.addRow("TCP/IP address", self.net_address)
        self.net_port = QSpinBox()
        self.net_port.setRange(1, 65535)
        self.net_port.setValue(settings.net_port)
        f.addRow("TCP/IP port", self.net_port)
        lay.addWidget(conn)

        fl = QGroupBox("Flashing")
        f2 = QFormLayout(fl)
        self.backend = _combo(BACKENDS, settings.backend)
        f2.addRow("Backend", self.backend)
        row = QHBoxLayout()
        self.openblt_dir = QLineEdit(settings.openblt_dir)
        self.openblt_dir.setPlaceholderText("bundled with the app")
        browse = QPushButton("…")
        browse.clicked.connect(self._browse_openblt)
        row.addWidget(self.openblt_dir)
        row.addWidget(browse)
        w = QWidget()
        w.setLayout(row)
        f2.addRow("OpenBLT folder", w)
        self.t4 = QSpinBox()
        self.t4.setRange(1000, 60000)
        self.t4.setSingleStep(1000)
        self.t4.setSuffix(" ms")
        self.t4.setValue(settings.timeout_t4_ms)
        self.t4.setToolTip("Erase timeout (XCP T4). STM32F7 128/256 KiB sectors can take seconds to erase.")
        f2.addRow("Erase timeout", self.t4)
        test = QPushButton("Test OpenBLT library")
        test.clicked.connect(self._test_lib)
        f2.addRow("", test)
        lay.addWidget(fl)

        gh = QGroupBox("GitHub")
        f3 = QFormLayout(gh)
        self.token = QLineEdit(settings.github_token)
        self.token.setEchoMode(QLineEdit.Password)
        self.token.setPlaceholderText("needed for private repos and to avoid rate limits")
        f3.addRow("Access token", self.token)
        self.prerelease = QCheckBox("Show pre-releases")
        self.prerelease.setChecked(settings.include_prereleases)
        f3.addRow("", self.prerelease)
        self.state_repo = QLineEdit(settings.state_repo)
        self.state_repo.setPlaceholderText("e.g. Agwld/sufst-car-state  (blank = this PC only)")
        self.state_repo.setToolTip("Private repo that keeps boards, firmware packages and flash history the same "
                                   "on every PC. The token needs read/write (Contents) access to it.")
        f3.addRow("Shared state repo", self.state_repo)
        lay.addWidget(gh)

        open_dir = QPushButton("Open data folder")
        open_dir.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(user_data_dir()))))
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.addButton(open_dir, QDialogButtonBox.ResetRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

        self.transport.currentIndexChanged.connect(self._sync_enabled)
        self._sync_enabled()

    def _sync_enabled(self) -> None:
        t = self.transport.currentData()
        for w in (self.can_device, self.can_channel, self.can_bitrate):
            w.setEnabled(t == "can")
        for w in (self.serial_port, self.serial_baud):
            w.setEnabled(t == "rs232")
        for w in (self.net_address, self.net_port):
            w.setEnabled(t == "net")

    def _browse_openblt(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Folder with libopenblt / BootCommander")
        if d:
            self.openblt_dir.setText(d)

    def _device_name(self) -> str:
        text = self.can_device.currentText().strip()
        data = self.can_device.currentData()
        if data and text.startswith(data):
            return data
        return text.split()[0] if text else ""

    def _test_lib(self) -> None:
        from ..flasher.libopenblt import library_version

        s = Settings(**{**self.s.__dict__, "openblt_dir": self.openblt_dir.text().strip()})
        try:
            QMessageBox.information(self, "OpenBLT", f"LibOpenBLT {library_version(s)} loaded OK.")
        except Exception as exc:
            QMessageBox.warning(self, "OpenBLT", str(exc))

    def apply(self) -> Settings:
        s = self.s
        s.transport = self.transport.currentData()
        s.can_device = self._device_name()
        s.can_channel = self.can_channel.value()
        s.can_bitrate = self.can_bitrate.currentData()
        s.serial_port = self.serial_port.text().strip()
        s.serial_baud = self.serial_baud.currentData()
        s.net_address = self.net_address.text().strip()
        s.net_port = self.net_port.value()
        s.backend = self.backend.currentData()
        s.openblt_dir = self.openblt_dir.text().strip()
        s.timeout_t4_ms = self.t4.value()
        s.github_token = self.token.text().strip()
        s.include_prereleases = self.prerelease.isChecked()
        s.state_repo = _repo_from_text(self.state_repo.text()) if self.state_repo.text().strip() else ""
        s.save()
        return s


# --------------------------------------------------------------------------- boards


def _repo_from_text(text: str) -> str:
    text = text.strip().rstrip("/")
    m = re.search(r"github\.com[/:]([^/]+/[^/.]+)", text)
    return m.group(1) if m else text


class BoardDialog(QDialog):
    """Add or edit one board. `others` are the remaining boards, for clash checks."""

    def __init__(self, board: Board | None, others: list[Board], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit board" if board else "Add board")
        self.setMinimumWidth(480)
        self.others = others
        self.original = board
        self.deleted = False
        b = board or self._suggest_new(others)
        self.color = b.color
        self.image = b.image

        lay = QVBoxLayout(self)
        f = QFormLayout()
        self.name = QLineEdit(b.name)
        f.addRow("Name", self.name)
        self.bid = QLineEdit(b.id)
        self.bid.setToolTip("Short key used in history. Changing it later loses the link to old history.")
        f.addRow("ID", self.bid)
        self.desc = QLineEdit(b.description)
        f.addRow("Description", self.desc)
        self.repo = QLineEdit(b.repo)
        self.repo.setPlaceholderText("owner/repo or GitHub URL")
        f.addRow("GitHub repo", self.repo)
        self.asset = QLineEdit(b.asset)
        f.addRow("Release file", self.asset)
        self.mcu = QLineEdit(b.mcu)
        f.addRow("MCU", self.mcu)

        self.color_btn = QPushButton()
        self.color_btn.clicked.connect(self._pick_color)
        f.addRow("Tile colour", self.color_btn)
        img_row = QHBoxLayout()
        self.img_lbl = QLabel()
        img_btn = QPushButton("Choose…")
        img_btn.clicked.connect(self._pick_image)
        clr = QPushButton("Clear")
        clr.clicked.connect(lambda: self._set_image(""))
        img_row.addWidget(self.img_lbl, 1)
        img_row.addWidget(img_btn)
        img_row.addWidget(clr)
        iw = QWidget()
        iw.setLayout(img_row)
        f.addRow("Picture", iw)
        lay.addLayout(f)

        can = QGroupBox("OpenBLT bootloader (must match the board's bootloader build)")
        cf = QFormLayout(can)
        self.slot = QComboBox()
        taken = {node_of(o.can.tx_id, o.can.rx_id): o.name for o in others}
        for n in range(CAN_NODE_COUNT):
            tx, rx = can_pair_for_node(n)
            owner = taken.get(n)
            self.slot.addItem(f"Slot {n}: 0x{tx:X} / 0x{rx:X}" + (f"  (used by {owner})" if owner else "  (free)"), n)
        self.slot.addItem("Custom ids", -1)
        cur = node_of(b.can.tx_id, b.can.rx_id)
        self.slot.setCurrentIndex(self.slot.findData(cur if cur is not None else -1))
        self.slot.currentIndexChanged.connect(self._slot_changed)
        cf.addRow("CAN-S slot", self.slot)
        self.tx = HexSpin()
        self.tx.setValue(b.can.tx_id)
        cf.addRow("PC → board CAN id", self.tx)
        self.rx = HexSpin()
        self.rx.setValue(b.can.rx_id)
        cf.addRow("Board → PC CAN id", self.rx)
        self.ext = QCheckBox("29-bit ids")
        self.ext.setChecked(b.can.extended)
        cf.addRow("", self.ext)
        self.cm = QSpinBox()
        self.cm.setRange(0, 255)
        self.cm.setValue(b.connect_mode)
        cf.addRow("XCP connect mode", self.cm)
        hint = QLabel("Pick a free slot; flash the board's bootloader with the same ids.")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        cf.addRow("", hint)
        self.link_boxes = {}
        lrow = QHBoxLayout()
        for key, label in TRANSPORTS:
            cb = QCheckBox(key.upper() if key != "rs232" else "Serial")
            cb.setToolTip(label)
            cb.setChecked(key in b.links)
            self.link_boxes[key] = cb
            lrow.addWidget(cb)
        lw = QWidget()
        lw.setLayout(lrow)
        cf.addRow("Can be flashed over", lw)
        lay.addWidget(can)

        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        if board:
            rm = QPushButton("Remove board")
            rm.setObjectName("danger")
            rm.clicked.connect(self._remove)
            bb.addButton(rm, QDialogButtonBox.DestructiveRole)
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._refresh_color()
        self._set_image(self.image)
        self._slot_changed()
        self.result_board: Board | None = None

    @staticmethod
    def _suggest_new(others: list[Board]) -> Board:
        """Next free node on the CAN-S scheme (CMD 0x7E5 + 2n, RESP CMD + 1)."""
        used = {o.can.tx_id for o in others} | {o.can.rx_id for o in others}
        n = 0
        while any(i in used for i in can_pair_for_node(n)) and can_pair_for_node(n)[1] <= CAN_ID_LAST:
            n += 1
        tx, rx = can_pair_for_node(n)
        return Board(id="", name="", repo="", can=CanIds(tx, rx, False), connect_mode=0)

    def _slot_changed(self) -> None:
        n = self.slot.currentData()
        custom = n is None or n < 0
        for w in (self.tx, self.rx, self.ext):
            w.setEnabled(custom)
        if not custom:
            tx, rx = can_pair_for_node(n)
            self.tx.setValue(tx)
            self.rx.setValue(rx)
            self.ext.setChecked(False)

    def _refresh_color(self) -> None:
        self.color_btn.setStyleSheet(f"background:{self.color};")
        self.color_btn.setText(self.color)

    def _pick_color(self) -> None:
        c = QColorDialog.getColor(QColor(self.color), self)
        if c.isValid():
            self.color = c.name()
            self._refresh_color()

    def _set_image(self, name: str) -> None:
        self.image = name
        self.img_lbl.setText(name or "none")

    def _pick_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Board picture", "", "Images (*.png *.jpg *.jpeg)")
        if path:
            dest = images_dir() / Path(path).name
            if Path(path).resolve() != dest.resolve():
                shutil.copy2(path, dest)
            self._set_image(dest.name)

    def _remove(self) -> None:
        if QMessageBox.question(self, "Remove board", f"Remove {self.original.name} from the car? "
                                "Its flash history is kept.") == QMessageBox.Yes:
            self.deleted = True
            self.accept()

    def _save(self) -> None:
        name = self.name.text().strip()
        bid = re.sub(r"[^a-z0-9_-]", "_", (self.bid.text().strip() or name).lower())
        repo = _repo_from_text(self.repo.text())
        if not name or not bid or "/" not in repo:
            QMessageBox.warning(self, "Missing details", "Name and a GitHub repo (owner/name) are required.")
            return
        board = Board(
            id=bid, name=name, repo=repo, description=self.desc.text().strip(),
            asset=self.asset.text().strip() or "*.srec", mcu=self.mcu.text().strip(), color=self.color,
            can=CanIds(self.tx.value(), self.rx.value(), self.ext.isChecked()),
            connect_mode=self.cm.value(), image=self.image,
            links=[k for k, cb in self.link_boxes.items() if cb.isChecked()] or ["can"],
        )
        try:
            validate_boards(self.others + [board])
        except ValueError as exc:
            QMessageBox.warning(self, "Clash", str(exc))
            return
        self.result_board = board
        self.accept()


# --------------------------------------------------------------------------- suites


class SuiteEditor(QDialog):
    """Pick a target version per board for one firmware package."""

    def __init__(self, suite: Suite, boards: list[Board], releases: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Edit {terms.set_}")
        self.setMinimumWidth(520)
        self.suite = suite
        lay = QVBoxLayout(self)
        f = QFormLayout()
        self.name = QLineEdit(suite.name)
        self.name.setPlaceholderText("e.g. FSG Endurance")
        f.addRow("Name", self.name)
        lay.addLayout(f)
        self.table = QTableWidget(len(boards), 2)
        self.table.setHorizontalHeaderLabels(["Board", "Version"])
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        self.combos: dict[str, QComboBox] = {}
        for i, b in enumerate(boards):
            self.table.setItem(i, 0, QTableWidgetItem(b.name))
            c = QComboBox()
            c.setEditable(True)
            c.addItem(f"(not in this {terms.set_})", IGNORE)
            for r in releases.get(b.id) or []:
                c.addItem(r.tag, r.tag)
            want = suite.versions.get(b.id, IGNORE)
            idx = c.findData(want)
            if idx >= 0:
                c.setCurrentIndex(idx)
            else:
                c.setEditText(want)
            self.table.setCellWidget(i, 1, c)
            self.combos[b.id] = c
        lay.addWidget(self.table)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _save(self) -> None:
        if not self.name.text().strip():
            QMessageBox.warning(self, "Name", f"Give the {terms.set_} a name.")
            return
        self.suite.name = self.name.text().strip()
        versions = {}
        for bid, c in self.combos.items():
            text = c.currentText().strip()
            versions[bid] = IGNORE if (not text or text == c.itemText(0)) else text
        self.suite.versions = versions
        self.accept()


class SuitesDialog(QDialog):
    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self.setWindowTitle(f"Firmware {terms.sets_}")
        self.setMinimumSize(460, 360)
        lay = QVBoxLayout(self)
        info = QLabel(f"A firmware {terms.set_} is the set of versions the whole car should run, e.g. for an "
                      f"event. The home page checks every board against the active {terms.set_}.")
        info.setWordWrap(True)
        info.setObjectName("muted")
        lay.addWidget(info)
        self.list = QListWidget()
        self.list.itemDoubleClicked.connect(lambda _i: self._edit())
        lay.addWidget(self.list, 1)
        row = QHBoxLayout()
        for text, fn in (("New…", self._new), ("Edit…", self._edit), ("Set active", self._activate),
                         ("Delete", self._delete)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        snap = QPushButton("Snapshot car")
        snap.setToolTip(f"New {terms.set_} from what is on the car now")
        snap.clicked.connect(self._snapshot)
        row.addWidget(snap)
        lay.addLayout(row)
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.rejected.connect(self.reject)
        lay.addWidget(close)
        self._fill()

    def _fill(self) -> None:
        self.list.clear()
        for s in self.state.suites.suites:
            active = " (active)" if s.id == self.state.suites.active_id else ""
            it = QListWidgetItem(f"{s.name}{active}  —  {s.created}")
            it.setData(Qt.UserRole, s.id)
            self.list.addItem(it)

    def _current(self) -> Suite | None:
        it = self.list.currentItem()
        return self.state.suites.get(it.data(Qt.UserRole)) if it else None

    def _open_editor(self, suite: Suite) -> None:
        dlg = SuiteEditor(suite, self.state.boards, self.state.releases, self)
        if dlg.exec():
            self.state.suites.upsert(dlg.suite)
            self.state.suites_edited(f"Save {terms.set_} {dlg.suite.name}")
            self._fill()

    def _new(self) -> None:
        self._open_editor(Suite(id="", name=""))

    def _edit(self) -> None:
        s = self._current()
        if s:
            self._open_editor(Suite(**{**s.__dict__, "versions": dict(s.versions)}))

    def _activate(self) -> None:
        s = self._current()
        if s:
            self.state.suites.set_active(s.id)
            self.state.suites_edited(f"Activate {terms.set_} {s.name}")
            self._fill()

    def _delete(self) -> None:
        s = self._current()
        if s and QMessageBox.question(self, "Delete", f"Delete the {s.name} {terms.set_}?") == QMessageBox.Yes:
            self.state.suites.delete(s.id)
            self.state.suites_edited(f"Delete {terms.set_} {s.name}")
            self._fill()

    def _snapshot(self) -> None:
        versions = {}
        for b in self.state.boards:
            cur = self.state.history.current(b.id)
            versions[b.id] = cur.tag if cur else IGNORE
        self._open_editor(Suite(id="", name="", versions=versions))


# --------------------------------------------------------------------------- history


class HistoryDialog(QDialog):
    """Every flash on every board, newest first, from this PC and the team."""

    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self.setWindowTitle("Flash history")
        self.resize(860, 520)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        names = {b.id: b.name for b in state.boards}
        recs = state.history.recent(1000)
        cols = ["When", "Board", "Version", "Result", "Link", "By", "Message"]
        self.table = QTableWidget(len(recs), len(cols))
        self.table.setHorizontalHeaderLabels(cols)
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.NoSelection)
        self.table.horizontalHeader().setSectionResizeMode(6, QHeaderView.Stretch)
        for i, r in enumerate(recs):
            vals = [r.finished_at.astimezone().strftime("%d %b %Y  %H:%M"), names.get(r.board_id, r.board_id),
                    r.tag, "Verified" if r.success else "Failed",
                    {"can": "CAN-S"}.get(r.transport, r.transport.upper()), f"{r.user} on {r.host}", r.message]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if c == 3:
                    it.setForeground(QColor("#34c759" if r.success else "#ff5a52"))
                if c == 2:
                    it.setToolTip(f"SHA-256 {r.sha256}")
                self.table.setItem(i, c, it)
        self.table.resizeColumnsToContents()
        self.table.horizontalHeader().setSectionResizeMode(6, QHeaderView.Stretch)
        lay.addWidget(self.table, 1)
        if not recs:
            empty = QLabel("No flashes recorded yet.")
            empty.setObjectName("muted")
            lay.addWidget(empty)
        row = QHBoxLayout()
        export = QPushButton("Export CSV…")
        export.clicked.connect(self._export)
        row.addWidget(export)
        row.addStretch()
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)

    def _export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export flash history", "flash-history.csv", "CSV (*.csv)")
        if path:
            self.state.history.export_csv(path)
