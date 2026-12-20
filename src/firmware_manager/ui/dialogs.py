"""Settings, board editor, firmware package and history dialogs.

Firmware packages are stored as "suites" in code and in the shared state repo.
Each dialog shows only the options that apply to the current choices; rarely needed
ones sit in a collapsed "Advanced" section.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QPainter
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton, QSpinBox,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..config import (
    CAN_ID_LAST, LINK_NAMES, CAN_NODE_COUNT, KNOWN_CAN_DEVICES, Board, CanIds, Settings, can_pair_for_node, images_dir,
    node_of, user_data_dir, validate_boards,
)
from ..suites import IGNORE, IMAGE, Suite
from . import terms, theme
from .home import when
from .sheet import Section, Segmented, Sheet, ask, notify
from .. import github_auth

LINKS = [("can", "CAN"), ("usb", "USB"), ("rs232", "Serial"), ("net", "OTA"), ("stlink", "ST-Link")]
OTA_KINDS = [("wifi", "Wi-Fi"), ("cellular", "Cellular")]
BITRATES = [1_000_000, 500_000, 250_000, 125_000]
OTHER = "__other__"
NONE = "__none__"


def _combo(pairs, current) -> QComboBox:
    c = QComboBox()
    for key, label in pairs:
        c.addItem(label, key)
    c.setCurrentIndex(max(0, c.findData(current)))
    return c


class HexSpin(QSpinBox):
    def __init__(self, maximum=0x1FFFFFFF):
        super().__init__()
        self.setRange(0, maximum)
        self.setDisplayIntegerBase(16)
        self.setPrefix("0x")


def _made(iso: str) -> str:
    """'today', 'yesterday' or '16 Dec' for a package's ISO creation date."""
    from datetime import date, datetime

    from .home import day
    try:
        d = date.fromisoformat(iso[:10])
    except ValueError:
        return iso
    text = day(datetime(d.year, d.month, d.day, 12).astimezone())
    return text.lower() if text in ("Today", "Yesterday") else text


def _link_button(text: str, slot) -> QPushButton:
    b = QPushButton(text)
    b.setObjectName("rowLink")
    b.setCursor(Qt.PointingHandCursor)
    b.clicked.connect(slot)
    return b


def _repo_from_text(text: str) -> str:
    text = text.strip().rstrip("/")
    m = re.search(r"github\.com[/:]([^/]+/[^/.]+)", text)
    return m.group(1) if m else text


# --------------------------------------------------------------------------- settings


