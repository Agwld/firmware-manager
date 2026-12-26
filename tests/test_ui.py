"""Smoke tests: the windows build and the main flows work with the simulated flasher."""

from pathlib import Path

import pytest

pytest.importorskip("PySide6")

from firmware_manager.config import Settings, load_boards
from firmware_manager.github import parse_releases
from firmware_manager.history import History
from firmware_manager.packages import Package, PackageStore


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    from firmware_manager.ui import state as state_mod
    from firmware_manager.ui.main_window import MainWindow
    from firmware_manager.ui.state import AppState

    from firmware_manager.libraries import LibraryStore
    from firmware_manager.team import TeamStore

    monkeypatch.setattr(state_mod.AppState, "refresh_releases", lambda self, board_id=None: None)
    monkeypatch.setattr(state_mod.AppState, "refresh_libraries", lambda self: None)
    st = AppState(settings=Settings(backend="simulated", state_repo=""), history=History(tmp_path / "h.db"),
                  packages=PackageStore(tmp_path / "s.json"), boards=load_boards(),
                  libraries=LibraryStore(tmp_path / "libs.json"), team=TeamStore(tmp_path / "team.json"))
    st.releases["vcu"] = parse_releases([{
        "tag_name": "v1.0.0", "name": "First", "published_at": "2026-01-01T00:00:00Z", "body": "notes",
        "assets": [{"name": "VCU.srec", "size": 10, "url": "u", "browser_download_url": ""}],
    }])
    st.releases["dash"] = []
    w = MainWindow(st)
    qtbot.addWidget(w)
    w.show()
    return w


def test_home_has_a_tile_per_board(window):
    assert set(window.home.tiles) == {"vcu", "dash"}
    assert window.home.tiles["vcu"].chip() == ("No bootloader", "local")   # brand new: nothing recorded
    assert not window.home.rail.overflowing  # two boards sit centred
    assert not window.home.next_btn.isVisible()


def test_open_board_and_flash_local_file(window, qtbot, srec, monkeypatch):
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    window.open_board("vcu")
    page = window.page
    assert page.table.rowCount() == 1
    assert page.flash_btn.isEnabled()

    fw = srec()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(fw), ""))
    monkeypatch.setattr(page, "_program", lambda what, rel, make, ask_note=False, **k: page._start(make("")))
    monkeypatch.setattr("firmware_manager.ui.board_page.notify", lambda *a, **k: None)
    page._flash_local()
    qtbot.waitUntil(lambda: page.run is None, timeout=20000)
    cur = window.state.history.current("vcu")
    assert cur and cur.tag == f"local:{Path(fw).name}"
    assert page.pill.text() == "Unknown source"  # no repo next to it, matches no CI build
    assert window.home.recent.grid.count() == 6  # one row in Recent flashes


def test_car_state_against_packages(window):
    st = window.state
    panel = window.home.target
    assert panel.name.text() == "No packages"
    s = st.packages.upsert(Package(id="", name="FSG Endurance", versions={"vcu": "v1.0.0"}))
    st.packages.active_id = s.id
    st.packages_edited()
    assert panel.name.text() == "Changed since FSG Endurance"
    assert panel.load_btn.text() == "Back to FSG Endurance"
    assert window.footer.target.text() == ""   # shown once, in the panel, not again in the footer
    st.history.record("vcu", "v1.0.0", "VCU.srec", "x", "can", "simulated", True)
    st.history_changed.emit("vcu")
    assert panel.name.text() == "FSG Endurance" and panel.sub.text() == "The car matches this package"


def test_planner_offers_local_builds_from_testing(window):
    from firmware_manager.localbuild import LocalBuild
    from firmware_manager.ui.dialogs import PackageEditor

    st = window.state
    st.history.record("vcu", "local:abc1234", "VCU.srec", "x", "usb", "simulated", True,
                      build=LocalBuild("local", "abc1234" + "0" * 33, "main", True, image="f" * 64).dumps())
    builds = st.local_builds()
    assert builds["vcu"][0][0] == "image:" + "f" * 64
    assert builds["vcu"][0][1].startswith("Local build on abc1234")
    dlg = PackageEditor(Package(id="", name=""), st.boards, st.releases, window, builds)
    c = dlg.combos["vcu"]
    c.setCurrentIndex(c.findData("image:" + "f" * 64))
    for other in dlg.combos.values():
        if not other.currentData() and other.count() > 1:
            other.setCurrentIndex(1)
    dlg.name.setText("Track day")
    dlg._save()
    assert dlg.package.labels["vcu"].startswith("Local build on abc1234")
    st.packages.upsert(dlg.package)
    assert not st.differs(dlg.package) or "vcu" not in st.differs(dlg.package)


def test_package_flash_brings_board_in_line(window, qtbot, monkeypatch, srec):
    from firmware_manager.ui.batch import BatchFlashDialog

    s = window.state.packages.upsert(Package(id="", name="FSG Endurance", versions={"vcu": "v1.0.0"}))
    fw = srec()
    monkeypatch.setattr("firmware_manager.ui.workers.GitHubClient.download", lambda *a, **k: fw)
    dlg = BatchFlashDialog(window.state, s, window)
    assert dlg.go_btn.isEnabled()
    dlg._start()
    qtbot.waitUntil(lambda: not dlg.busy(), timeout=20000)
    assert dlg.results["vcu"] == "ok", dlg.results
    assert window.state.history.current("vcu").tag == "v1.0.0"
    assert window.home.target.sub.text() == "The car matches this package"
    assert window.state.packages.active_id == s.id   # loading it makes it the one "changed since" refers to


def test_carousel_when_boards_overflow(window, qtbot):
    from firmware_manager.config import Board, CanIds, can_pair_for_node

    extra = [Board(id=f"b{i}", name=f"Board {i}", repo=f"x/b{i}",
                   can=CanIds(*can_pair_for_node(2 + i))) for i in range(6)]
    window.state.boards = window.state.boards + extra
    window.state.boards_changed.emit()
    qtbot.waitUntil(lambda: window.home.rail.overflowing)
    assert window.home.next_btn.isVisible()
    assert window.home.count.text().endswith("of 8")


def test_mode_switch(window):
    from firmware_manager.ui import theme

    window.set_mode("light")
    assert theme.P.name == "light" and window.state.settings.theme == "light"
    window.set_mode("dark")
    assert theme.P.name == "dark"


def test_board_dialog_assigns_can_ids_itself(window):
    from firmware_manager.config import can_pair_for_node
    from firmware_manager.ui.dialogs import BoardDialog

    dlg = BoardDialog(None, list(window.state.boards), window)
    assert not hasattr(dlg, "slot") and not hasattr(dlg, "pins")   # nothing CAN-related to fill in
    dlg.name.setText("Pedal box")
    dlg.repo.setText("sufst/pedal-box")
    dlg._save()
    used = {(b.can.tx_id, b.can.rx_id) for b in window.state.boards}
    assert (dlg.result_board.can.tx_id, dlg.result_board.can.rx_id) not in used
    assert (dlg.result_board.can.tx_id, dlg.result_board.can.rx_id) == can_pair_for_node(2)


