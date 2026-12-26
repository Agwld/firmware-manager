"""Board page: the board, what is on it, one flash button, and its versions and history."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QGuiApplication, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QMenu, QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPlainTextEdit,
    QPushButton, QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..config import EXTERNAL, KNOWN_CAN_DEVICES, LINK_NAMES, TRANSPORTS
from ..github import BUILD_FAILED, CHECKS_FAILED, CHECKS_RUNNING, CHECKS_TEXT, NOT_BUILT, GitHubClient, Release
from ..image import ImageError
from ..localbuild import LocalBuild, inspect, latest_build, owner_board
from ..status import latest_release
from . import theme
from .home import ago, board_chip, day, paint_board_art, paint_glow, when
from .state import AppState
from .program_sheet import ProgramSheet
from .sheet import Section, Sheet, notify
from .workers import FlashRun


def _label_of(pairs, key):
    return dict(pairs).get(key, key)


CHECKS_TIP = {   # why a commit is marked, shown on hover and on the Tag button
    BUILD_FAILED: "Build failed on GitHub. No file to program.",
    "building": "Building on GitHub.",
    CHECKS_FAILED: "Built. A check failed on GitHub.",
    "checks_running": "Built. Checks still running on GitHub.",
    "not_built": "This repo has no firmware workflow, so GitHub doesn't build its commits. Build it locally.",
}


def _next_version(releases) -> str:
    """'v2.0.4' after the newest tag v2.0.3; 'v1.0.0' when nothing is tagged yet."""
    import re

    for r in releases or []:   # newest first
        m = re.fullmatch(r"v?(\d+)\.(\d+)(?:\.(\d+))?", r.tag) if r.kind == "release" else None
        if m:
            major, minor, patch = int(m[1]), int(m[2]), int(m[3] or 0)
            return f"v{major}.{minor}.{patch + 1}"
    return "v1.0.0"


def _open(url: str) -> None:
    QDesktopServices.openUrl(QUrl(url))


def _when_col(r) -> str:
    """Date for a release; date, time and who pushed it for a build."""
    if not r.published_at:
        return ""
    if r.kind == "build":
        return " · ".join(x for x in (when(r.published_at), r.author) if x)
    return day(r.published_at)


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
        paint_glow(p, QRectF(self.rect()))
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
        code.setToolTip("Open the board's firmware in VS Code. First use clones the repo and installs the tools.")
        code.clicked.connect(self._open_code)
        top.addWidget(code)
        bl = self.bl_link = QPushButton("Bootloader")
        bl.setObjectName("link")
        bl.clicked.connect(self._install_bootloader)
        top.addWidget(bl)
        edit = self.edit_link = QPushButton("Edit board")
        edit.setObjectName("link")
        edit.clicked.connect(lambda: self.board_id and self.edit_board.emit(self.board_id))
        top.addWidget(edit)
        outer.addLayout(top)
        outer.addSpacing(22)

        # hero ------------------------------------------------------------------
        self.hero_box = QFrame()
        self.hero_box.setObjectName("panel")
        hero = QHBoxLayout(self.hero_box)
        hero.setContentsMargins(40, 22, 28, 22)
        hero.setSpacing(30)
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
        self.current_lbl.linkActivated.connect(lambda _href: self._record_external())
        meta.addWidget(self.current_lbl)
        meta.addStretch()
        info.addLayout(meta)
        self.subtitle = QLabel()
        self.subtitle.setObjectName("soft")
        self.subtitle.setTextFormat(Qt.RichText)
        self.subtitle.setOpenExternalLinks(True)
        self.subtitle.setWordWrap(True)
        info.addWidget(self.subtitle)
        # a board with no bootloader, or an older one than the team's file for its chip
        self.bl_row = QWidget()
        bh = QHBoxLayout(self.bl_row)
        bh.setContentsMargins(0, 4, 0, 0)
        bh.setSpacing(12)
        self.bl_lbl = QLabel()
        self.bl_lbl.setObjectName("amberNote")
        bh.addWidget(self.bl_lbl)
        bh.addStretch()
        info.addWidget(self.bl_row)
        self.bl_row.hide()
        info.addSpacing(14)

        buttons = QHBoxLayout()
        buttons.setSpacing(12)
        self.flash_btn = QPushButton()
        self.flash_btn.setObjectName("primary")
        self.flash_btn.setMinimumWidth(170)
        self.flash_btn.setCursor(Qt.PointingHandCursor)
        self.flash_btn.clicked.connect(self._flash_selected)
        buttons.addWidget(self.flash_btn)
        self.local_btn = QPushButton("Program a local build")
        self.local_btn.setCursor(Qt.PointingHandCursor)
        self.local_btn.clicked.connect(lambda: self._flash_local(self.ws_build))
        buttons.addWidget(self.local_btn)
        # with a workspace, the button programs its newest build; any other file is one click away
        self.file_link = QPushButton("Other file…")
        self.file_link.setObjectName("link")
        self.file_link.setCursor(Qt.PointingHandCursor)
        self.file_link.clicked.connect(lambda: self._flash_local(None))
        self.file_link.setToolTip("Program a build file (Ctrl+O). Files can also be dropped on this page.")
        self.file_link.hide()
        buttons.addWidget(self.file_link)
        self.ws_build: Path | None = None
        self.tag_btn = QPushButton("Tag as release…")
        self.tag_btn.setCursor(Qt.PointingHandCursor)
        self.tag_btn.setToolTip("Publish this build as a GitHub release, e.g. v2.1")
        self.tag_btn.clicked.connect(self._tag_selected)
        buttons.addWidget(self.tag_btn)
        for w in (self.tag_btn,):   # keep its space when hidden, so the row never shifts
            sp = w.sizePolicy()
            sp.setRetainSizeWhenHidden(True)
            w.setSizePolicy(sp)
        buttons.addStretch()
        info.addLayout(buttons)
        info.addSpacing(10)

        self.link_btn = QPushButton()
        self.link_btn.setObjectName("link")
        self.link_btn.setStyleSheet("padding-left:0; text-align:left;")
        self.link_btn.setCursor(Qt.PointingHandCursor)
        self.link_btn.setToolTip("Connection settings")
        self.link_btn.clicked.connect(self.open_settings)
        info.addWidget(self.link_btn, 0, Qt.AlignLeft)
        info.addStretch(1)

        hero.addLayout(info, 1)
        outer.addWidget(self.hero_box)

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
        # builds come from every branch: narrow the list to one (tags always show)
        self.branch_box = QComboBox()
        self.branch_box.setMinimumWidth(170)
        self.branch_box.setToolTip("Filter builds by branch. Tagged releases are always shown.")
        self.branch_box.currentIndexChanged.connect(lambda _i: self._fill_releases())
        sp = self.branch_box.sizePolicy()
        sp.setRetainSizeWhenHidden(True)
        self.branch_box.setSizePolicy(sp)
        tabs.addWidget(self.branch_box)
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
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._version_menu)
        rl.addWidget(self.table)
        self.empty_lbl = QLabel()
        self.empty_lbl.setObjectName("muted")
        self.empty_lbl.setWordWrap(True)
        rl.addWidget(self.empty_lbl)
        self.pages.addWidget(rel)

        self.hist = QTableWidget(0, 6)
        self.hist.setHorizontalHeaderLabels(["When", "Version", "Result", "Link", "By", "Details"])
        self.hist.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.hist.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)
        self.hist.verticalHeader().hide()
        self.hist.setShowGrid(False)
        self.hist.setFocusPolicy(Qt.NoFocus)
        self.hist.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.hist.setSelectionMode(QAbstractItemView.NoSelection)
        self.hist.cellDoubleClicked.connect(self._show_changes)
        self.hist.setContextMenuPolicy(Qt.CustomContextMenu)
        self.hist.customContextMenuRequested.connect(self._history_menu)
        self.pages.addWidget(self.hist)
        box.addWidget(self.pages, 1)
        outer.addWidget(self.list_box, 1)
        self._show_tab(0)

        state.releases_changed.connect(self._maybe_reload)
        state.history_changed.connect(self._maybe_reload)
        state.boards_changed.connect(lambda: self.board_id and self.show_board(self.board_id))
        state.team_changed.connect(lambda: self.board and (self.find_workspace_build(), self._update_buttons()))

    # ------------------------------------------------------------------ layout
    def _show_tab(self, i: int) -> None:
        self.pages.setCurrentIndex(i)
        self.branch_box.setVisible(i == 0 and self.branch_box.count() > 2)
        for j, b in enumerate((self.tab_versions, self.tab_history)):
            b.setObjectName("tabOn" if i == j else "tabOff")
            b.style().unpolish(b)
            b.style().polish(b)

    # ------------------------------------------------------------------ data
    def _place_art(self) -> None:
        art = getattr(self, "_big_art", None)
        if art is not None:
            hb = self.hero_box
            h = max(120, hb.height() - 24)   # the whole board, inside the panel
            w = min(round(h * 1.7), max(200, hb.width() // 2 - 40))
            art.setFixedSize(w, h)
            art.move(hb.width() - w - 28, (hb.height() - h) // 2)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place_art()

    @property
    def board(self):
        return self.state.board(self.board_id) if self.board_id else None

    def show_board(self, board_id: str) -> None:
        self.board_id = board_id
        b = self.board
        if b is None:
            self.back.emit()
            return
        # a big board on the right of the panel, all of it visible, behind the text
        old = getattr(self, "_big_art", None)
        if old is not None:
            old.deleteLater()
        art = BoardArt(b, 420, 250)
        art.setParent(self.hero_box)
        art.lower()
        art.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._big_art = art
        self._place_art()
        art.show()
        self.title.setText(b.name)
        bits = [b.description] if b.description else []
        bits.append(f"<a style='color:{theme.P.muted}; text-decoration:none' "
                    f"href='https://github.com/{b.repo}'>{b.repo}</a>")
        if b.mcu:
            bits.append(b.mcu)
        self.subtitle.setText("  ·  ".join(bits))
        self.find_workspace_build()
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
        cur = self.state.current(b.id)   # resolved: a tagged build reads as its tag
        P = theme.P
        text, key = board_chip(self.state, b.id)   # same words as the board's tile
        bg, fg = theme.chip_colors(key)
        self.pill.setText(text)
        if key in ("ok", "na", ""):   # like the tile: colour is kept for problems, the rest is plain text
            self.pill.setStyleSheet(f"QLabel {{ background:transparent; color:{P.muted}; border:none; "
                                    "padding:0; font-size:%spt; }" % theme.BODY)
        else:
            self.pill.setStyleSheet(f"QLabel {{ background:{bg}; color:{fg}; border:1px solid transparent; "
                                    "border-radius:3px; padding:0 11px; font-size:%spt; font-weight:600; }" % theme.SMALL)
        self.pill.setFixedHeight(24)
        note = self._bootloader_note()
        self.bl_lbl.setText(note)
        self.bl_row.setVisible(bool(note))
        rep = self.state.reported.get(b.id)
        presence = self.state.presence(b.id)
        bold = f"color:{P.fg}; font-weight:600"
        if rep:
            text = (f"<span style='color:{theme.GOOD}'>●</span>&nbsp;<span style='color:{P.muted}'>Running</span>"
                    f"&nbsp;<span style='{bold}'>{rep.version}</span>")
            tip = (f"Build {rep.commit}" + (" with uncommitted changes" if rep.dirty else "")) if rep.commit else ""
            if self.state.off_tool(b.id):
                text += (f"<span style='color:{theme.BAD}'>&nbsp;&nbsp;not what the records say"
                         f"{f' ({self.state.describe(cur)[0]})' if cur else ''}</span>"
                         f"&nbsp;&nbsp;<a href='record' style='color:{theme.accent_text()}; "
                         f"text-decoration:none'>Record it</a>")
        elif cur:
            # the pill already says what kind of local build it is: here the base commit and branch
            name, tip, _state = self.state.describe(cur)
            build = LocalBuild.loads(cur.build)
            if cur.tag.startswith("local:"):
                shown = build.short if build and build.commit else "File"
                if build and build.branch:
                    tip = f"On {build.branch}" + (f"\n{tip}" if tip else "")
            else:
                shown = name
            offline = presence == "offline"
            text = (("<span style='color:%s'>○</span>&nbsp;" % P.muted if offline else "")
                    + f"<span style='{bold}'>{shown}</span>"
                    f"<span style='color:{P.muted}'>&nbsp;&nbsp;programmed {ago(cur.finished_at)}</span>")
            tip = "\n".join(x for x in (tip, f"Programmed by {cur.user or '?'}") if x)
        else:
            text, tip = f"<span style='color:{P.muted}'>Nothing programmed yet</span>", ""
        self.current_lbl.setText(text)
        self.current_lbl.setToolTip(tip)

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
        releases = self.state.visible_releases(b.id)
        self._fill_branches(releases)
        branch = self.branch_box.currentData() or ""
        if branch:
            releases = [r for r in releases if r.kind == "release" or r.branch == branch]
        cur = self.state.current(b.id)
        in_pkgs = {}   # commit or tag -> names of the packages that use it
        for package in self.state.packages.packages:
            want = package.wanted(b.id)
            rel = self.state.find_release(b.id, want) if want else None
            if rel is not None:
                in_pkgs.setdefault(rel.commit or rel.tag, []).append(package.name)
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
            pk = in_pkgs.get(r.commit or r.tag)
            if pk:
                tags.append(f"In {pk[0]}" + (f" +{len(pk) - 1}" if len(pk) > 1 else ""))
            if r.checks:
                tags.insert(0, CHECKS_TEXT[r.checks])
            elif not asset:
                tags.append("No file")
            title = r.tag if r.name in ("", r.tag) else f"{r.tag}   {r.name}"
            items = [
                QTableWidgetItem(title),
                QTableWidgetItem(_when_col(r)),
                QTableWidgetItem(_first_line(r.body)),
                QTableWidgetItem("  ·  ".join(tags)),
            ]
            items[0].setData(Qt.UserRole, r.tag)
            f = items[0].font()
            f.setBold(r.kind == "release")   # tags stand out from plain commit builds
            items[0].setFont(f)
            for it in items[1:]:
                it.setForeground(QColor(theme.P.muted))
            items[3].setForeground(QColor(theme.BAD if r.checks in (BUILD_FAILED, CHECKS_FAILED)
                                          else theme.P.muted if r.checks == NOT_BUILT else theme.accent_text()))
            if r.kind == "build":
                tip = r.tooltip
            else:
                tip = ((r.tooltip + "\n" if r.commit else "") 
                       + "\n" + (r.body or "No release notes.") + "\n\nFiles: "
                       + (", ".join(a.name for a in r.assets) or "none"))
            for it in items:
                it.setToolTip(tip)
            if r.checks:
                tip = CHECKS_TIP[r.checks] + "\n" + tip
            if not asset:
                for it in items[:3]:
                    it.setForeground(QColor(theme.P.muted))   # failed builds stay readable
            for c, it in enumerate(items):
                self.table.setItem(row, c, it)
        self.table.blockSignals(False)

        if b.id in self.state.loading:
            self.empty_lbl.setText("Checking GitHub…")
        elif b.id in self.state.release_errors and b.id in self.state.releases_saved:
            self.empty_lbl.setText("Offline. Builds as of "
                                   + when(self.state.releases_saved[b.id]) + ".")
        elif b.id in self.state.release_errors:
            self.empty_lbl.setText("Couldn't load versions: " + self.state.release_errors[b.id])
        elif not releases:
            self.empty_lbl.setText(f"No builds of {b.repo}.")
        else:
            self.empty_lbl.setText("")
        self.empty_lbl.setVisible(bool(self.empty_lbl.text()))

        if releases:
            want = selected_tag or (latest.tag if latest else releases[0].tag)
            idx = next((i for i, r in enumerate(releases) if r.tag == want), 0)
            self.table.selectRow(idx)
        self._selection_changed()

    def _fill_branches(self, releases) -> None:
        """Branches with builds, most recently built first; keeps the choice while it exists."""
        names = []
        for r in releases:   # newest first
            if r.kind == "build" and r.branch and r.branch not in names:
                names.append(r.branch)
        want = self.branch_box.currentData() or ""
        have = [self.branch_box.itemData(i) for i in range(self.branch_box.count())]
        if have != [""] + names:
            self.branch_box.blockSignals(True)
            self.branch_box.clear()
            self.branch_box.addItem("All branches", "")
            for n in names:
                self.branch_box.addItem(n, n)
            self.branch_box.setCurrentIndex(max(0, self.branch_box.findData(want)))
            self.branch_box.blockSignals(False)
        self.branch_box.setVisible(self.pages.currentIndex() == 0 and len(names) > 1)

    def _fill_history(self) -> None:
        recs = self.state.history.for_board(self.board_id)
        self.hist.setRowCount(len(recs))
        for i, r in enumerate(recs):
            name, tip, _st = self.state.describe(r)
            vals = [
                when(r.finished_at), name,
                "Verified" if r.success else "Failed", LINK_NAMES.get(r.transport, r.transport),
                r.user, r.message,
            ]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if c == 2:
                    it.setForeground(QColor(theme.GOOD if r.success else theme.BAD))
                elif c != 1:
                    it.setForeground(QColor(theme.P.muted))
                if c == 4:
                    it.setToolTip(f"{r.user} on {r.host}")
                if c == 1:
                    it.setToolTip((tip + "\n" if tip else "") + f"SHA-256 {r.sha256}")
                    it.setData(Qt.UserRole, r.uid)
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

    def allowed(self, perm: str) -> bool:
        """Whether the team role allows it; says which role is needed when it doesn't."""
        if self.state.can(perm):
            return True
        self.state.message.emit("Requires the Programmer role." if perm == "program" else "Requires the Admin role.")
        return False

    def _update_buttons(self) -> None:
        busy = self.run is not None
        r = self._selected_release()
        b = self.board
        cur = self.state.current(b.id) if b else None
        has_file = bool(r and b and r.pick_asset(b.asset))
        self.flash_btn.setEnabled(not busy and has_file)
        if r and not has_file:
            self.flash_btn.setToolTip(CHECKS_TIP.get(r.checks) or f"{r.tag} has no firmware file attached on GitHub.")
        else:
            self.flash_btn.setToolTip("")
        if r and cur and cur.tag == r.tag:
            self.flash_btn.setText(f"Reprogram {r.tag}")
        elif r:
            self.flash_btn.setText(f"Program {r.tag}")
        else:
            self.flash_btn.setText("Program")
        self.local_btn.setEnabled(not busy)
        can_program, admin = self.state.can("program"), self.state.can("admin")
        self.flash_btn.setVisible(can_program)
        self.local_btn.setVisible(can_program)
        if not can_program:
            self.file_link.hide()
        self.bl_link.setVisible(can_program)
        self.edit_link.setVisible(admin)
        self.tag_btn.setVisible(admin and bool(r and r.kind == "build"))
        signed_in = bool(self.state.settings.github_token)
        self.tag_btn.setEnabled(not busy and signed_in and bool(r and r.taggable))
        if r and r.kind == "build" and not r.taggable:
            self.tag_btn.setToolTip(CHECKS_TIP[r.checks] + " Only builds that pass every check can be tagged.")
        else:
            self.tag_btn.setToolTip("Publish this build as a GitHub release, e.g. v2.1"
                                    if signed_in else "Requires GitHub sign-in (Settings)")
        self.refresh_btn.setEnabled(not busy)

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

    def _older_than_board(self, release: Release) -> bool:
        """Whether `release` was built before what the board runs, by build order (tags, commit
        hashes and dates don't compare as version numbers). False when either isn't known."""
        b = self.board
        have = self.state.version_on_car(b.id)
        cur = self.state.find_release(b.id, have) if have else None
        if cur is None or (cur.commit and cur.commit == release.commit):
            return False
        order = self.state.releases.get(b.id) or []   # newest first, by build time
        try:
            return order.index(release) > order.index(cur)
        except ValueError:
            return False

    def _program(self, what: str, release: Release | None, make_run, ask_note: bool = False,
                 extra: list[str] | None = None) -> None:
        """Ask, then program in the same dialog. make_run(note) builds the FlashRun."""
        b = self.board
        cur = self.state.current(b.id)
        notes = []   # amber notes: worth a second look, not errors
        if release and self._older_than_board(release):
            on_board = self.state.version_on_car(b.id) or (cur.tag if cur else "")
            notes.append(f"Older than the build on the board ({on_board}).")
        if release and release.checks == CHECKS_FAILED:
            notes.append("Checks failed on GitHub.")
        elif release and release.checks == CHECKS_RUNNING:
            notes.append("Checks still running on GitHub.")
        if release and release.kind == "build":
            notes.append("Untagged build.")
        elif release and release.prerelease:
            notes.append("Pre-release.")
        if release is None and not any(x.startswith("Local build") for x in extra or []):
            notes.append("Local build, not built by GitHub.")
        warn = "\n".join(notes + (extra or []))

        def start(note: str):
            run = make_run(note)
            if run is not None:
                self._start(run)
            return run

        ProgramSheet(what, b.name, start, parent=self, warn=warn, ask_note=ask_note).exec()

    def _link_ok(self) -> bool:
        b, t = self.board, self.state.settings.transport
        if self.state.settings.backend == "simulated" or b.supports(t):
            return True
        notify(self, f"{b.name} can't use {_label_of(TRANSPORTS, t).split(' (')[0]}",
               "It can be programmed over " + ", ".join(_label_of(TRANSPORTS, x).split(" (")[0] for x in b.links)
               + ". Change the link in Settings.")
        return False

    def _flash_selected(self) -> None:
        if not self.allowed("program"):
            return
        r = self._selected_release()
        b = self.board
        if not r or not b or self.run or not self._link_ok():
            return
        asset = r.pick_asset(b.asset)
        if not asset:
            notify(self, "No firmware file", f"{r.tag} has no .srec or .zip file attached to program.")
            return
        self._program(r.tag, r, lambda _note: FlashRun(b, self.state.settings, self.state.history, release=r,
                                                       asset=asset))

    def _record_external(self) -> None:
        """Someone programmed the board without the app (an ST-Link from the IDE): add what the
        board reports to the history, so the team's records match the car again."""
        b = self.board
        rep = self.state.reported.get(b.id) if b else None
        if not rep:
            return
        sheet = Sheet(f"Record {rep.version} on the {b.name}?", parent=self, width=480)
        sheet.button("Cancel", sheet.reject)
        sheet.button("Record", sheet.accept, primary=True)
        if sheet.exec() != QDialog.Accepted:
            return
        what = rep.version + (f" (build {rep.commit}{', uncommitted changes' if rep.dirty else ''})"
                              if rep.commit else "")
        self.state.history.record(b.id, rep.version, "", "", EXTERNAL, EXTERNAL, True,
                                  f"Programmed outside the app. Recorded from the board's report: {what}")
        self.state.history_changed.emit(b.id)
        self.state.sync()

    def _version_menu(self, pos) -> None:
        row = self.table.rowAt(pos.y())
        if row < 0:
            return
        self.table.selectRow(row)
        r, b = self._selected_release(), self.board
        if not r or not b:
            return
        m = QMenu(self)
        theme.round_menu(m)
        prog = m.addAction(self.flash_btn.text(), self._flash_selected)
        prog.setEnabled(self.flash_btn.isEnabled())
        prog.setVisible(self.state.can("program"))
        car_name, car_commit = self._car_commit()
        if car_commit and r.commit and car_commit != r.commit:
            m.addAction(f"Changes since {car_name} (on the car)", lambda: _open(
                f"https://github.com/{b.repo}/compare/{car_commit}...{r.commit}"))
        m.addSeparator()
        if r.html_url:
            m.addAction("Open on GitHub", lambda: _open(r.html_url))
        if r.commit:
            m.addAction("Copy build hash", lambda: QGuiApplication.clipboard().setText(r.commit))
        m.exec(self.table.viewport().mapToGlobal(pos))

    def _car_commit(self) -> tuple[str, str]:
        """(name, commit) of what's on the board: a GitHub build's commit, or the commit a local
        build was made on top of."""
        b = self.board
        name = self.state.version_on_car(b.id) if b else None
        if not name:
            return "", ""
        rel = self.state.find_release(b.id, name)
        if rel is not None and rel.commit:
            return rel.tag, rel.commit
        cur = self.state.history.current(b.id)
        build = LocalBuild.loads(cur.build) if cur else None
        return (name, build.commit) if build and build.commit else (name, "")

    def _history_menu(self, pos) -> None:
        row = self.hist.rowAt(pos.y())
        item = self.hist.item(row, 1) if row >= 0 else None
        rec = next((x for x in self.state.history.for_board(self.board_id)
                    if item and x.uid == item.data(Qt.UserRole)), None)
        if rec is None:
            return
        name, _tip, _st = self.state.describe(rec)
        m = QMenu(self)
        theme.round_menu(m)
        again = m.addAction(f"Program {name} again", lambda: self._program_again(rec))
        again.setEnabled(self.run is None and self._again_source(rec) is not None)
        build = LocalBuild.loads(rec.build)
        if build and (build.diff or build.note or build.untracked):
            m.addAction("Show changes", lambda: self._show_changes(row, 1))
        m.addSeparator()
        m.addAction("Copy SHA-256", lambda: QGuiApplication.clipboard().setText(rec.sha256))
        m.exec(self.hist.viewport().mapToGlobal(pos))

    def _again_source(self, rec):
        """What to program to put a past version back: a GitHub build, or a kept file."""
        b = self.board
        rel = self.state.find_release(b.id, rec.tag) if b and not rec.tag.startswith("local:") else None
        if rel is not None and rel.pick_asset(b.asset):
            return rel
        build = LocalBuild.loads(rec.build)
        # local builds' files are kept in the shared repo; a GitHub build's only if a package kept it
        if build and build.image and (self.state._kept(build.image)
                                      or (self.state.shared and build.source != "ci")):
            return build
        return None

    def _program_again(self, rec) -> None:
        """Roll back (or forward) to a version from the history, e.g. the one before a test."""
        b, src = self.board, self._again_source(rec)
        if not b or src is None or self.run or not self._link_ok():
            return
        if isinstance(src, Release):
            asset = src.pick_asset(b.asset)
            self._program(src.tag, src, lambda _n: FlashRun(b, self.state.settings, self.state.history,
                                                             release=src, asset=asset))
            return
        name, _tip, _st = self.state.describe(rec)

        def make(_note: str):
            return FlashRun(b, self.state.settings, self.state.history, build=src,
                            tag=rec.tag if not rec.tag.startswith("local:") else None,
                            fetch=lambda: self.state.fetch_binary(src.image))
        self._program(name, None, make)

    def find_workspace_build(self) -> None:
        """Look for the newest build in the board's workspace (on opening the page, and whenever
        the app comes back to the front, e.g. after building in VS Code)."""
        b = self.board
        found = latest_build(self.state.settings.workspaces.get(b.id)) if b else None
        self.ws_build = found
        if found:
            built = datetime.fromtimestamp(found.stat().st_mtime).astimezone()
            self.local_btn.setText("Program your build")
            self.local_btn.setToolTip(f"{found.name}, built {ago(built)}\n{found}")
        else:
            self.local_btn.setText("Program a local build")
            self.local_btn.setToolTip("Program a build file (Ctrl+O). Files can also be dropped on this page.")
        self.file_link.setVisible(bool(found) and self.state.can("program"))

    def _flash_local(self, path: Path | None = None) -> None:
        if not self.allowed("program"):
            return
        b = self.board
        if not b or self.run or not self._link_ok():
            return
        built = None
        if path is not None and Path(path).exists():
            built = datetime.fromtimestamp(Path(path).stat().st_mtime).astimezone()
        else:
            path, _ = QFileDialog.getOpenFileName(
                self, f"Build for {b.name}", self.state.settings.workspaces.get(b.id, ""),
                "Firmware (*.srec *.s19 *.s37 *.mot *.hex *.elf);;All files (*)"
            )
        if not path:
            return
        try:   # which commit it came from, or which CI build it is
            build = inspect(Path(path), self.state.releases.get(b.id))
        except ImageError as exc:
            notify(self, "Can't read that file", str(exc))
            return
        rel = next((r for r in self.state.releases.get(b.id) or [] if build.source == "ci" and r.commit == build.commit),
                   None)
        name = rel.tag if rel else ("this local build" if build.source == "local" else Path(path).name)

        def make(note: str):
            build.note = note
            if build.source != "ci":   # keep the exact file, so a package saved later can restore it
                self.state.save_binary(build.image, Path(path))
            return FlashRun(b, self.state.settings, self.state.history, local_file=Path(path), build=build,
                            tag=rel.tag if rel else None)

        stale = built is not None and datetime.now().astimezone() - built > timedelta(minutes=30)
        extra = [f"Built {when(built)}."] if stale else []
        if self.state.settings.transport == "stlink":
            from ..image import bootloader_clash, load
            try:
                if bootloader_clash(load(Path(path))):
                    extra.insert(0, "Starts at 0x08000000: replaces the bootloader. CAN programming needs "
                                    "the bootloader installed again.")
            except ImageError:
                pass
        other = owner_board(Path(path), build.image, b, self.state.boards, self.state.releases)
        if other is not None:   # e.g. the dash's build dropped on the VCU
            extra.insert(0, f"Possibly the wrong board: this file matches {other.name}.")
        if rel is None and build.source == "local" and build.commit:   # say what it's built on
            extra.insert(0, f"Local build of {build.short}"
                         + (f" on {build.branch}" if build.branch else "")
                         + (", uncommitted changes." if build.dirty else "."))
        self._program(name, rel, make, ask_note=build.source == "unknown",   # rel: a file matched to a GitHub build
                      extra=extra)

    def _show_changes(self, row: int, _col: int) -> None:
        item = self.hist.item(row, 1)
        uid = item.data(Qt.UserRole) if item else None
        rec = next((r for r in self.state.history.for_board(self.board_id) if r.uid == uid), None)
        build = LocalBuild.loads(rec.build) if rec else None
        if not build or not (build.diff or build.note or build.untracked):
            return
        sheet = Sheet(f"Changes on top of {build.short}" if build.commit else "Note", parent=self, width=760)
        if build.note:
            sheet.add(QLabel(build.note))
        if build.diff or build.untracked:
            view = QPlainTextEdit(build.diff + ("\nNew files not in git: " + ", ".join(build.untracked)
                                                if build.untracked else ""))
            view.setReadOnly(True)
            view.setLineWrapMode(QPlainTextEdit.NoWrap)
            view.setMinimumHeight(380)
            sheet.add(view)
        sheet.button("Close", sheet.accept, primary=True)
        sheet.exec()

    def _tag_selected(self) -> None:
        if not self.allowed("admin"):
            return
        r, b = self._selected_release(), self.board
        if not r or not r.taggable or not b:
            return
        sheet = Sheet(f"Tag {r.tag} as a release", parent=self, width=480)
        box = Section()
        name = box.row("name", "Name", QLineEdit())
        name.setText(_next_version(self.state.releases.get(b.id)))   # the next patch number, ready to edit
        name.selectAll()
        sheet.add(box)
        sheet.button("Cancel", sheet.reject)
        sheet.button("Tag", sheet.accept, primary=True)
        if sheet.exec() != QDialog.Accepted or not name.text().strip():
            return
        tag = name.text().strip().replace(" ", "-")

        def work():
            gh = GitHubClient(self.state.settings.github_token)
            files = [(a.name, gh.download(b.repo, r, a)) for a in r.assets]
            return gh.create_release(b.repo, r, tag, files)

        def done(_rel):
            self.state.message.emit(f"{r.tag} is now {tag}")
            self.state.refresh_releases(b.id)

        self.tag_btn.setEnabled(False)
        self.state._run(work, done, lambda exc: (notify(self, "Couldn't tag the build", str(exc)),
                                                 self._update_buttons()))

    def _bootloader_note(self) -> str:
        """Amber note when the board needs its bootloader installed or updated, else ""."""
        kind, bl = self.state.bootloader_state(self.board_id)
        if kind == "none":
            return "No bootloader installed."
        if kind == "outdated":
            return f"Older bootloader than {bl.file}."
        return ""

    def _install_bootloader(self) -> None:
        if not self.allowed("program"):
            return
        from .workers import BootloaderRun

        b, st = self.board, self.state
        if not b or self.run or st.busy():
            return

        def start(_note: str):
            run = BootloaderRun(b, st.settings, st.history, st.bootloaders, st.fetch_binary)
            self._start(run)
            return run

        kind, bl = st.bootloader_state(b.id)
        last = st.history.last_bootloader(b.id)
        if last is not None:
            have = f"{last.tag.split(':', 1)[1]}, {last.started_at.astimezone():%d %b %Y}" + \
                (f" by {last.user}" if last.user else "")
        else:
            have = "Not installed by this app" if kind == "unknown" else "None"
        dev = st.board_device(b.id)
        from ..bootloaders import FAMILIES
        info = [("Installed", have),
                ("Chip", FAMILIES.get(dev, "Read at install") if dev is not None else "Read at install"),
                ("Latest file", bl.file if bl else "None for this chip"),
                ("CAN IDs", f"0x{b.can.tx_id:X} / 0x{b.can.rx_id:X}")]
        go = {"none": "Install", "outdated": "Update"}.get(kind, "Reinstall")
        ProgramSheet("", b.name, start, parent=self, title=f"{b.name} bootloader", info=info,
                     go=go, done="Installed and verified.",
                     warn="Installing erases the whole chip, including the application.").exec()

    def _start(self, run: FlashRun) -> None:
        """Run it in the background; the programming dialog shows the progress."""
        self.run = run
        run.signals.finished.connect(self._on_finished)
        run.setAutoDelete(False)
        self._update_buttons()
        self.state.pool.start(run)

    def _on_finished(self, ok: bool, msg: str) -> None:
        board_id = self.run.board.id if self.run else self.board_id
        self.run = None
        self._update_buttons()
        self.state.history_changed.emit(board_id)
        self.state.message.emit(msg)
        self.state.sync()  # share the result with the team
        if ok:   # ask the board what it runs now, once it has booted, rather than in up to 10 s
            QTimer.singleShot(2000, self.state.probe)

    def _go_back(self) -> None:
        if self.run:
            notify(self, "Programming in progress", "Finish or cancel it first.")
            return
        self.back.emit()

    def restyle(self) -> None:
        if self.board_id:
            self.show_board(self.board_id)

    def busy(self) -> bool:
        return self.run is not None