class SettingsDialog(Sheet):
    def __init__(self, settings: Settings, parent=None, adapters: list | None = None):
        super().__init__("Settings", parent=parent, width=620)
        self.s = settings
        self.adapters = adapters  # plugged-in adapters, or None when that can't be checked

        # connection ---------------------------------------------------------
        conn = self.conn = Section("Connection to the car")
        self.link = conn.row("link", "Link", Segmented(LINKS, settings.transport))
        self.link.changed.connect(self._refresh)

        self.can_device = QComboBox()
        if adapters is None:
            for key, label in KNOWN_CAN_DEVICES:
                self.can_device.addItem(label, key)
            known = self.can_device.findData(settings.can_device)
        else:  # only what is plugged in
            for a in adapters:
                self.can_device.addItem(a.label, (a.device, a.channel))
            if not adapters:
                self.can_device.addItem("No adapter connected", NONE)
            known = next((i for i, a in enumerate(adapters)
                          if (a.device, a.channel) == (settings.can_device, settings.can_channel)), -1)
            if known < 0 and settings.can_device not in dict(KNOWN_CAN_DEVICES):
                known = -1  # a custom device: falls through to "Other…"
            elif known < 0:
                known = 0
        self.can_device.addItem("Other…", OTHER)
        self.can_device.setCurrentIndex(known if known >= 0 else self.can_device.count() - 1)
        self.can_device.currentIndexChanged.connect(self._refresh)
        conn.row("adapter", "CAN adapter", self.can_device)
        self.can_custom = QLineEdit("" if self.can_device.currentData() != OTHER else settings.can_device)
        self.can_custom.setPlaceholderText("LibOpenBLT device name, e.g. peak_pcanusb or can0")
        conn.row("custom", "Device name", self.can_custom)
        self.can_channel = QSpinBox()
        self.can_channel.setRange(0, 15)
        self.can_channel.setValue(settings.can_channel)
        self.can_channel.setMaximumWidth(80)
        conn.row("channel", "Channel", self.can_channel, "Port on multi-port adapters.")
        self.can_bitrate = _combo([(b, f"{b / 1e6:g} Mbit/s" if b >= 1e6 else f"{b // 1000} kbit/s")
                                   for b in BITRATES], settings.can_bitrate)
        self.can_bitrate.setMaximumWidth(160)
        conn.row("bitrate", "Bus bitrate", self.can_bitrate, "Car bus: 1 Mbit/s.")

        self.serial_port = QLineEdit(settings.serial_port)
        self.serial_port.setPlaceholderText("e.g. COM3")
        conn.row("port", "Serial port", self.serial_port)
        self.serial_baud = _combo([(b, f"{b} baud") for b in (57600, 115200, 230400, 460800)], settings.serial_baud)
        conn.row("baud", "Speed", self.serial_baud)

        self.ota_kind = conn.row("ota", "Connection", Segmented(OTA_KINDS, settings.ota_kind))
        self.ota_kind.changed.connect(self._refresh)
        self.cell_note = QLabel("Cellular OTA not supported yet.")
        self.cell_note.setObjectName("muted")
        self.cell_note.setWordWrap(True)
        conn.row("cell", "", self.cell_note)

        self.net_address = QLineEdit(settings.net_address)
        self.net_address.setPlaceholderText("IP address or hostname of the board")
        conn.row("addr", "Address", self.net_address)
        self.net_port = QSpinBox()
        self.net_port.setRange(1, 65535)
        self.net_port.setValue(settings.net_port)
        self.net_port.setMaximumWidth(100)
        conn.row("netport", "Port", self.net_port)

        self.usb_note = QLabel("No settings for USB.")
        self.usb_note.setObjectName("muted")
        conn.full(self.usb_note)
        from ..flasher.stlink import find_openocd
        self.stlink_note = QLabel("No settings for ST-Link." if find_openocd() else
                                  "OpenOCD is missing from this copy of the app. Reinstall it.")
        self.stlink_note.setObjectName("muted")
        conn.full(self.stlink_note)
        self.add(conn)

        # team --------------------------------------------------------------
        team = Section()
        self.account = QWidget()
        ah = QHBoxLayout(self.account)
        ah.setContentsMargins(0, 2, 0, 2)
        ah.setSpacing(14)
        self.mark = GitHubMark()
        ah.addWidget(self.mark)
        who = QVBoxLayout()
        who.setSpacing(1)
        self.account_lbl = QLabel()
        self.account_lbl.setStyleSheet(f"font-weight:600; font-size:{theme.SUB}pt;")
        self.account_sub = QLabel()
        self.account_sub.setObjectName("muted")
        who.addWidget(self.account_lbl)
        who.addWidget(self.account_sub)
        ah.addLayout(who, 1)
        self.sign_in_btn = QPushButton("Sign in")
        self.sign_in_btn.setObjectName("primary")
        self.sign_in_btn.setCursor(Qt.PointingHandCursor)
        self.sign_in_btn.clicked.connect(self._sign_in)
        ah.addWidget(self.sign_in_btn)
        self.sign_out_btn = QPushButton("Sign out")
        self.sign_out_btn.setCursor(Qt.PointingHandCursor)
        self.sign_out_btn.clicked.connect(self._sign_out)
        ah.addWidget(self.sign_out_btn)
        team.full(self.account)
        self.add(team)

        # developer (hidden; click the version 20 times) ---------------------
        dev = self.dev = Section("Developer")
        self.state_repo = QLineEdit(settings.state_repo)
        self.state_repo.setPlaceholderText("owner/repo, blank to keep everything on this PC")
        dev.row("repo", "Shared repo", self.state_repo, "Repo for shared boards, packages and programming history.")
        self.add(dev)
        dev.setVisible(settings.developer)

        data = self.button("Open data folder", lambda: QDesktopServices.openUrl(
            QUrl.fromLocalFile(str(user_data_dir()))), left=True)
        data.setObjectName("rowLink")
        self._taps = 0
        self.title_lbl.mousePressEvent = self._title_clicked  # 20 clicks on "Settings" = developer settings

        self.button("Cancel", self.reject)
        self.button("Save", self.accept, primary=True)
        self._show_account()
        self._refresh()
        self._settle()

    def _settle(self) -> None:
        """Size for the tallest link choice, so switching links doesn't resize the window."""
        link, ota, dev = self.link.value, self.ota_kind.value, self.can_device.currentIndex()
        other = self.can_device.findData(OTHER)

        def put(t, kind=None, other_dev=False):
            def f():
                self.link.value = t
                if kind:
                    self.ota_kind.value = kind
                if other_dev and other >= 0:
                    self.can_device.blockSignals(True)
                    self.can_device.setCurrentIndex(other)
                    self.can_device.blockSignals(False)
                self._refresh()
            return f

        def restore():
            self.can_device.blockSignals(True)
            self.can_device.setCurrentIndex(dev)
            self.can_device.blockSignals(False)
            self.link.value, self.ota_kind.value = link, ota
            self._refresh()

        self.settle([put("can"), put("can", other_dev=True), put("usb"), put("rs232"), put("net", "wifi"),
                     put("net", "cellular"), put("stlink"), restore])

    DEV_TAPS = 20

    def _title_clicked(self, e) -> None:
        """Clicking the "Settings" title 20 times turns developer settings on or off."""
        self._taps += 1
        if self._taps >= self.DEV_TAPS:
            self._taps = 0
            self._toggle_dev()
        Sheet.mousePressEvent(self, e)  # still drags the window

    def _toggle_dev(self) -> None:
        self.dev.setVisible(not self.dev.isVisible())
        self.adjustSize()

    # GitHub account ------------------------------------------------------
    def _show_account(self) -> None:
        signed_in = bool(self.s.github_token)
        user = self.s.github_user
        self.account_lbl.setText((f"@{user}" if user else "GitHub") if signed_in else "GitHub")
        self.account_sub.setText("Signed in" if signed_in else "Sign in to GitHub to sync")
        self.mark.user = user if signed_in else ""
        self.mark.update()
        self.sign_in_btn.setVisible(not signed_in)
        self.sign_out_btn.setVisible(signed_in)

    def _signed_in(self, token: str, user: str) -> None:
        self.s.github_token, self.s.github_user = token, user
        self.s.save()
        self._show_account()

    def _sign_in(self) -> None:
        if github_auth.available():
            dlg = SignInSheet(self)
            if dlg.exec() and dlg.token:
                self._signed_in(dlg.token, dlg.user)
            return
        from PySide6.QtCore import QThreadPool
        from .workers import CallJob

        self.sign_in_btn.setEnabled(False)
        self.sign_in_btn.setText("Waiting for browser sign-in…")
        job = CallJob(github_auth.sign_in_with_git)
        self._job = job

        def done(result):
            self.sign_in_btn.setEnabled(True)
            self.sign_in_btn.setText("Sign in")
            self._signed_in(*result)

        def failed(exc):
            self.sign_in_btn.setEnabled(True)
            self.sign_in_btn.setText("Sign in")
            notify(self, "Couldn't sign in", str(exc), "error")

        job.signals.done.connect(done)
        job.signals.failed.connect(failed)
        QThreadPool.globalInstance().start(job)

    def _sign_out(self) -> None:
        self._signed_in("", "")

    def _refresh(self) -> None:
        t = self.link.value
        sec = self.conn
        other = self.can_device.currentData() == OTHER
        pick_channel = other or self.adapters is None
        wifi = t == "net" and self.ota_kind.value == "wifi"
        for key, vis in (("adapter", t == "can"), ("custom", t == "can" and other), ("channel", t == "can" and pick_channel),
                         ("port", t == "rs232"), ("baud", t == "rs232"), ("ota", t == "net"),
                         ("cell", t == "net" and not wifi), ("addr", wifi), ("netport", wifi),
                         ("bitrate", t == "can")):
            sec.show_row(key, vis)
        self.usb_note.setVisible(t == "usb")
        self.stlink_note.setVisible(t == "stlink")

    def _device_name(self) -> str:
        d = self.can_device.currentData()
        if d == OTHER:
            return self.can_custom.text().strip() or self.s.can_device
        if d == NONE:
            return self.s.can_device
        return d[0] if isinstance(d, tuple) else d

    def _channel(self) -> int:
        d = self.can_device.currentData()
        return d[1] if isinstance(d, tuple) else self.can_channel.value()

    def apply(self) -> Settings:
        s = self.s
        s.transport = self.link.value
        s.can_device = self._device_name()
        s.can_channel = self._channel()
        s.can_bitrate = self.can_bitrate.currentData()
        s.serial_port = self.serial_port.text().strip()
        s.serial_baud = self.serial_baud.currentData()
        s.net_address = self.net_address.text().strip()
        s.net_port = self.net_port.value()
        s.ota_kind = self.ota_kind.value
        s.developer = self.dev.isVisible()
        s.state_repo = _repo_from_text(self.state_repo.text()) if self.state_repo.text().strip() else ""
        s.save()
        return s


