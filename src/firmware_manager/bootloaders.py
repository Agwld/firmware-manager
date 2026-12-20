"""Bootloaders: one OpenBLT build per chip family, installed over an ST-Link.

The same bootloader file goes on every board with that chip. What differs per board (its
CAN IDs, which pins carry CAN-S and CAN-T, the bitrates) is written by the app into a 64-byte
settings block at the end of the bootloader's flash, at install time. The bootloader reads
the block at start-up (see docs/bootloader-settings.md).

Kept as bootloaders.json, locally and in the shared state repo; the files themselves go to
binaries/ in the state repo, by image hash, like kept local builds.
"""

from __future__ import annotations

import json
import zlib
from dataclasses import asdict, dataclass
from pathlib import Path

from .config import Board, user_data_dir
from .image import APP_START, BOOTLOADER_START, ImageError, Segments, load

BOOTLOADERS_PATH = "bootloaders.json"

# The settings block: the last 64 bytes of the bootloader's 32 KiB
SETTINGS_SIZE = 64
SETTINGS_ADDR = APP_START - SETTINGS_SIZE
MAX_CHANNELS = 3
AUTO_BITRATE = 0   # bitrate_kbps 0: the bootloader detects the bitrate (listen-only probe)
AUTOBAUD_RATES = (1000, 500, 250, 125)   # kbit/s, probed in this order
CAN_T_BITRATE = AUTO_BITRATE   # CAN-T is auto-detected; CAN-S uses the bus bitrate in Settings
SETTINGS_MAGIC = 0x4C424653   # "SFBL"
SETTINGS_VERSION = 1

# Chip families, by the DBGMCU device ID the ST-Link reads
FAMILIES = {
    0x449: "STM32F74x/F75x",
    0x451: "STM32F76x/F77x",
    0x452: "STM32F72x/F73x",
    0x413: "STM32F405/407/415/417",
    0x419: "STM32F42x/F43x",
}

def device_for_mcu(mcu: str) -> int | None:
    """Chip family of a part number like STM32F746ZG, or None."""
    m = (mcu or "").upper()
    for prefix, dev in (("STM32F74", 0x449), ("STM32F75", 0x449), ("STM32F76", 0x451), ("STM32F77", 0x451),
                        ("STM32F72", 0x452), ("STM32F73", 0x452), ("STM32F40", 0x413), ("STM32F41", 0x413),
                        ("STM32F42", 0x419), ("STM32F43", 0x419)):
        if m.startswith(prefix):
            return dev
    return None


def installed(rec) -> tuple[str, int | None]:
    """(bootloader image hash, chip device ID) recorded with a bootloader install."""
    try:
        d = json.loads(rec.build) if rec and rec.build else {}
    except ValueError:
        d = {}
    note = str(d.get("note", ""))
    return str(d.get("image", "")), (int(note, 16) if note.startswith("0x") else None)


# Pins that can carry CAN on the STM32F7 (peripheral, RX pin, TX pin)
CAN_PINS = [
    ("CAN1", "PA11", "PA12"),
    ("CAN1", "PB8", "PB9"),
    ("CAN1", "PD0", "PD1"),
    ("CAN2", "PB12", "PB13"),
    ("CAN2", "PB5", "PB6"),
    ("CAN3", "PA8", "PA15"),   # STM32F76x/F77x only
    ("CAN3", "PB3", "PB4"),
]


def pins_label(pins: str) -> str:
    """'CAN1 PB8/PB9' style text for a board's can_pins value."""
    return pins or "Not set"


@dataclass
class Bootloader:
    device_id: int        # chip family it's for (DBGMCU ID, e.g. 0x449)
    file: str             # original file name
    image: str            # image hash: the file is binaries/<image>.elf
    added: str = ""       # ISO time
    by: str = ""

    @property
    def family(self) -> str:
        return FAMILIES.get(self.device_id, f"Device 0x{self.device_id:03X}")


class BootloaderStore:
    def __init__(self, path: Path | None = None):
        self.path = path or user_data_dir() / BOOTLOADERS_PATH
        self.items: list[Bootloader] = []
        try:
            self.loads(self.path.read_text(encoding="utf-8"))
        except OSError:
            pass

    def loads(self, text: str) -> None:
        data = json.loads(text)
        self.items = [Bootloader(**{k: v for k, v in d.items() if k in Bootloader.__dataclass_fields__})
                      for d in data.get("bootloaders", [])]

    def dumps(self) -> str:
        return json.dumps({"bootloaders": [asdict(x) for x in self.items]}, indent=2)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(self.dumps(), encoding="utf-8")

    def for_device(self, device_id: int) -> Bootloader | None:
        return next((x for x in self.items if x.device_id == device_id), None)

    def put(self, bl: Bootloader) -> None:
        """One bootloader per chip family: a new one replaces the old."""
        self.items = [x for x in self.items if x.device_id != bl.device_id] + [bl]
        self.items.sort(key=lambda x: x.family)

    def remove(self, device_id: int) -> None:
        self.items = [x for x in self.items if x.device_id != device_id]


