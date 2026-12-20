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
    assert len(blk) == 64 and blk[:4] == b"SFBL"
    assert int.from_bytes(blk[60:], "little") == zlib.crc32(blk[:60])
    assert read_settings(blk) == {"rx_id": 0x7E5, "tx_id": 0x7E6, "extended": False, "channels": [
        {"can": 1, "rx_pin": "PB8", "tx_pin": "PB9", "bitrate": 1_000_000}]}
    assert read_settings(blk[:60] + b"\0\0\0\0") is None   # bad CRC
    with pytest.raises(ValueError, match="CAN-S pins"):
        settings_block(board(""), 1_000_000)


def test_settings_block_lists_can_t_too():
    b = board()
    b.can_t_pins = "CAN2 PB12/PB13"
    chans = read_settings(settings_block(b, 1_000_000))["channels"]
    assert [(c["can"], c["rx_pin"], c["tx_pin"]) for c in chans] == [(1, "PB8", "PB9"), (2, "PB12", "PB13")]
    assert [c["bitrate"] for c in chans] == [1_000_000, 0]   # CAN-T bitrate is auto-detected
    b.can_t_pins = "CAN1 PA11/PA12"
    with pytest.raises(ValueError, match="same peripheral"):
        settings_block(b, 1_000_000)


def test_only_real_bootloaders_are_accepted(tmp_path):
    check_bootloader([(0x08000000, b"\x00" * 1024)])
    with pytest.raises(ImageError, match="starts at 0x08008000"):
        check_bootloader([(APP_START, b"\x00" * 16)])
    with pytest.raises(ImageError, match="too big"):
        check_bootloader([(0x08000000, b"\x00" * (SETTINGS_ADDR - 0x08000000 + 4))])
    f = write_srec([(0x08000000, bytes(range(64)))], tmp_path / "bl.srec")
    segs = install_image(f, board(), 500_000)
    assert segs[-1][0] == SETTINGS_ADDR and read_settings(segs[-1][1])["channels"][0]["bitrate"] == 500_000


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


def _fake_openocd(tmp_path, body, name="fake_openocd.py"):
    f = tmp_path / name
    f.write_text("import sys\nargs = sys.argv[1:]\n" + body)
    return [sys.executable, str(f)]


IDCODE = "if any(a.startswith('mdw') for a in args):\n    print('0xe0042000: 10016449')\n"


def test_openocd_runner_reads_the_chip_and_reports_phases(tmp_path):
    fw = write_srec([(APP_START, b"\x01" * 64)], tmp_path / "app.srec")
    ok = _fake_openocd(tmp_path, IDCODE + "print('Info : clock speed 2000 kHz')\n"
                       "print('** Programming Started **')\nprint('** Programming Finished **')\n"
                       "print('** Verify Started **')\nprint('** Verified OK **')\n")
    rep = PrintReporter(lambda _t: None)
    fl = StLinkFlasher(openocd=ok)
    assert fl.device(rep) == (0x449, "STM32F74x/F75x")
    fl.write(fw, rep, erase_all=True)
    assert ("Verifying", 98) in rep.phases and rep.phases[-1] == ("Done", 100)

    no_probe = StLinkFlasher(openocd=_fake_openocd(tmp_path, "print('Error: open failed')\nsys.exit(1)\n", "a.py"))
    with pytest.raises(NotConnected, match="No ST-Link"):
        no_probe.write(fw, rep)
    no_chip = StLinkFlasher(openocd=_fake_openocd(
        tmp_path, "print('Error: init mode failed (unable to connect to the target)')\nsys.exit(1)\n", "b.py"))
    with pytest.raises(NotConnected, match="no answer from the chip"):
        no_chip.write(fw, rep)
    bad = StLinkFlasher(openocd=_fake_openocd(
        tmp_path, "print('Error: flash write failed')\nprint('** Programming Failed **')\nsys.exit(1)\n", "c.py"))
    with pytest.raises(FlashError, match="flash write failed"):
        bad.write(fw, rep)
    with pytest.raises(FlashError, match="isn't supported"):
        fl.write(fw, rep, device_id=0x999)


def test_openocd_commands_and_app_checksum(tmp_path):
    vec = b"".join((0x20050000 + i).to_bytes(4, "little") for i in range(7))
    fw = write_srec([(APP_START, vec + b"\x00" * 0x200)], tmp_path / "app.srec")
    seen = tmp_path / "seen.txt"
    cli = _fake_openocd(tmp_path, IDCODE + f"open({str(seen)!r}, 'a').write(' | '.join(args) + '\\n')\n")
    from firmware_manager.config import Settings
    from firmware_manager.flasher.base import FlashJob
    StLinkFlasher(openocd=cli).flash(FlashJob(board(), fw, Settings()), PrintReporter(lambda _t: None))
    calls = seen.read_text().splitlines()
    assert "target/stm32f7x.cfg" in calls[-1] and "stm32f2x mass_erase 0" not in calls[-1]
    prog = next(a for a in calls[-1].split(" | ") if a.startswith("program "))
    written = Path(prog[len("program {"):prog.index("}")])
    data = load(written)[0][1]
    assert data[CHECKSUM_OFFSET:CHECKSUM_OFFSET + 4] != b"\x00\x00\x00\x00"
    seen.write_text("")
    StLinkFlasher(openocd=cli).install_bootloader(fw, PrintReporter(lambda _t: None), 0x449)
    assert "stm32f2x mass_erase 0" in seen.read_text()