class GitHubMark(QWidget):
    """GitHub logo when signed out; the user's initial in an accent circle when signed in."""

    PATH = ("M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37"
            "-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87"
            ".87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08"
            "-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16"
            " 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01"
            " 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z")

    def __init__(self):
        super().__init__()
        self.setFixedSize(40, 40)
        self.user = ""

    def paintEvent(self, _e):
        from PySide6.QtCore import QByteArray
        from PySide6.QtSvg import QSvgRenderer

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        if self.user:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.ACCENT))
            p.drawEllipse(r)
            f = p.font()
            f.setPointSizeF(theme.SUB)
            f.setBold(True)
            p.setFont(f)
            p.setPen(QColor("#ffffff"))
            p.drawText(r, Qt.AlignCenter, self.user[0].upper())
        else:
            svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><path fill="{theme.P.fg}" '
                   f'd="{self.PATH}"/></svg>')
            QSvgRenderer(QByteArray(svg.encode())).render(p, r.adjusted(4, 4, -4, -4))
        p.end()


class SignInSheet(Sheet):
    """GitHub device-flow sign-in: show a code, open github.com, wait for approval."""

    def __init__(self, parent=None):
        super().__init__("Sign in to GitHub", parent=parent, width=420)
        self.token = self.user = ""
        self._cancelled = False
        box = Section()
        self.code = QLabel("…")
        self.code.setAlignment(Qt.AlignCenter)
        self.code.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.code.setStyleSheet(f"font-size: {theme.HERO}pt; font-weight: 700; letter-spacing: 2px;")
        self.code.setMinimumHeight(56)
        box.full(self.code)
        self.status = QLabel("Getting a code from GitHub…")
        self.status.setObjectName("muted")
        self.status.setAlignment(Qt.AlignCenter)
        self.status.setWordWrap(True)
        self.status.setMinimumSize(420 - 56 - 40, 44)
        box.full(self.status)
        self.add(box)
        self.button("Cancel", self.reject)
        self.open_btn = self.button("Copy code and open GitHub", self._open, primary=True)
        self.open_btn.setEnabled(False)
        self._device = None
        self._run(github_auth.start, self._got_code)

    def _run(self, fn, ok, *args, **kw) -> None:
        from PySide6.QtCore import QThreadPool
        from .workers import CallJob

        job = CallJob(fn, *args, **kw)
        job.signals.done.connect(ok)
        job.signals.failed.connect(self._failed)
        self._job = job
        QThreadPool.globalInstance().start(job)

    def _got_code(self, device) -> None:
        self._device = device
        self.code.setText(device.user_code)
        self.status.setText("Enter this code on GitHub and approve.")
        self.open_btn.setEnabled(True)
        self._run(lambda: self._finish(device), self._done)

    def _finish(self, device):
        token = github_auth.wait_for_token(device, cancelled=lambda: self._cancelled)
        return token, github_auth.whoami(token)

    def _open(self) -> None:
        from PySide6.QtGui import QGuiApplication

        QGuiApplication.clipboard().setText(self._device.user_code)
        QDesktopServices.openUrl(QUrl(self._device.verification_uri))
        self.status.setText("Code copied.")

    def _done(self, result) -> None:
        self.token, self.user = result
        self.accept()

    def _failed(self, exc) -> None:
        if not self._cancelled:
            self.status.setText(str(exc))
            self.open_btn.setEnabled(False)

    def done(self, r) -> None:
        self._cancelled = True
        super().done(r)


