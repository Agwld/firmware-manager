import os
import sys
from pathlib import Path

import pytest

from firmware_manager.config import Board, CanIds, Settings
from firmware_manager.flasher import FlashError, FlashJob, PrintReporter, make_flasher
from firmware_manager.flasher.bootcommander import OutputParser, build_args

BOARD = Board(id="vcu", name="VCU", repo="sufst/vcu", can=CanIds(0x7E5, 0x7E6), connect_mode=1)


def test_bootcommander_args_can():
    s = Settings(transport="can", can_device="kvaser_canlib", can_channel=1, can_bitrate=1_000_000)
    args = build_args(FlashJob(BOARD, Path("fw.srec"), s))
    assert "-t=xcp_can" in args and "-d=kvaser_canlib" in args and "-c=1" in args
    assert "-b=1000000" in args and "-tid=7e5" in args and "-rid=7e6" in args and "-cm=1" in args
    assert args[-1] == "fw.srec"


def test_bootcommander_args_usb():
    args = build_args(FlashJob(BOARD, Path("fw.srec"), Settings(transport="usb")))
    assert "-t=xcp_usb" in args and not any(a.startswith("-d=") for a in args)


def test_bootcommander_output_parser():
    rep = PrintReporter(sink=lambda _l: None)
    p = OutputParser(rep)
    out = (
        "Connecting to target bootloader...[\x1b[32mOK\x1b[0m]\n"
        "Erasing 3000 bytes starting at 0x08010000...[\x1b[33m  0%\x1b[0m]"
        "\b\b\b\b\b\b[\x1b[33m100%\x1b[0m]\b\b\b\b\b\b[\x1b[32mOK\x1b[0m]\n"
        "Programming 3000 bytes starting at 0x08010000...[ 50%]\b\b\b\b\b\b[OK]\n"
    )
    for i in range(0, len(out), 7):  # arrives in arbitrary chunks
        p.feed(out[i:i + 7])
    p.close()
    assert ("Erasing", 100) in rep.phases
    assert ("Programming", 50) in rep.phases
    assert any(l.startswith("Erasing 3000 bytes") and l.endswith("[OK]") for l in rep.lines)
    assert not p.failed
    p.feed("Finishing programming session...[ERROR]\n")
    assert p.failed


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
        with pytest.raises(FlashError, match="did not respond"):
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