def test_settings_only_show_fields_for_the_link(window):
    from firmware_manager.ui.dialogs import SettingsDialog

    dlg = SettingsDialog(window.state.settings, window)
    dlg.show()
    assert dlg.can_device.isVisible() and not dlg.serial_port.isVisible() and not dlg.net_address.isVisible()
    assert not dlg.can_custom.isVisible()
    assert [b.text() for b in dlg.link.buttons.values()] == ["CAN", "USB", "Serial", "OTA", "ST-Link"]
    dlg.link.set("rs232", emit=True)
    assert dlg.serial_port.isVisible() and not dlg.can_device.isVisible()
    dlg.link.set("net", emit=True)
    assert dlg.ota_kind.isVisible() and dlg.net_address.isVisible()
    dlg.ota_kind.set("cellular", emit=True)
    assert not dlg.net_address.isVisible() and dlg.cell_note.isVisible()
    dlg.link.set("usb", emit=True)
    assert dlg.usb_note.isVisible() and not dlg.serial_port.isVisible()
    dlg.link.set("can", emit=True)
    dlg.can_device.setCurrentIndex(dlg.can_device.findData("__other__"))
    assert dlg.can_custom.isVisible()
    dlg.can_custom.setText("socketcan_x")
    assert dlg.apply().can_device == "socketcan_x"


def test_github_account_row(window, monkeypatch):
    from firmware_manager.ui.dialogs import SettingsDialog

    monkeypatch.setattr(Settings, "save", lambda self: None)
    dlg = SettingsDialog(window.state.settings, window)
    dlg.show()
    assert dlg.sign_in_btn.isVisible() and not dlg.sign_out_btn.isVisible()
    dlg._signed_in("tok", "adam")
    assert dlg.account_lbl.text() == "@adam" and dlg.sign_out_btn.isVisible()
    assert not dlg.sign_in_btn.isVisible()
    dlg._sign_out()
    assert window.state.settings.github_token == "" and dlg.sign_in_btn.isVisible()


def test_package_flash_skips_boards_that_are_not_connected(window, qtbot, monkeypatch, srec):
    from firmware_manager.ui.batch import BatchFlashDialog

    window.state.releases["dash"] = window.state.releases["vcu"]
    s = window.state.packages.upsert(Package(id="", name="FSG Endurance", versions={"vcu": "v1.0.0", "dash": "v1.0.0"}))
    fw = srec()
    monkeypatch.setattr("firmware_manager.ui.workers.GitHubClient.download", lambda *a, **k: fw)
    monkeypatch.setenv("SUFST_FM_SIM_OFFLINE", "dash")
    dlg = BatchFlashDialog(window.state, s, window)
    assert dlg.windowTitle() == "Load the FSG Endurance package"
    dlg._start()
    qtbot.waitUntil(lambda: not dlg.busy(), timeout=30000)
    assert dlg.results == {"vcu": "ok", "dash": "offline"}
    assert dlg.status["dash"].text() == "Not connected"
    assert dlg.go_btn.text() == "Try 1 again" and dlg.go_btn.isEnabled()
    assert window.state.history.current("dash") is None  # nothing recorded for a board that never answered
    monkeypatch.delenv("SUFST_FM_SIM_OFFLINE")   # someone powers the dash up
    dlg.go_btn.click()
    qtbot.waitUntil(lambda: not dlg.busy() and len(dlg.results) == 2, timeout=30000)
    assert dlg.results == {"vcu": "ok", "dash": "ok"} and dlg.go_btn.text() == "Done"
    assert window.state.history.current("vcu").tag == "v1.0.0"


def test_cards_grow_with_the_window(window, qtbot):
    w0 = window.home.rail.cards[0].width()
    window.resize(2200, 1350)
    qtbot.waitUntil(lambda: window.home.rail.cards[0].width() > w0 * 1.4)


def test_shared_repo_only_in_developer_settings(window, qtbot):
    from firmware_manager.ui.dialogs import SettingsDialog

    dlg = SettingsDialog(window.state.settings, window)
    dlg.show()
    assert not dlg.state_repo.isVisible()
    assert dlg.account_sub.text() == "Sign in to GitHub to sync"
    from PySide6.QtCore import Qt

    for _ in range(19):
        qtbot.mouseClick(dlg.title_lbl, Qt.LeftButton)
    assert not dlg.state_repo.isVisible()
    qtbot.mouseClick(dlg.title_lbl, Qt.LeftButton)
    assert dlg.state_repo.isVisible()


def test_default_shared_repo(tmp_path, monkeypatch):
    from firmware_manager.config import DEFAULT_STATE_REPO

    monkeypatch.setenv("SUFST_FM_HOME", str(tmp_path))
    p = Settings.path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text('{"state_repo": ""}')
    assert Settings.load().state_repo == DEFAULT_STATE_REPO


def _probe(window, qtbot, monkeypatch, versions, offline=""):
    from firmware_manager.bus import discover

    monkeypatch.setenv("SUFST_FM_SIM_VERSIONS", versions)
    monkeypatch.setenv("SUFST_FM_SIM_OFFLINE", offline)
    st = window.state
    qtbot.waitUntil(lambda: not st._probing, timeout=5000)  # let the start-up probe finish first
    st.apply_probe(discover(st.settings, st.boards))


def test_board_answers_on_the_bus(window, qtbot, monkeypatch):
    _probe(window, qtbot, monkeypatch, "vcu=v1.0.0")
    st = window.state
    assert st.presence("vcu") == "online" and st.presence("dash") == "unknown"
    assert st.version_on_car("vcu") == "v1.0.0"
    assert st.off_tool("vcu")  # no record of flashing it, yet it runs v1.0.0
    assert window.home.tiles["vcu"].chip() == ("Unrecorded version", "failed")
    _probe(window, qtbot, monkeypatch, "vcu=v1.0.0", offline="vcu")
    assert st.presence("vcu") == "offline"  # answered before, silent now


def test_package_skips_boards_known_to_be_offline(window, qtbot, monkeypatch):
    from firmware_manager.ui.batch import BatchFlashDialog

    _probe(window, qtbot, monkeypatch, "vcu=v0.9.0")
    _probe(window, qtbot, monkeypatch, "vcu=v0.9.0", offline="vcu")
    s = window.state.packages.upsert(Package(id="", name="FSG Endurance", versions={"vcu": "v1.0.0"}))
    dlg = BatchFlashDialog(window.state, s, window)
    assert dlg.status["vcu"].text() == "Not connected" and not dlg.queue


def test_settings_list_only_plugged_in_adapters(window):
    from firmware_manager.bus import Adapter
    from firmware_manager.ui.dialogs import SettingsDialog

    dlg = SettingsDialog(window.state.settings, window, [Adapter("kvaser_canlib", 1, "Kvaser · channel 1")])
    dlg.show()
    items = [dlg.can_device.itemText(i) for i in range(dlg.can_device.count())]
    assert items == ["Kvaser · channel 1", "Other…"] and not dlg.can_channel.isVisible()
    s = dlg.apply()
    assert (s.can_device, s.can_channel) == ("kvaser_canlib", 1)
    dlg = SettingsDialog(window.state.settings, window, [])
    assert dlg.can_device.itemText(0) == "No adapter connected"