# --------------------------------------------------------------------------- boards


class Thumb(QWidget):
    """Small preview of the board picture."""

    def __init__(self):
        super().__init__()
        self.setFixedSize(96, 64)
        self.board: Board | None = None

    def paintEvent(self, _e):
        from .home import paint_board_art

        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(theme.P.hover))
        p.drawRoundedRect(QRectF(self.rect()), 8, 8)
        paint_board_art(p, QRectF(self.rect()).adjusted(4, 4, -4, -4), self.board)
        p.end()


class BoardDialog(Sheet):
    """Add or edit one board. `others` are the remaining boards, for clash checks."""

    def __init__(self, board: Board | None, others: list[Board], parent=None):
        super().__init__("Edit board" if board else "Add board", parent=parent, width=560)
        self.others = others
        self.original = board
        self.deleted = False
        self.result_board: Board | None = None
        b = board or self._suggest_new(others)
        self.color = b.color
        self.image = b.image

        main = Section()
        self.name = main.row("name", "Name", QLineEdit(b.name))
        self.name.setPlaceholderText("e.g. Pedal box")
        self.desc = main.row("desc", "Description", QLineEdit(b.description))
        self.desc.setPlaceholderText("One line, shown on the card")
        self.repo = main.row("repo", "GitHub repo", QLineEdit(b.repo), "Where the board's firmware releases are.")
        self.repo.setPlaceholderText("owner/name or a link to the repo")
        pic = QWidget()
        ph = QHBoxLayout(pic)
        ph.setContentsMargins(0, 0, 0, 0)
        ph.setSpacing(10)
        self.thumb = Thumb()
        ph.addWidget(self.thumb)
        pv = QVBoxLayout()
        pv.setSpacing(8)
        pv.addStretch()
        self.img_lbl = QLabel()
        self.img_lbl.setObjectName("muted")
        pv.addWidget(self.img_lbl)
        prow = QHBoxLayout()
        prow.setContentsMargins(0, 0, 0, 0)
        prow.setSpacing(8)
        choose = QPushButton("Choose picture…")
        choose.setCursor(Qt.PointingHandCursor)
        choose.clicked.connect(self._pick_image)
        prow.addWidget(choose)
        self.clear_img = _link_button("Remove", lambda: self._set_image(""))
        prow.addWidget(self.clear_img)
        prow.addStretch()
        pv.addLayout(prow)
        pv.addStretch()
        ph.addLayout(pv, 1)
        main.row("pic", "Picture", pic, "Transparent PNG render recommended.")
        self.add(main)

        flash = Section("Programming")
        self.slot = QComboBox()
        taken = {node_of(o.can.tx_id, o.can.rx_id): o.name for o in others}
        model = self.slot.model()
        for n in range(CAN_NODE_COUNT):
            tx, rx = can_pair_for_node(n)
            owner = taken.get(n)
            self.slot.addItem(f"0x{tx:X} / 0x{rx:X}" + (f"   ·   used by {owner}" if owner else ""), n)
            if owner:
                model.item(self.slot.count() - 1).setEnabled(False)
        self.slot.addItem("Custom IDs", -1)
        cur = node_of(b.can.tx_id, b.can.rx_id)
        self.slot.setCurrentIndex(self.slot.findData(cur if cur is not None else -1))
        self.slot.currentIndexChanged.connect(self._slot_changed)
        flash.row("slot", "Bootloader CAN IDs", self.slot, "Written to the bootloader when it is installed.")
        self.tx = flash.row("tx", "PC → board ID", HexSpin())
        self.tx.setValue(b.can.tx_id)
        self.rx = flash.row("rx", "Board → PC ID", HexSpin())
        self.rx.setValue(b.can.rx_id)
        self.ext = flash.row("ext", "", QCheckBox("29-bit IDs"))
        self.ext.setChecked(b.can.extended)
        also = QWidget()
        ah = QHBoxLayout(also)
        ah.setContentsMargins(0, 0, 0, 0)
        ah.setSpacing(18)
        self.usb = QCheckBox("USB")
        self.usb.setChecked("usb" in b.links)
        self.serial = QCheckBox("Serial")
        self.serial.setChecked("rs232" in b.links)
        self.net = QCheckBox("OTA")
        self.net.setChecked("net" in b.links)
        for cb in (self.usb, self.serial, self.net):
            ah.addWidget(cb)
        ah.addStretch()
        flash.row("also", "Also programmed over", also)
        from ..bootloaders import CAN_PINS
        self.pins = QComboBox()
        self.pins.addItem("Not set", "")
        for periph, rx, tx in CAN_PINS:
            self.pins.addItem(f"{periph}  ·  RX {rx}, TX {tx}", f"{periph} {rx}/{tx}")
        self.pins.setCurrentIndex(max(0, self.pins.findData(b.can_pins)))
        flash.row("pins", "CAN-S pins", self.pins, "Written to the bootloader when it is installed.")
        self.t_pins = QComboBox()
        self.t_pins.addItem("Not on CAN-T", "")
        for periph, rx, tx in CAN_PINS:
            self.t_pins.addItem(f"{periph}  ·  RX {rx}, TX {tx}", f"{periph} {rx}/{tx}")
        self.t_pins.setCurrentIndex(max(0, self.t_pins.findData(b.can_t_pins)))
        flash.row("tpins", "CAN-T pins", self.t_pins, "The bootloader listens on CAN-S and CAN-T, "
                  "so the board can be programmed from either bus.")
        self.flash_section = flash
        self.add(flash)

        # Fixed per board and not worth showing: id (made from the name), release file, MCU, connect mode.
        self.fixed = b

        if board:
            self.button("Remove board", self._remove, danger=True, left=True)
        self.button("Cancel", self.reject)
        self.button("Save" if board else "Add board", self._save, primary=True)
        self._set_image(self.image)
        self._slot_changed()
        # room for the custom ID rows, so picking "Custom" doesn't resize the window
        self.settle([lambda: [self.flash_section.show_row(k, True) for k in ("tx", "rx", "ext")],
                     self._slot_changed])

    @staticmethod
    def _suggest_new(others: list[Board]) -> Board:
        """Next free node on the bootloader CAN ID scheme (CMD 0x7E5 + 2n, RESP CMD + 1)."""
        used = {o.can.tx_id for o in others} | {o.can.rx_id for o in others}
        n = 0
        while any(i in used for i in can_pair_for_node(n)) and can_pair_for_node(n)[1] <= CAN_ID_LAST:
            n += 1
        tx, rx = can_pair_for_node(n)
        return Board(id="", name="", repo="", can=CanIds(tx, rx, False), connect_mode=0)

    def _slot_changed(self) -> None:
        n = self.slot.currentData()
        custom = n is None or n < 0
        for key in ("tx", "rx", "ext"):
            self.flash_section.show_row(key, custom)
        if not custom:
            tx, rx = can_pair_for_node(n)
            self.tx.setValue(tx)
            self.rx.setValue(rx)
            self.ext.setChecked(False)

    def _set_image(self, name: str) -> None:
        self.image = name
        self.img_lbl.setText(name or "Default picture")
        self.clear_img.setVisible(bool(name))
        preview = Board(id=self.original.id if self.original else "new", name="", repo="", image=name)
        self.thumb.board = preview
        self.thumb.update()

    def _pick_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Board picture", "", "Images (*.png *.jpg *.jpeg)")
        if path:
            dest = images_dir() / Path(path).name
            if Path(path).resolve() != dest.resolve():
                shutil.copy2(path, dest)
            self._set_image(dest.name)

    def _remove(self) -> None:
        if ask(self, f"Remove {self.original.name}?", "Removed from every PC. Programming history is kept.",
               "Remove", danger=True):
            self.deleted = True
            self.accept()

    def _save(self) -> None:
        name = self.name.text().strip()
        bid = self.original.id if self.original else re.sub(r"[^a-z0-9_-]", "_", name.lower())
        repo = _repo_from_text(self.repo.text())
        if not name or not bid or "/" not in repo:
            notify(self, "Missing details", "Name and GitHub repo (owner/name) required.")
            return
        links = ["can"] + [k for k, cb in (("usb", self.usb), ("rs232", self.serial), ("net", self.net))
                           if cb.isChecked()]
        board = Board(
            id=bid, name=name, repo=repo, description=self.desc.text().strip(),
            asset=self.fixed.asset or "*.srec", mcu=self.fixed.mcu, color=self.color,
            can=CanIds(self.tx.value(), self.rx.value(), self.ext.isChecked()),
            connect_mode=self.fixed.connect_mode, image=self.image, links=links,
            can_pins=self.pins.currentData() or "",
            can_t_pins=self.t_pins.currentData() or "",
        )
        s_p, t_p = board.can_pins.split(" ")[0], board.can_t_pins.split(" ")[0]
        if board.can_t_pins and s_p == t_p:
            notify(self, "Same CAN peripheral", f"CAN-S and CAN-T can't both use {s_p}.")
            return
        try:
            validate_boards(self.others + [board])
        except ValueError as exc:
            notify(self, "ID clash with another board", str(exc), "error")
            return
        self.result_board = board
        self.accept()