def check_bootloader(segments: Segments) -> None:
    """Refuse a file that isn't a bootloader: it must start at 0x08000000 and leave the
    application area and the settings block free."""
    data = [(a, d) for a, d in segments if d]
    if not data:
        raise ImageError("The file has nothing to load")
    low = min(a for a, _ in data)
    high = max(a + len(d) for a, d in data)
    if low != BOOTLOADER_START:
        raise ImageError(f"Not a bootloader: it starts at 0x{low:08X}, not 0x{BOOTLOADER_START:08X}.")
    if high > SETTINGS_ADDR:
        raise ImageError(f"Not a bootloader, or too big: it runs to 0x{high:08X}. A bootloader must end "
                         f"before 0x{SETTINGS_ADDR:08X}, where the board settings go.")


def _channel(pins: str, bitrate: int) -> bytes:
    """8 bytes for one CAN channel: "CAN1 PB8/PB9" -> 1, 'B', 8, 'B', 9, 0, kbit/s."""
    periph, both = pins.split(" ", 1)
    rx, tx = both.split("/")
    return bytes([int(periph[-1]), ord(rx[1]), int(rx[2:]), ord(tx[1]), int(tx[2:]), 0]) + \
        (bitrate // 1000).to_bytes(2, "little")


def settings_block(board: Board, bitrate: int) -> bytes:
    """The 64-byte settings block for a board (little-endian; layout in docs/bootloader-settings.md).
    Lists every CAN channel the board is on (CAN-S, then CAN-T): the bootloader listens on all."""
    if not board.can_pins:
        raise ValueError(f"CAN-S pins for {board.name} aren't set. Set them in Edit board.")
    if board.can_t_pins and board.can_t_pins.split(" ")[0] == board.can_pins.split(" ")[0]:
        raise ValueError(f"{board.name} has CAN-S and CAN-T on the same peripheral. Fix it in Edit board.")
    channels = [(board.can_pins, bitrate)] + ([(board.can_t_pins, CAN_T_BITRATE)] if board.can_t_pins else [])
    b = bytearray(SETTINGS_SIZE)
    b[0:4] = SETTINGS_MAGIC.to_bytes(4, "little")
    b[4:6] = SETTINGS_VERSION.to_bytes(2, "little")
    b[6:8] = SETTINGS_SIZE.to_bytes(2, "little")
    b[8:12] = board.can.tx_id.to_bytes(4, "little")    # the bootloader receives on the PC's CMD id
    b[12:16] = board.can.rx_id.to_bytes(4, "little")   # and answers on the RESP id
    b[16] = 1 if board.can.extended else 0
    b[17] = len(channels)
    for i, (pins, rate) in enumerate(channels):
        b[20 + 8 * i: 28 + 8 * i] = _channel(pins, rate)
    b[60:64] = zlib.crc32(bytes(b[:60])).to_bytes(4, "little")
    return bytes(b)


def read_settings(block: bytes) -> dict | None:
    """Parse a settings block (for tests and for reading one back), or None if it isn't one."""
    if len(block) < SETTINGS_SIZE or int.from_bytes(block[0:4], "little") != SETTINGS_MAGIC:
        return None
    if int.from_bytes(block[60:64], "little") != zlib.crc32(block[:60]):
        return None
    chans = []
    for i in range(min(block[17], MAX_CHANNELS)):
        c = block[20 + 8 * i: 28 + 8 * i]
        chans.append({"can": c[0], "rx_pin": f"P{chr(c[1])}{c[2]}", "tx_pin": f"P{chr(c[3])}{c[4]}",
                      "bitrate": int.from_bytes(c[6:8], "little") * 1000})   # 0 = auto
    return {"rx_id": int.from_bytes(block[8:12], "little"), "tx_id": int.from_bytes(block[12:16], "little"),
            "extended": bool(block[16] & 1), "channels": chans}


def install_image(bootloader_file: Path, board: Board, bitrate: int) -> Segments:
    """The bootloader plus this board's settings block, ready to write."""
    segs = load(bootloader_file)
    check_bootloader(segs)
    return sorted(segs + [(SETTINGS_ADDR, settings_block(board, bitrate))], key=lambda s: s[0])
