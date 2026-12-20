"""Bootloader files, the settings block, OpenBLT's checksum and the ST-Link runner."""

import sys
import zlib
from pathlib import Path

import pytest

from firmware_manager.bootloaders import (
    SETTINGS_ADDR, Bootloader, BootloaderStore, check_bootloader, install_image, read_settings, settings_block,
)
from firmware_manager.config import Board, CanIds
from firmware_manager.flasher.base import FlashError, NotConnected, PrintReporter
from firmware_manager.flasher.stlink import CHECKSUM_OFFSET, StLinkFlasher, openblt_checksum
from firmware_manager.image import APP_START, ImageError, load, write_srec


def board(pins="CAN1 PB8/PB9"):
    return Board(id="vcu", name="VCU", repo="sufst/vcu", can=CanIds(0x7E5, 0x7E6), can_pins=pins)


def test_settings_block_round_trips():
    blk = settings_block(board(), 1_000_000)
    assert len(blk) == 32 and blk[:4] == b"SFBL"
    assert int.from_bytes(blk[28:], "little") == zlib.crc32(blk[:28])
    assert read_settings(blk) == {"rx_id": 0x7E5, "tx_id": 0x7E6, "extended": False, "can": 1,
                                  "rx_pin": "PB8", "tx_pin": "PB9", "bitrate": 1_000_000}
    assert read_settings(blk[:28] + b"\0\0\0\0") is None   # bad CRC
    with pytest.raises(ValueError, match="CAN-S pins"):
        settings_block(board(""), 1_000_000)


def test_only_real_bootloaders_are_accepted(tmp_path):
    check_bootloader([(0x08000000, b"\x00" * 1024)])
    with pytest.raises(ImageError, match="starts at 0x08008000"):
        check_bootloader([(APP_START, b"\x00" * 16)])
    with pytest.raises(ImageError, match="too big"):
        check_bootloader([(0x08000000, b"\x00" * (SETTINGS_ADDR - 0x08000000 + 4))])
    f = write_srec([(0x08000000, bytes(range(64)))], tmp_path / "bl.srec")
    segs = install_image(f, board(), 500_000)
    assert segs[-1][0] == SETTINGS_ADDR and read_settings(segs[-1][1])["bitrate"] == 500_000


def test_one_bootloader_per_chip(tmp_path):
    s = BootloaderStore(tmp_path / "b.json")
    s.put(Bootloader(0x449, "a.elf", "aa"))
    s.put(Bootloader(0x449, "b.elf", "bb"))
    s.put(Bootloader(0x451, "c.elf", "cc"))
    assert [x.file for x in s.items] == ["b.elf", "c.elf"] and s.for_device(0x449).family == "STM32F74x/F75x"
    s.save()
    assert [x.file for x in BootloaderStore(tmp_path / "b.json").items] == ["b.elf", "c.elf"]


def test_openblt_checksum_makes_the_vector_table_sum_to_zero():
    vec = b"".join((0x20050000 + i).to_bytes(4, "little") for i in range(7))
    segs = openblt_checksum([(APP_START, vec + b"\xff" * 0x200)])
    data = segs[0][1]
    words = [int.from_bytes(data[i * 4:i * 4 + 4], "little") for i in range(7)]
    cs = int.from_bytes(data[CHECKSUM_OFFSET:CHECKSUM_OFFSET + 4], "little")
    assert (sum(words) + cs) & 0xFFFFFFFF == 0
    short = openblt_checksum([(APP_START, vec)])   # image ends before the checksum word: added
    assert short[-1][0] == APP_START + CHECKSUM_OFFSET
    assert openblt_checksum([(0x08000000, vec)]) == [(0x08000000, vec)]   # no vector table at the app start


def _fake_cli(tmp_path, body):
    f = tmp_path / "fake_cli.py"
    f.write_text("import sys\n" + body)
    return [sys.executable, str(f)]


def test_stlink_runner_reports_progress_and_errors(tmp_path):
    fw = write_srec([(APP_START, b"\x01" * 64)], tmp_path / "app.srec")
    ok = _fake_cli(tmp_path, "print('ST-LINK SN : 123')\nprint('Device ID   : 0x449')\n"
                             "print('Device name : STM32F74x/STM32F75x')\n"
                             "print('Download in Progress:')\n"
                             "sys.stdout.write('\\r 10%\\r 55%\\r100%\\n')\nprint('File download complete')\n")
    rep = PrintReporter(lambda _t: None)
    fl = StLinkFlasher(cli=ok)
    assert fl.device(rep) == (0x449, "STM32F74x/STM32F75x")
    fl.write(fw, rep)
    assert ("Programming", 55) in rep.phases and not any("%" in line for line in rep.lines)

    no_probe = StLinkFlasher(cli=_fake_cli(tmp_path, "print('Error: No ST-LINK detected!')\nsys.exit(1)\n"))
    with pytest.raises(NotConnected, match="No ST-Link"):
        no_probe.write(fw, rep)
    no_chip = StLinkFlasher(cli=_fake_cli(tmp_path, "print('Error: No STM32 target found!')\nsys.exit(1)\n"))
    with pytest.raises(NotConnected, match="no answer from the chip"):
        no_chip.write(fw, rep)
    other = StLinkFlasher(cli=_fake_cli(tmp_path, "print('Error: failed to erase memory')\nsys.exit(1)\n"))
    with pytest.raises(FlashError, match="failed to erase memory"):
        other.write(fw, rep)


def test_stlink_app_write_adds_the_checksum(tmp_path):
    vec = b"".join((0x20050000 + i).to_bytes(4, "little") for i in range(7))
    fw = write_srec([(APP_START, vec + b"\x00" * 0x200)], tmp_path / "app.srec")
    seen = tmp_path / "seen.txt"
    cli = _fake_cli(tmp_path, f"i = sys.argv.index('-w')\nopen({str(seen)!r}, 'w').write(sys.argv[i + 1])\n")
    from firmware_manager.config import Settings
    from firmware_manager.flasher.base import FlashJob
    StLinkFlasher(cli=cli).flash(FlashJob(board(), fw, Settings()), PrintReporter(lambda _t: None))
    written = Path(seen.read_text())
    data = load(written)[0][1]
    assert data[CHECKSUM_OFFSET:CHECKSUM_OFFSET + 4] != b"\x00\x00\x00\x00"