# --------------------------------------------------------------------------- packages


class SuiteEditor(Sheet):
    """Plan a package (or change one): an exact build for every board. Every board starts with
    nothing picked, and Save stays off until each one has a build."""

    def __init__(self, suite: Suite, boards: list[Board], releases: dict, parent=None, local_builds=None):
        super().__init__(f"Edit {suite.name}" if suite.id else f"Plan a {terms.set_}", parent=parent, width=560)
        local_builds = local_builds or {}   # board id -> [(image:<hash>, label)] programmed at testing
        self.suite = suite
        top = Section()
        self.name = top.row("name", "Name", QLineEdit(suite.name))
        self.name.setPlaceholderText("e.g. Launch control")
        self.add(top)
        vers = Section("Builds")
        self.combos: dict[str, QComboBox] = {}
        for b in boards:
            c = QComboBox()
            c.addItem("Pick a build", "")
            want = suite.versions.get(b.id, IGNORE)
            locals_ = list(local_builds.get(b.id, []))
            if want.startswith(IMAGE) and all(v != want for v, _ in locals_):
                locals_.insert(0, (want, suite.label(b.id)))
            for value, label in locals_:   # builds made on a laptop, kept by their exact file
                c.addItem(label, value)
            for r in releases.get(b.id) or []:
                if not getattr(r, "usable", True):
                    continue
                c.addItem(f"{r.tag}  ·  {_first_line_of(r)}" if r.kind == "build" else r.tag, r.tag)
            if want not in ("", IGNORE) and c.findData(want) < 0:
                c.addItem(want, want)   # a build we haven't loaded (offline) stays selectable
            c.setCurrentIndex(max(0, c.findData(want)) if want not in ("", IGNORE) else 0)
            c.currentIndexChanged.connect(self._check)
            vers.row(b.id, b.name, c)
            self.combos[b.id] = c
        self.add(vers)
        self.button("Cancel", self.reject)
        self.save_btn = self.button("Save", self._save, primary=True)
        self.name.textChanged.connect(self._check)
        self._check()

    def _check(self, *_a) -> None:
        self.save_btn.setEnabled(bool(self.name.text().strip())
                                 and all(c.currentData() for c in self.combos.values()))

    def _save(self) -> None:
        self.suite.name = self.name.text().strip()
        old = dict(self.suite.versions)
        self.suite.versions = {bid: c.currentData() for bid, c in self.combos.items()}
        # a board whose build changed needs its file kept again
        self.suite.images = {bid: h for bid, h in self.suite.images.items()
                             if old.get(bid) == self.suite.versions.get(bid)}
        self.suite.labels = {bid: c.currentText() for bid, c in self.combos.items()
                             if self.suite.versions[bid].startswith(IMAGE)}
        self.accept()