def test_dev_environment_opens_existing_workspace(window, tmp_path, monkeypatch):
    from firmware_manager import devenv
    from firmware_manager.ui.devenv_sheet import DevEnvSheet, open_dev_environment

    opened = []
    monkeypatch.setattr(devenv, "open_workspace", lambda p: opened.append(p))
    ws = tmp_path / "vcu"
    (ws / ".git").mkdir(parents=True)
    board = window.state.board("vcu")
    window.state.settings.workspaces["vcu"] = str(ws)
    open_dev_environment(board, window.state.settings, window)
    assert opened == [ws]
    sheet = DevEnvSheet(window.state.board("dash"), window.state.settings, window)
    assert sheet.folder.text().endswith("dash-firmware-STAG13") or sheet.folder.text()


def test_tools_and_libraries_page(window):
    from firmware_manager.libraries import LibraryInfo, Usage
    from firmware_manager.ui.libraries import LibraryRow

    st = window.state
    st.library_info = {"rtcan": LibraryInfo("abcdef1234", "Fix", "2026-12-01T00:00:00Z",
                                            [Usage("vcu", "lib/rtcan", "1111111", 3)])}
    window._nav("libraries")
    assert window.stack.currentWidget() is window.libraries
    st.libraries_changed.emit()
    from PySide6.QtCore import QCoreApplication, QEvent
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    rows = window.libraries.host.findChildren(LibraryRow)
    assert len(rows) == 2
    from PySide6.QtWidgets import QLabel
    texts = " | ".join(w.text() for w in window.libraries.host.findChildren(QLabel))
    assert "3 behind" in texts


def test_libraries_show_dbc_mismatches_and_unlisted_repos(window):
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QLabel, QPushButton

    from firmware_manager.libraries import LibraryInfo, Mismatch, Usage

    st = window.state
    st.library_info = {"can-defs": LibraryInfo(
        "abcdef1234", "Update CAN-S.dbc", "2026-10-25", [Usage("vcu", "lib/can-defs", "48b8828", 0, 4, "on the car"),
                                                         Usage("dash", "can-defs", "6e23d2f", 3, 0, "newest build")],
        [Mismatch((["vcu"], ["dash"]), ["Wheel_RPM (CAN-S): WHEEL_FL_RPM differ"])], True)}
    st.library_unlisted = {"lvgl/lvgl": ["dash"]}
    window._nav("libraries")
    st.libraries_changed.emit()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    texts = [w.text() for w in window.libraries.host.findChildren(QLabel)]
    joined = " | ".join(texts)
    assert "VCU ↔ Dashboard" in texts and "1 message differs" in joined   # one row per mismatch
    assert "Generated code" in texts and "Older than DBC" in joined
    assert "on the car  ·  48b8828" in texts and "4 unmerged" in joined
    assert "newest build  ·  6e23d2f" in texts and "3 behind" in joined
    assert any(t.startswith("lvgl/lvgl") for t in texts)
    add = [b for b in window.libraries.host.findChildren(QPushButton) if b.text() == "Add"]
    add[-1].click()
    assert st.libraries.get("lvgl").repo == "lvgl/lvgl" and not st.library_unlisted




def test_trackside_local_build(window, qtbot, monkeypatch, tmp_path):
    import subprocess
    from dataclasses import replace

    from PySide6.QtWidgets import QFileDialog

    from firmware_manager.image import hash_file, write_srec

    repo = tmp_path / "vcu-src"
    repo.mkdir()
    for args in (("init", "-q", "-b", "main"), ("config", "user.email", "t@e"), ("config", "user.name", "t")):
        subprocess.run(["git", "-C", str(repo), *args], check=True)
    (repo / "main.c").write_text("x\n")
    (repo / ".gitignore").write_text("*.srec\n")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "c"], check=True)
    sha = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    image = write_srec([(0x08010000, bytes(range(256)) * 8)], repo / "VCU.srec")

    window.open_board("vcu")
    page = window.page
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(image), ""))
    monkeypatch.setattr(page, "_program", lambda what, rel, make, ask_note=False, **k: page._start(make("")))
    page._note = ""
    monkeypatch.setattr("firmware_manager.ui.board_page.notify", lambda *a, **k: None)
    page._flash_local()
    qtbot.waitUntil(lambda: page.run is None, timeout=20000)
    st = window.state
    cur = st.history.current("vcu")
    assert cur.tag == f"local:{sha[:7]}" and sha in cur.build
    assert window.home.tiles["vcu"].chip() == ("Local build", "local")   # CI hasn't built it yet
    assert f"{sha[:7]}</span>" in page.current_lbl.text() and "On main" in page.current_lbl.toolTip()

    # CI builds the same commit: identical image, so it takes the build's name
    rel = st.releases["vcu"][0]
    build = replace(rel, tag="19/12/26-1", date_name="19/12/26-1", kind="build", commit=sha,
                    hashes={"VCU.srec": hash_file(image)})
    st.releases["vcu"] = [build]
    assert st.version_on_car("vcu") == "19/12/26-1"
    # ...and once tagged, the tag
    st.releases["vcu"] = [replace(build, tag="v1.1.0", kind="release")]
    assert st.version_on_car("vcu") == "v1.1.0"
    assert window.home.tiles["vcu"].chip() == ("Latest", "ok")

    # had CI produced a different binary, it would stay a local build, marked untrackable
    st.releases["vcu"] = [replace(build, hashes={"VCU.srec": "0" * 64})]
    assert window.home.tiles["vcu"].chip() == ("Untrackable build", "local")


def test_package_still_matches_after_the_build_is_tagged(window):
    from dataclasses import replace

    st = window.state
    base = st.releases["vcu"][0]
    build = replace(base, tag="3f9a2c1", kind="build", commit="3f9a2c1" + "0" * 33)
    st.releases["vcu"] = [build]
    st.history.record("vcu", "3f9a2c1", "VCU.srec", "x", "can", "simulated", True)
    st.packages.upsert(Package(id="", name="FSG Endurance", versions={"vcu": "3f9a2c1"}))
    package = st.packages.packages[0]
    assert st.entry_matches("vcu", "3f9a2c1") and not st.differs(package)
    st.releases["vcu"] = [replace(build, tag="v2.1", kind="release")]   # tagged later
    assert st.version_on_car("vcu") == "v2.1"
    assert not st.differs(package) and st.car_state()[0] == "matches"


def test_no_stray_windows_when_dialogs_open(window, qtbot):
    """Nothing but the sheet itself may appear as a window: a label shown before it was put in
    the sheet flashed up as a bare window on Windows."""
    from PySide6.QtCore import QEvent, QObject
    from PySide6.QtWidgets import QApplication

    shown = []

    class Spy(QObject):
        def eventFilter(self, o, e):
            if e.type() == QEvent.Show and o.isWidgetType() and o.isWindow():
                shown.append(type(o).__name__)
            return False

    spy = Spy()
    app = QApplication.instance()
    app.installEventFilter(spy)
    try:
        window.show()
        for open_, page in ((window.open_packages, window.packages), (window.open_history, window.history)):
            shown.clear()
            open_()   # full pages now: nothing opens as a window
            QApplication.processEvents()
            assert window.stack.currentWidget() is page and shown == [], shown
            window.go_home()
    finally:
        app.removeEventFilter(spy)


