import os
import sys
from pathlib import Path

import pytest

from firmware_manager.config import Board, CanIds, Settings
from firmware_manager.flasher import FlashError, FlashJob, NotConnected, PrintReporter, make_flasher

BOARD = Board(id="vcu", name="VCU", repo="sufst/vcu", can=CanIds(0x7E5, 0x7E6), connect_mode=1)


def test_simulated_flash(srec):
    s = Settings(backend="simulated")
    rep = PrintReporter(sink=lambda _l: None)
    f = make_flasher(s)
    f.speed = 10_000_000
    f.flash(FlashJob(BOARD, srec(), s), rep)
    assert rep.phases[-1] == ("Done", 100)


def _openblt_dir():
    d = os.environ.get("SUFST_FM_OPENBLT_DIR")
    if d and (Path(d) / "libopenblt.so").exists():
        return d
    return None


@pytest.mark.skipif(sys.platform == "win32" or not _openblt_dir(),
                    reason="needs libopenblt.so (set SUFST_FM_OPENBLT_DIR)")
def test_libopenblt_end_to_end_over_simulated_bootloader(srec):
    from xcp_sim import XcpTarget

    data = bytes((i * 13 + 5) & 0xFF for i in range(5000))
    fw = srec(data=data, base=0x08010000)
    target = XcpTarget(connect_mode=BOARD.connect_mode)
    try:
        s = Settings(backend="libopenblt", transport="net", net_address="127.0.0.1", net_port=target.port)
        rep = PrintReporter(sink=lambda _l: None)
        f = make_flasher(s)
        f.flash(FlashJob(BOARD, fw, s), rep)
        assert target.connected_mode == 1
        assert target.read(0x08010000, len(data)) == data
        assert sum(n for _a, n in target.erased) >= len(data)
        assert target.reset
        assert rep.phases[-1] == ("Done", 100)
        assert any(p == "Programming" for p, _ in rep.phases)
    finally:
        target.close()


@pytest.mark.skipif(sys.platform == "win32" or not _openblt_dir(), reason="needs libopenblt.so")
def test_libopenblt_wrong_node_times_out(srec):
    from xcp_sim import XcpTarget
    from firmware_manager.flasher.libopenblt import LibOpenBltFlasher

    target = XcpTarget(connect_mode=7)  # a different board answers only mode 7
    try:
        s = Settings(backend="libopenblt", transport="net", net_address="127.0.0.1", net_port=target.port)
        f = LibOpenBltFlasher(s)
        f.connect_window_s = 0.5
        with pytest.raises(NotConnected, match="didn.t respond"):
            f.flash(FlashJob(BOARD, srec(), s), PrintReporter(sink=lambda _l: None))
        assert target.memory == {}
    finally:
        target.close()


def test_bad_srec_rejected(tmp_path):
    if not _openblt_dir():
        pytest.skip("needs libopenblt")
    bad = tmp_path / "bad.srec"
    bad.write_text("not an srec\n")
    s = Settings(backend="libopenblt", transport="rs232", serial_port="/dev/null")
    with pytest.raises(FlashError):
        make_flasher(s).flash(FlashJob(BOARD, bad, s), PrintReporter(sink=lambda _l: None))