def _first_line_of(r) -> str:
    msg = (getattr(r, "message", "") or getattr(r, "body", "") or "").strip().splitlines()
    text = msg[0] if msg else ""
    return text if len(text) <= 48 else text[:47] + "…"


class SuitesDialog(Sheet):
    """Every package: load, download, edit or plan one. Packages are always made by hand,
    before testing or after it."""

    def __init__(self, state, parent=None):
        super().__init__(f"Firmware {terms.sets_}", parent=parent, width=600)
        self.state = state
        self.loaded = ""   # id of a package the person chose to load
        self.list = Section()
        self.add(self.list)
        self.button("Done", self.accept)
        self.button(f"Plan a {terms.set_}", self._new, primary=True)
        self._fill()

    def _fill(self) -> None:
        P = theme.P
        lay = self.list.grid
        while lay.count():
            w = lay.takeAt(0).widget()
            if w:
                w.setParent(None)   # gone now, not later, so the sheet never measures old and new rows
                w.deleteLater()
        suites = self.state.suites.suites
        if not suites:
            empty = QLabel(f"No {terms.sets_}.")
            empty.setObjectName("muted")
            empty.setWordWrap(True)
            lay.addWidget(empty, 0, 0, 1, 2)
        for i, s in enumerate(suites):
            changes = self.state.differs(s)
            info = QWidget()
            v = QVBoxLayout(info)
            v.setContentsMargins(0, 8 if i else 0, 0, 0)
            v.setSpacing(2)
            chip = (f"&nbsp;&nbsp;<span style='background:{P.chip_ok_bg}; color:{P.chip_ok_fg}; "
                    f"font-size:{theme.SMALL}pt; font-weight:600'>&nbsp;On the car&nbsp;</span>") if not changes else ""
            name = QLabel(f"<span style='font-weight:600; font-size:{theme.SUB}pt'>{s.name}</span>{chip}")
            v.addWidget(name)
            n = len(s.boards())
            offline = self.state.ready_offline(s)
            meta = QLabel(f"{n} board{'s' if n != 1 else ''}  ·  made {_made(s.created)}"
                          + ("  ·  ready offline" if offline else ""))
            if offline:
                meta.setToolTip("All files stored on this PC. Loads offline.")
            meta.setObjectName("muted")
            meta.setToolTip("\n".join(f"{self.state.board(b).name}: {s.label(b)}" for b in s.boards()
                                      if self.state.board(b)))
            v.addWidget(meta)
            acts = QWidget()
            h = QHBoxLayout(acts)
            h.setContentsMargins(0, 8 if i else 0, 0, 0)
            h.addStretch()
            load = _link_button("Load", lambda _c=False, sid=s.id: self._load(sid))
            load.setObjectName("rowButton")   # the main action: a real button, not a text link
            sp = load.sizePolicy()
            sp.setRetainSizeWhenHidden(True)   # Edit and Delete stay put
            load.setSizePolicy(sp)
            h.addWidget(load)
            load.setVisible(bool(changes))   # after it's in the row: shown on its own it'd be a window
            h.addWidget(_link_button("Download", lambda _c=False, sid=s.id: self._download(sid)))
            h.addWidget(_link_button("Edit", lambda _c=False, sid=s.id: self._edit(sid)))
            h.addWidget(_link_button("Delete", lambda _c=False, sid=s.id: self._delete(sid)))
            lay.addWidget(info, i, 0)
            lay.addWidget(acts, i, 1)
        lay.setColumnMinimumWidth(0, 0)
        if self.isVisible():   # grow if a package was added, never shrink under the mouse
            self.layout().activate()
            if self.sizeHint().height() > self.height():
                self.resize(self.width(), self.sizeHint().height())

    def _open_editor(self, suite: Suite) -> None:
        dlg = SuiteEditor(suite, self.state.boards, self.state.releases, self, self.state.local_builds())
        if dlg.exec():
            self.state.suites.upsert(dlg.suite)
            self.state.suites_edited(f"Save {terms.set_} {dlg.suite.name}")
            self.state.keep_package(dlg.suite)
            self._fill()

    def _new(self) -> None:
        self._open_editor(Suite(id="", name=""))

    def _edit(self, sid: str) -> None:
        s = self.state.suites.get(sid)
        if s:
            self._open_editor(Suite(**{**s.__dict__, "versions": dict(s.versions), "labels": dict(s.labels)}))

    def _download(self, sid: str) -> None:
        s = self.state.suites.get(sid)
        if not s:
            return
        import re
        path, _ = QFileDialog.getSaveFileName(self, f"Download {s.name}",
                                              re.sub(r"[^A-Za-z0-9._ -]", "_", s.name) + ".zip", "Zip (*.zip)")
        if not path:
            return
        self.state.message.emit(f"Downloading {s.name}…")
        top = self.parentWidget() or self   # this sheet may be closed before the download ends
        self.state._run(
            lambda: self.state.export_package(s, path),
            lambda missing: notify(top, f"{s.name} downloaded",
                                   f"Saved to {path}" + ("\n\nLeft out:\n" + "\n".join(missing) if missing else ""),
                                   "error" if missing else "ok"),
            lambda exc: notify(top, "Couldn't download the package", str(exc), "error"))

    def _load(self, sid: str) -> None:
        self.loaded = sid
        self.accept()

    def _delete(self, sid: str) -> None:
        s = self.state.suites.get(sid)
        if s and ask(self, f"Delete {s.name}?", "Removed for everyone. Boards are not reprogrammed.",
                     "Delete", danger=True):
            self.state.suites.delete(s.id)
            self.state.suites_edited(f"Delete {terms.set_} {s.name}")
            self._fill()