def test_program_dialog_shows_progress_in_place(window, qtbot, srec, monkeypatch):
    """Confirm and progress are one dialog: the safety box swaps for the progress and log in the
    same space, and the dialog stays open with a Done button when it's finished."""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QFileDialog

    from firmware_manager.ui.program_sheet import ProgramSheet

    window.open_board("vcu")
    page = window.page
    fw = srec()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(fw), ""))
    seen = {}

    def drive():
        sheet = next(w for w in window.findChildren(ProgramSheet) if w.isVisible())
        seen["title"] = sheet.title_lbl.text()
        seen["h0"] = sheet.height()
        sheet.go_btn.click()
        assert sheet.body_box.stack.currentIndex() == 1   # progress where the safety box was
        qtbot.waitUntil(lambda: sheet.ok is not None, timeout=20000)
        seen["h1"] = sheet.height()
        seen["btn"] = sheet.go_btn.text()
        seen["log"] = sheet.body_box.log.toPlainText()
        sheet.go_btn.click()

    QTimer.singleShot(100, drive)
    page._flash_local()
    assert seen["title"].startswith("Program ")
    assert seen["btn"] == "Done" and "OK:" in seen["log"]
    assert seen["h0"] == seen["h1"]   # nothing resized
    assert page.run is None


def test_load_package_with_a_kept_local_build(window, qtbot, srec):
    """A package saved while a board ran a local build restores that exact file."""
    from firmware_manager.image import hash_file
    from firmware_manager.localbuild import LocalBuild
    from firmware_manager.ui.batch import BatchFlashDialog

    st = window.state
    fw = srec()
    image = hash_file(fw)
    st.save_binary(image, fw)   # done when the local build was programmed
    st.history.record("vcu", "local:abc1234", fw.name, "x", "usb", "simulated", True,
                      build=LocalBuild("local", "abc1234" + "0" * 33, "main", True, image=image).dumps())
    package = st.packages.upsert(Package(id="", name="Track day", versions={"vcu": "image:" + image}))
    st.history.record("vcu", "v1.0.0", "VCU.srec", "x", "can", "simulated", True)   # moved on since
    assert st.car_state()[0] == "other"   # not in any saved state now
    dlg = BatchFlashDialog(st, package, window)
    assert len(dlg.queue) == 1
    dlg._start()
    qtbot.waitUntil(lambda: not dlg.busy(), timeout=20000)
    assert dlg.results["vcu"] == "ok", dlg.results
    assert st.car_state()[0] == "matches"


def test_download_package_as_zip(window, srec, monkeypatch, tmp_path):
    import json
    import zipfile

    from firmware_manager.image import hash_file
    from firmware_manager.localbuild import LocalBuild

    st = window.state
    fw = srec()
    monkeypatch.setattr("firmware_manager.github.GitHubClient.download", lambda *a, **k: fw)
    image = hash_file(fw)
    st.save_binary(image, fw)
    st.history.record("dash", "local:abc1234", fw.name, "x", "usb", "simulated", True,
                      build=LocalBuild("local", "abc1234" + "0" * 33, "main", True, image=image).dumps())
    package = Package(id="", name="Track day", versions={"vcu": "v1.0.0", "dash": "image:" + image})
    missing = st.export_package(package, tmp_path / "p.zip")
    assert missing == []
    with zipfile.ZipFile(tmp_path / "p.zip") as z:
        man = json.loads(z.read("manifest.json"))
        assert {b["id"] for b in man["boards"]} == {"vcu", "dash"}
        assert all(b["file"] in z.namelist() for b in man["boards"])


def test_planning_a_package_needs_a_build_for_every_board(window):
    from firmware_manager.ui.dialogs import PackageEditor

    st = window.state
    for b in st.boards:
        st.releases[b.id] = st.releases["vcu"]
    dlg = PackageEditor(Package(id="", name=""), st.boards, st.releases, window)
    assert all(c.currentText() == "Pick a build" for c in dlg.combos.values())
    assert not dlg.save_btn.isEnabled()
    dlg.name.setText("Launch control")
    for bid, c in dlg.combos.items():
        assert not dlg.save_btn.isEnabled()
        c.setCurrentIndex(1)
    assert dlg.save_btn.isEnabled()
    dlg._save()
    assert "ignore" not in dlg.package.versions.values()


def test_older_build_warning_uses_build_order(window):
    from dataclasses import replace

    st = window.state
    base = st.releases["vcu"][0]
    newer = replace(base, tag="8b36257", kind="build", commit="8b36257" + "0" * 33)
    tagged = replace(base, tag="v2.1", kind="release", commit="1111111" + "0" * 33)
    old = replace(base, tag="v2.0", kind="release", commit="2222222" + "0" * 33)
    st.releases["vcu"] = [tagged, newer, old]   # v2.1 tagged after 8b36257 was built
    st.history.record("vcu", "8b36257", "VCU.srec", "x", "can", "simulated", True)
    window.open_board("vcu")
    page = window.page
    assert not page._older_than_board(tagged)   # a hash is not "older" than v2.1 by name
    assert page._older_than_board(old)


def test_failed_builds_show_and_only_passing_builds_can_be_tagged(window):
    from dataclasses import replace

    st = window.state
    st.settings.github_token = "t"
    base = st.releases["vcu"][0]
    ok = replace(base, tag="aaaaaaa", name="", kind="build", commit="a" * 40)
    broke = replace(base, tag="bbbbbbb", name="", kind="build", commit="b" * 40, checks="build_failed", assets=[])
    tests_failed = replace(base, tag="ccccccc", name="", kind="build", commit="c" * 40, checks="checks_failed")
    st.releases["vcu"] = [tests_failed, broke, ok]
    window.open_board("vcu")
    page = window.page
    rows = {page.table.item(i, 0).text(): page.table.item(i, 3).text() for i in range(page.table.rowCount())}
    assert rows["bbbbbbb"].startswith("Build failed") and rows["ccccccc"].startswith("Checks failed")
    for row, can_tag, can_program in ((0, False, True), (1, False, False), (2, True, True)):
        page.table.selectRow(row)
        assert page.tag_btn.isEnabled() is can_tag
        assert page.flash_btn.isEnabled() is can_program
    st.history.record("vcu", "aaaaaaa", "VCU.srec", "x", "can", "simulated", True)
    assert st.newer_builds("vcu") == 1   # the failed build doesn't count


def test_package_keeps_its_files_so_it_loads_after_github_drops_the_build(window, qtbot, srec, monkeypatch):
    """GitHub deletes CI build files after 90 days and only lists recent builds: a package keeps
    each build's exact file, so it still loads (and still reads as that build)."""
    from firmware_manager.image import hash_file
    from firmware_manager.ui.batch import BatchFlashDialog

    st = window.state
    fw = srec()
    monkeypatch.setattr("firmware_manager.github.GitHubClient.download", lambda *a, **k: fw)
    package = st.packages.upsert(Package(id="", name="Launch control", versions={"vcu": "v1.0.0"}))
    st.keep_package(package)
    qtbot.waitUntil(lambda: bool(st.packages.get(package.id).images), timeout=5000)
    assert st.packages.get(package.id).images == {"vcu": hash_file(fw)}
    assert st._kept(hash_file(fw)) is not None   # a copy on this PC for the track

    st.releases["vcu"] = []   # GitHub has forgotten the build
    dlg = BatchFlashDialog(st, st.packages.get(package.id), window)
    assert len(dlg.queue) == 1, dlg.status["vcu"].text()
    dlg._start()
    qtbot.waitUntil(lambda: not dlg.busy(), timeout=20000)
    assert dlg.results["vcu"] == "ok", dlg.results
    assert st.version_on_car("vcu") == "v1.0.0"   # recorded under its name, not as a local file


