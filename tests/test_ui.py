"""Smoke tests: the windows build and the main flows work with the simulated flasher."""

from pathlib import Path

import pytest

pytest.importorskip("PySide6")

from firmware_manager.config import Settings, load_boards
from firmware_manager.github import parse_releases
from firmware_manager.history import History
from firmware_manager.suites import Suite, SuiteStore


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    from firmware_manager.ui import state as state_mod
    from firmware_manager.ui.main_window import MainWindow
    from firmware_manager.ui.state import AppState

    monkeypatch.setattr(state_mod.AppState, "refresh_releases", lambda self, board_id=None: None)
    st = AppState(settings=Settings(backend="simulated"), history=History(tmp_path / "h.db"),
                  suites=SuiteStore(tmp_path / "s.json"), boards=load_boards())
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
    assert "Update" not in window.home.tiles["vcu"].pill.text()


def test_open_board_and_flash_local_file(window, qtbot, srec, monkeypatch):
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    window.open_board("vcu")
    page = window.page
    assert page.table.rowCount() == 1
    assert page.flash_btn.isEnabled()

    fw = srec()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(fw), ""))
    monkeypatch.setattr(page, "_confirm", lambda *a: True)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    page._flash_local()
    qtbot.waitUntil(lambda: page.run is None, timeout=20000)
    cur = window.state.history.current("vcu")
    assert cur and cur.tag == f"local:{Path(fw).name}"
    assert "local" in page.pill.text().lower()


def test_suite_mismatch_shown_on_tile(window):
    window.state.suites.upsert(Suite(id="", name="Silverstone", versions={"vcu": "v1.0.0"}))
    window.state.suites_edited()
    assert "Suite wants v1.0.0" in window.home.tiles["vcu"].suite.text()


def test_board_dialog_slot_picker(window):
    from firmware_manager.ui.dialogs import BoardDialog

    dlg = BoardDialog(None, list(window.state.boards), window)
    assert dlg.slot.currentData() == 2  # first free slot
    assert "used by VCU" in dlg.slot.itemText(0)
    dlg.slot.setCurrentIndex(dlg.slot.findData(5))
    assert (dlg.tx.value(), dlg.rx.value()) == (0x7EF, 0x7F0)