# --------------------------------------------------------------------------- history


class HistoryDialog(Sheet):
    """Every flash on every board, newest first, from this PC and the team."""

    def __init__(self, state, parent=None):
        super().__init__("Programming history", parent=parent, width=900)
        self.state = state
        self.setMinimumSize(940, 600)   # its final size from the start, so nothing resizes as it opens
        names = {b.id: b.name for b in state.boards}
        recs = state.history.recent(1000)
        box = Section()
        cols = ["When", "Board", "Version", "Result", "Link", "By", "Details"]
        self.table = QTableWidget(len(recs), len(cols))
        self.table.setHorizontalHeaderLabels(cols)
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.NoSelection)
        self.table.setFocusPolicy(Qt.NoFocus)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.table.setUpdatesEnabled(False)
        for i, r in enumerate(recs):
            version, tip, _st = state.describe(r)   # what the build is called now (tag, commit, local)
            vals = [when(r.finished_at), names.get(r.board_id, r.board_id),
                    version, "Verified" if r.success else "Failed",
                    LINK_NAMES.get(r.transport, r.transport), r.user, r.message]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if c == 3:
                    it.setForeground(QColor(theme.GOOD if r.success else theme.BAD))
                elif c not in (1, 2):
                    it.setForeground(QColor(theme.P.muted))
                if c == 2:
                    it.setToolTip(tip or f"SHA-256 {r.sha256}")
                if c == 5:
                    it.setToolTip(f"{r.user} on {r.host}")
                self.table.setItem(i, c, it)
        self.table.setUpdatesEnabled(True)
        self.table.resizeColumnsToContents()
        self.table.horizontalHeader().setSectionResizeMode(6, QHeaderView.Stretch)
        self.table.setMinimumHeight(380)
        box.full(self.table)
        if not recs:
            empty = QLabel("Nothing programmed yet.")
            empty.setObjectName("muted")
            box.full(empty)
        self.add(box)
        self.button("Export CSV…", self._export, left=True)
        self.button("Close", self.accept, primary=True)

    def _export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export programming history", "programming-history.csv", "CSV (*.csv)")
        if path:
            self.state.history.export_csv(path)