def test_versions_list_is_kept_for_offline_use(window, qtbot):
    from firmware_manager.history import History as H
    from firmware_manager.ui.state import AppState

    st = window.state
    st._on_releases("vcu", st.releases["vcu"])
    again = AppState(settings=Settings(backend="simulated", state_repo=""), history=H(st.history.path),
                     packages=st.packages, boards=st.boards, libraries=st.libraries, team=st.team)
    assert [r.tag for r in again.releases["vcu"]] == ["v1.0.0"]
    assert again.releases["vcu"][0].assets[0].name == "VCU.srec"
    st._on_releases_failed("vcu", "Connection refused")
    window.open_board("vcu")
    assert window.page.empty_lbl.text().startswith("Offline. Builds as of")
    assert window.page.table.rowCount() == 1


def test_program_your_build_finds_the_newest_build_in_the_workspace(window, srec, tmp_path, monkeypatch):
    import os
    import time

    from firmware_manager.localbuild import latest_build

    ws = tmp_path / "vcu"
    (ws / "build" / "release").mkdir(parents=True)
    (ws / "Drivers").mkdir()
    old = srec("old.srec")
    elf = ws / "build" / "release" / "VCU.elf"
    elf.write_bytes(b"\x7fELF")
    s = ws / "build" / "release" / "VCU.srec"
    s.write_text(old.read_text())
    (ws / "Drivers" / "example.hex").write_text(":00000001FF\n")   # never picked: not a build folder
    now = time.time()
    os.utime(s, (now - 5, now - 5))
    os.utime(elf, (now, now))
    assert latest_build(ws) == s   # the .srec made alongside the newest .elf
    assert latest_build(tmp_path / "nothing") is None

    window.state.settings.workspaces["vcu"] = str(ws)
    window.open_board("vcu")
    page = window.page
    assert page.local_btn.text() == "Program your build" and page.file_link.isVisibleTo(page)
    seen = {}
    monkeypatch.setattr(page, "_program", lambda what, rel, make, ask_note=False, extra=None:
                        seen.update(what=what, extra=extra))
    page._flash_local(page.ws_build)
    assert seen["extra"] == []   # fresh: no note
    os.utime(s, (now - 7200, now - 7200))
    page._flash_local(page.ws_build)
    assert seen["extra"][0].startswith("Built ")

    window.state.settings.workspaces.pop("vcu")
    page.find_workspace_build()
    assert page.local_btn.text() == "Program a local build" and not page.file_link.isVisibleTo(page)


def test_branch_filter_compare_link_and_program_again(window, qtbot, monkeypatch):
    from dataclasses import replace

    st = window.state
    base = st.releases["vcu"][0]
    main = replace(base, tag="aaaaaaa", name="", kind="build", commit="a" * 40, branch="main")
    lc = replace(base, tag="bbbbbbb", name="", kind="build", commit="b" * 40, branch="launch-control")
    st.releases["vcu"] = [lc, main, base]
    st.history.record("vcu", "aaaaaaa", "VCU.srec", "x", "can", "simulated", True)
    window.open_board("vcu")
    page = window.page
    assert page.branch_box.isVisibleTo(page)
    assert [page.branch_box.itemText(i) for i in range(page.branch_box.count())] == \
        ["All branches", "launch-control", "main"]
    page.branch_box.setCurrentIndex(1)
    shown = [page.table.item(i, 0).text() for i in range(page.table.rowCount())]
    assert shown == ["bbbbbbb", "v1.0.0   First"]   # tags always show
    assert page._car_commit() == ("aaaaaaa", "a" * 40)

    # history: put the previous version back
    st.history.record("vcu", "bbbbbbb", "VCU.srec", "x", "can", "simulated", True)
    rec = next(r for r in st.history.for_board("vcu") if r.tag == "aaaaaaa")
    assert page._again_source(rec) is main
    seen = {}
    monkeypatch.setattr(page, "_program", lambda what, rel, make, **k: seen.update(what=what, rel=rel))
    page._program_again(rec)
    assert seen == {"what": "aaaaaaa", "rel": main}


def test_program_from_the_ide(window, qtbot, tmp_path, monkeypatch, srec):
    """`--program` in a board's repo opens the program dialog for its newest build, in the
    running app, and remembers the repo as the board's workspace."""
    import subprocess

    from firmware_manager import handoff

    repo = tmp_path / "vcu-clone"
    (repo / "build" / "release").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", "git@github.com:sufst/VCU.git"], check=True)
    fw = repo / "build" / "release" / "VCU.srec"
    fw.write_text(srec().read_text())
    (repo / "src").mkdir()

    st = window.state
    t = handoff.resolve(st.boards, None, str(repo / "src"))
    assert t.board_id == "vcu" and t.file == fw and t.workspace.resolve() == repo.resolve()
    assert handoff.resolve(st.boards, "dash", str(tmp_path)).board_id == "dash"
    assert "is not in a git repo" in handoff.resolve(st.boards, None, str(tmp_path))

    monkeypatch.setattr(handoff, "SERVER", handoff.SERVER + "-test")
    seen = []
    monkeypatch.setattr(window.page, "_flash_local", lambda path=None: seen.append(path))
    server = handoff.serve(window, window.handle_request)
    # a second launch is another process (on Windows the pipe needs this one's event loop running)
    import sys
    code = ("import sys; from PySide6.QtCore import QCoreApplication; app = QCoreApplication([]);"
            "from firmware_manager import handoff; handoff.SERVER = sys.argv[1];"
            "sys.exit(0 if handoff.send(handoff.request(True, None, sys.argv[2], None)) else 3)")
    proc = subprocess.Popen([sys.executable, "-c", code, handoff.SERVER, str(repo)])
    qtbot.waitUntil(lambda: proc.poll() is not None and bool(seen), timeout=15000)
    assert proc.returncode == 0
    assert seen == [fw] and window.page.board_id == "vcu"
    assert st.settings.workspaces["vcu"] == str(t.workspace)
    server.close()


def test_shared_uploads_of_one_file_go_one_at_a_time(window, qtbot, monkeypatch):
    """Saving a package and then keeping its files both upload packages.json: the second waits for
    the first, else GitHub refuses it as a conflict and asks the person to redo their edit."""
    import threading
    import time

    st = window.state
    st.settings.state_repo = "o/state"
    calls, live = [], []
    lock = threading.Lock()

    class Repo:
        def push_file(self, key, path, text, message):
            with lock:
                live.append(1)
                assert len(live) == 1, "two uploads of one file at once"
            time.sleep(0.15)
            calls.append(text)
            with lock:
                live.pop()

    monkeypatch.setattr(type(st), "_repo", lambda self: Repo())
    for t in ("one", "two", "three"):
        st._push_shared("packages", "packages.json", t, "edit")
    qtbot.waitUntil(lambda: calls[-1:] == ["three"] and not st._pushing, timeout=5000)
    assert calls == ["one", "three"]   # the middle edit was overtaken by the last before it went up


def test_failed_programming_offers_try_again_in_the_same_dialog(window, qtbot, srec, tmp_path):
    from PySide6.QtCore import QTimer

    from firmware_manager.ui.program_sheet import ProgramSheet
    from firmware_manager.ui.workers import FlashRun

    window.open_board("vcu")
    page, st = window.page, window.state
    b = st.board("vcu")
    files = [tmp_path / "missing.srec", srec()]   # first attempt fails, the retry works
    seen = {}

    def make(_note):
        return FlashRun(b, st.settings, st.history, local_file=files.pop(0))

    def drive():
        sheet = next(w for w in window.findChildren(ProgramSheet) if w.isVisible())
        sheet.go_btn.click()
        qtbot.waitUntil(lambda: sheet.ok is False, timeout=20000)
        seen["after_fail"] = (sheet.go_btn.text(), sheet.cancel_btn.text(), sheet.cancel_btn.isVisible())
        sheet.go_btn.click()   # Try again
        qtbot.waitUntil(lambda: sheet.ok is True, timeout=20000)
        seen["after_retry"] = sheet.go_btn.text()
        sheet.go_btn.click()

    QTimer.singleShot(100, drive)
    page._program("a local build", None, make)
    assert seen["after_fail"] == ("Try again", "Close", True)
    assert seen["after_retry"] == "Done"


def test_problems_pop_up_but_routine_news_stays_quiet(window, qtbot):
    """A conflict asks the person to redo their edit: it must be seen, not hidden in a tooltip."""
    window.resize(1280, 800)
    window.show()
    qtbot.waitExposed(window)
    window.state.message.emit("Shared packages.json updated")
    assert not window.toast.isVisible()
    msg = "packages.json was changed by someone else. Loaded their version; please redo your edit."
    window.state.message.emit(msg)
    assert window.toast.isVisible() and window.toast.text == msg
    g = window.toast.geometry()
    assert g.bottom() < window.footer.geometry().top() and abs(g.center().x() - window.width() // 2) <= 2
    window.toast.dismiss()
    qtbot.waitUntil(lambda: not window.toast.isVisible(), timeout=2000)


def test_footer_says_sign_in_and_each_part_opens_its_thing(window, monkeypatch):
    st = window.state
    st.settings.state_repo, st.settings.github_token = "o/state", ""
    st.sync()
    assert window.footer.sync.text() == "Sign in to GitHub to sync"
    opened = []
    monkeypatch.setattr(window, "open_settings", lambda: opened.append("settings"))
    monkeypatch.setattr(window, "open_packages", lambda: opened.append("packages"))
    for part in ("sync", "link", "target"):
        window.footer.clicked.emit(part)
    assert opened == ["settings", "settings", "packages"]


def test_record_a_version_programmed_outside_the_app(window, monkeypatch):
    from firmware_manager.bus import Reported
    from firmware_manager.ui import board_page

    st = window.state
    st.history.record("vcu", "v1.0.0", "VCU.srec", "x", "can", "simulated", True)
    st.apply_probe({"vcu": Reported(0, "v1.1.0", "ab12c", True)})   # someone used an ST-Link
    assert st.off_tool("vcu")
    window.open_board("vcu")
    page = window.page
    assert "Record it" in page.current_lbl.text()
    monkeypatch.setattr(board_page.Sheet, "exec", lambda self: board_page.QDialog.Accepted)
    page._record_external()
    assert not st.off_tool("vcu") and st.version_on_car("vcu") == "v1.1.0"
    rec = st.history.current("vcu")
    assert rec.transport == "external" and "ab12c" in rec.message
    page._show_tab(1)
    assert page.hist.item(0, 3).text() == "Outside the app"


def test_board_off_when_loading_starts_is_offered_again_and_blocks_loaded(window, qtbot, srec, monkeypatch):
    """A board that was already silent when the dialog opened is skipped, but the package isn't
    'loaded' until it's done too: 'Try 1 again' programs it once it's on."""
    from firmware_manager.bus import Reported
    from firmware_manager.ui.batch import BatchFlashDialog

    st = window.state
    st.releases["dash"] = st.releases["vcu"]
    st.answered_ever = {"vcu", "dash"}
    st.apply_probe({"vcu": Reported(0, "v0.9.0", "", False)})   # dash answered before, silent now
    assert st.presence("dash") == "offline"
    s = st.packages.upsert(Package(id="", name="Endurance", versions={"vcu": "v1.0.0", "dash": "v1.0.0"}))
    fw = srec()
    monkeypatch.setattr("firmware_manager.ui.workers.GitHubClient.download", lambda *a, **k: fw)
    dlg = BatchFlashDialog(st, s, window)
    assert dlg.status["dash"].text() == "Not connected" and len(dlg.queue) == 1
    dlg._start()
    qtbot.waitUntil(lambda: not dlg.busy(), timeout=30000)
    assert dlg.results == {"vcu": "ok", "dash": "offline"} and dlg.go_btn.text() == "Try 1 again"
    assert st.packages.active_id != s.id   # not loaded yet
    dlg.go_btn.click()
    qtbot.waitUntil(lambda: not dlg.busy() and dlg.results.get("dash") == "ok", timeout=30000)
    assert dlg.go_btn.text() == "Done" and st.packages.active_id == s.id


def test_program_your_build_from_the_board_tile(window, tmp_path, srec, monkeypatch):
    ws = tmp_path / "vcu"
    (ws / "build").mkdir(parents=True)
    fw = ws / "build" / "VCU.srec"
    fw.write_text(srec().read_text())
    window.state.settings.workspaces["vcu"] = str(ws)
    seen = []
    monkeypatch.setattr(window.page, "_flash_local", lambda path=None: seen.append(path))
    window.home.program_build.emit("vcu")
    assert window.page.board_id == "vcu" and seen == [fw]


def test_progress_says_roughly_how_long_is_left(qtbot, monkeypatch):
    import time

    from firmware_manager.ui.sheet import SafetyOrLog

    box = SafetyOrLog(400)
    qtbot.addWidget(box)
    box.begin()
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    box.progress("Programming", 1)
    clock[0] += 10
    box.progress("Programming", 50)
    assert box.pct.text() == "50%  ·  about 10 s left"
    box.progress("Verifying", 10)   # a new phase times itself
    assert box.pct.text() == "10%"


def test_says_when_a_commit_finishes_building_and_polls_while_it_builds(window, monkeypatch):
    from dataclasses import replace

    st = window.state
    base = st.releases["vcu"][0]
    building = replace(base, tag="c0ffee1", name="", kind="build", commit="c" * 40, checks="building", assets=[])
    st.releases["vcu"] = [building, base]
    polled = []
    monkeypatch.setattr(type(st), "refresh_releases", lambda self, bid=None, quiet=False: polled.append((bid, quiet)))
    st._poll_building()
    assert polled == [("vcu", True)]
    said = []
    st.message.connect(said.append)
    st._on_releases("vcu", [replace(building, checks="", assets=base.assets), base])
    assert said == ["VCU: build c0ffee1 ready."]


def test_build_linked_over_the_bootloader_is_refused_before_anything_is_erased(window, qtbot, srec):
    from firmware_manager.ui.workers import FlashRun

    st = window.state
    run = FlashRun(st.board("vcu"), st.settings, st.history, local_file=srec(base=0x08000000))
    seen = []
    run.signals.finished.connect(lambda ok, msg: seen.append((ok, msg)))
    run.signals.log.connect(lambda t: seen.append(t))
    run.run()
    qtbot.waitUntil(lambda: any(isinstance(x, tuple) for x in seen), timeout=3000)
    ok, msg = next(x for x in seen if isinstance(x, tuple))
    assert not ok and "starts at 0x08000000" in msg and "0x08008000" in msg
    assert not any(isinstance(x, str) and "Connecting" in x for x in seen)
    assert st.history.current("vcu") is None and not st.history.for_board("vcu")   # nothing recorded


def test_packages_list_says_when_a_package_is_ready_offline(window, qtbot, srec, monkeypatch):
    from firmware_manager.github import GitHubClient
    st = window.state
    st.releases["vcu"][0].assets[0].size = srec().stat().st_size
    s = st.packages.upsert(Package(id="", name="Launch control", versions={"vcu": "v1.0.0"}))
    assert not st.ready_offline(s)
    fw = srec()

    class Resp:
        ok, status_code = True, 200

        def iter_content(self, n):
            yield fw.read_bytes()
    monkeypatch.setattr("requests.Session.get", lambda *a, **k: Resp())
    rel = st.releases["vcu"][0]
    GitHubClient("").download("sufst/vcu", rel, rel.assets[0])
    assert st.ready_offline(s)
    window.packages.refresh()
    from PySide6.QtWidgets import QLabel
    texts = [w.text() for w in window.packages.findChildren(QLabel)]
    assert any("ready offline" in t for t in texts)


def test_newer_builds_only_counts_the_car_builds_branch(window):
    from dataclasses import replace

    st = window.state
    base = st.releases["vcu"][0]
    car = replace(base, tag="aaaaaaa", name="", kind="build", commit="a" * 40, branch="main")
    newer_main = replace(car, tag="bbbbbbb", commit="b" * 40)
    feature = replace(car, tag="ccccccc", commit="c" * 40, branch="driverless")
    st.releases["vcu"] = [feature, newer_main, car]
    st.history.record("vcu", "aaaaaaa", "VCU.srec", "x", "can", "simulated", True)
    assert st.newer_builds("vcu") == 1


def test_tagging_suggests_the_next_version():
    from types import SimpleNamespace as R

    from firmware_manager.ui.board_page import _next_version

    rels = [R(tag="aaaaaaa", kind="build"), R(tag="fsg-config", kind="release"), R(tag="v2.0.3", kind="release")]
    assert _next_version(rels) == "v2.0.4"
    assert _next_version([R(tag="v1.4", kind="release")]) == "v1.4.1"
    assert _next_version([]) == "v1.0.0"


def _drop(window, path, widget):
    from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
    from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent

    md = QMimeData()
    md.setUrls([QUrl.fromLocalFile(str(path))])
    pos = widget.mapTo(window, QPoint(widget.width() // 2, widget.height() // 2))
    enter = QDragEnterEvent(pos, Qt.CopyAction, md, Qt.LeftButton, Qt.NoModifier)
    window.dragEnterEvent(enter)
    move = QDragMoveEvent(pos, Qt.CopyAction, md, Qt.LeftButton, Qt.NoModifier)
    window.dragMoveEvent(move)
    accepted = move.isAccepted()
    window.dropEvent(QDropEvent(QPointF(pos), Qt.CopyAction, md, Qt.LeftButton, Qt.NoModifier))
    return accepted


def test_drop_a_build_on_a_board_tile_programs_it(window, srec, tmp_path, monkeypatch):
    fw = srec()
    seen = []
    monkeypatch.setattr(window.page, "_flash_local", lambda path=None: seen.append(path))
    assert _drop(window, fw, window.home.tiles["dash"])
    assert window.page.board_id == "dash" and seen == [fw]

    window.go_home()
    seen.clear()
    assert not _drop(window, fw, window.home.target)   # not on a board: nothing happens
    assert seen == [] and window.stack.currentWidget() is window.home
    txt = tmp_path / "notes.txt"
    txt.write_text("x")
    assert not _drop(window, txt, window.home.tiles["vcu"])   # not a firmware file
    assert seen == []

    window.open_board("vcu")
    assert _drop(window, fw, window.page)   # on a board's page: that board
    assert window.page.board_id == "vcu" and seen == [fw]


def test_a_build_from_another_boards_repo_gets_a_note(window, srec, tmp_path, monkeypatch):
    from firmware_manager.localbuild import owner_board

    st = window.state
    vcu, dash = st.board("vcu"), st.board("dash")
    fw = srec()
    monkeypatch.setattr("firmware_manager.handoff.repo_of", lambda folder: (tmp_path, dash.repo))
    assert owner_board(fw, "abc", vcu, st.boards, st.releases) is dash
    assert owner_board(fw, "abc", dash, st.boards, st.releases) is None
    monkeypatch.setattr("firmware_manager.handoff.repo_of", lambda folder: None)
    assert owner_board(fw, "abc", vcu, st.boards, st.releases) is None   # no repo, no matching build

    monkeypatch.setattr("firmware_manager.handoff.repo_of", lambda folder: (tmp_path, dash.repo))
    window.open_board("vcu")
    seen = {}
    monkeypatch.setattr(window.page, "_program", lambda what, rel, make, ask_note=False, extra=None:
                        seen.update(extra=extra))
    window.page._flash_local(fw)
    assert seen["extra"][0] == f"Possibly the wrong board: this file matches {dash.name}."


def test_copy_car_state_lists_every_board(window):
    from firmware_manager.localbuild import LocalBuild

    st = window.state
    st.history.record("vcu", "v1.0.0", "VCU.srec", "x", "can", "simulated", True, "")
    b = LocalBuild("local", "4f3e2a1bcd", "main", dirty=True, image="3fa2b1c0ffee")
    st.history.record("dash", b.tag, "Dash.srec", "y", "can", "simulated", True, "", build=b.dumps())
    text = st.car_summary().splitlines()
    assert text[0].startswith("Car state, ") and text[0].endswith("No packages")
    assert text[1].startswith("VCU: v1.0.0 (programmed ") and " by " in text[1]
    assert text[2].startswith("Dashboard: Local build (4f3e2a1 with uncommitted changes on main, image 3fa2b1c0,")
    assert len(text) == 3


def test_board_without_a_bootloader_is_flagged_and_installs(window, qtbot, tmp_path, monkeypatch):
    from firmware_manager.bootloaders import Bootloader, BootloaderStore
    from firmware_manager.image import write_srec

    st = window.state
    st.bootloaders = BootloaderStore(tmp_path / "bl.json")
    window.bootloaders.refresh()
    window._nav("bootloaders")
    assert window.stack.currentWidget() is window.bootloaders
    assert window.home.tiles["vcu"].chip() == ("No bootloader", "local")   # nothing ever programmed
    bl_file = write_srec([(0x08000000, bytes(range(256)))], tmp_path / "openblt.srec")
    st.bootloaders.put(Bootloader(0x449, "openblt_f7.elf", "f00d"))
    st.fetch_binary = lambda image: bl_file

    window.open_board("vcu")
    page = window.page
    assert page.bl_row.isVisibleTo(page) and page.bl_lbl.text() == "No bootloader installed."
    sheets = []
    monkeypatch.setattr("firmware_manager.ui.board_page.ProgramSheet.exec",
                        lambda self: sheets.append(self) or self._go())
    page._install_bootloader()
    qtbot.waitUntil(lambda: page.run is None, timeout=20000)
    assert sheets[0].go_btn.text() == "Done", sheets[0].body_box.log.toPlainText()
    from PySide6.QtWidgets import QLabel
    texts = [w.text() for w in sheets[0].findChildren(QLabel)]
    assert "VCU bootloader" in texts and "None" in texts and "openblt_f7.elf" in texts and "0x7E5 / 0x7E6" in texts
    last = st.history.last_bootloader("vcu")
    assert last and last.tag == "bootloader:openblt_f7.elf" and last.transport == "stlink"
    assert st.history.current("vcu") is None   # the chip was erased: no application
    assert st.describe(last)[0] == "Bootloader openblt_f7.elf"
    assert st.bootloader_state("vcu")[0] == "current" and not page.bl_row.isVisibleTo(page)
    assert st.local_builds() == {}   # a bootloader is never offered as an application build

    st.bootloaders.put(Bootloader(0x449, "openblt_f7_v2.elf", "beef"))   # the team's file moves on
    page.reload()
    assert page.bl_lbl.text() == "Older bootloader than openblt_f7_v2.elf."
    assert window.home.tiles["vcu"].chip() == ("Bootloader out of date", "local")


def test_stlink_link_warns_when_a_build_replaces_the_bootloader(window, tmp_path, monkeypatch):
    from firmware_manager.image import write_srec

    fw = write_srec([(0x08000000, b"\x01" * 64)], tmp_path / "whole.srec")
    window.state.settings.transport = "stlink"
    window.open_board("vcu")
    seen = {}
    monkeypatch.setattr(window.page, "_program", lambda what, rel, make, ask_note=False, extra=None:
                        seen.update(extra=extra))
    window.page._flash_local(fw)
    assert seen["extra"][0].startswith("Starts at 0x08000000: replaces the bootloader")
    assert window.state.board("vcu").supports("stlink")


def test_remove_board_only_for_admins(window):
    from firmware_manager.ui.dialogs import BoardDialog

    b = window.state.board("vcu")
    others = [o for o in window.state.boards if o.id != "vcu"]
    from PySide6.QtWidgets import QPushButton

    texts = lambda d: [x.text() for x in d.findChildren(QPushButton)]
    assert "Remove board" not in texts(BoardDialog(b, others, window))
    assert "Remove board" in texts(BoardDialog(b, others, window, can_remove=True))


def _as(window, login, members):
    st = window.state
    st.settings.github_token, st.settings.github_user = "t", login
    st.team.members = dict(members)
    st.team_changed.emit()
    return st


def test_viewer_sees_but_cannot_change(window):
    from PySide6.QtWidgets import QPushButton

    from firmware_manager.ui.home import AddCard

    st = _as(window, "jo", {"adam": "admin"})
    assert st.role == "viewer"
    assert not window.header.buttons["team"].isVisibleTo(window.header)
    assert not window.home.findChildren(AddCard)
    assert not window.home.target.save_btn.isVisible()
    window.open_board("vcu")
    page = window.page
    assert not page.flash_btn.isVisible() and not page.local_btn.isVisible()
    assert not page.edit_link.isVisible() and not page.bl_link.isVisible()
    msgs = []
    st.message.connect(msgs.append)
    page._flash_local(None)
    assert msgs == ["Requires the Programmer role."]
    window.go_home()
    window.bootloaders.refresh()
    assert not window.bootloaders.add_link.isVisibleTo(window.bootloaders)
    from PySide6.QtCore import QCoreApplication, QEvent
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    assert "Edit" not in [b.text() for b in window.libraries.findChildren(QPushButton)]


def test_programmer_programs_but_does_not_edit(window):
    st = _as(window, "sam", {"adam": "admin", "sam": "programmer"})
    window.open_board("vcu")
    page = window.page
    assert page.flash_btn.isVisible() and page.bl_link.isVisible()
    assert not page.edit_link.isVisible() and not page.tag_btn.isVisible()
    window.edit_board("vcu")   # does nothing without the admin role
    assert st.board("vcu") is not None


def test_team_page_keeps_an_admin(window, monkeypatch):
    monkeypatch.setattr("firmware_manager.ui.team.notify", lambda *a: None)
    st = _as(window, "adam", {})
    pushed = []
    monkeypatch.setattr(type(st), "_push_shared", lambda self, *a: pushed.append(a[1]))
    assert window.header.buttons["team"].isVisibleTo(window.header)
    window.open_team()
    page = window.team
    page.login.setText("Sam")
    page._add()
    assert st.team.members == {"adam": "admin", "sam": "programmer"}   # the first add makes you admin
    assert pushed[-1] == "team.json"
    page._remove("adam")   # the only admin stays
    page._set_role("adam", "viewer")
    assert st.team.members["adam"] == "admin"
    page._set_role("sam", "admin")
    page._set_role("adam", "programmer")
    assert st.role == "programmer"
    assert not window.header.buttons["team"].isVisibleTo(window.header) and window.stack.currentWidget() is not page


def test_only_programming_that_touched_the_board_is_recorded(tmp_path, srec, monkeypatch):
    from firmware_manager.config import load_boards
    from firmware_manager.github import Asset, GitHubClient, Release
    from firmware_manager.ui.workers import FlashRun

    board, h = load_boards()[0], History(tmp_path / "h.db")
    rel = Release(tag="v1", name="v1", published_at=None, prerelease=False, draft=False, body="",
                  html_url="", assets=[Asset("fw.srec", 10, "u", "")])

    def boom(*a, **k):
        raise ConnectionError("offline")
    monkeypatch.setattr(GitHubClient, "download", boom)
    FlashRun(board, Settings(backend="simulated"), h, release=rel, asset=rel.assets[0]).run()
    assert h.last_attempt(board.id) is None   # the download failed: the board is as it was

    FlashRun(board, Settings(backend="simulated"), h, local_file=srec()).run()
    assert h.last_attempt(board.id).success


def test_bus_check_skips_while_programming_holds_the_adapter(monkeypatch):
    import sys
    import types

    import pytest

    from firmware_manager import bus
    from firmware_manager.config import load_boards

    monkeypatch.setitem(sys.modules, "can", types.SimpleNamespace())
    with bus.BUS_LOCK:
        with pytest.raises(bus.BusBusy):
            bus.discover(Settings(backend="libopenblt", can_device="peak_pcanusb"), load_boards())
