"""Bootloaders: one OpenBLT build per chip family, installed over an ST-Link.

The same bootloader file goes on every board with that chip. The only thing that differs per
board is its CAN IDs, which the app assigns and writes into a 64-byte settings block at the end
of the bootloader's flash, at install time. The bootloader finds its CAN pins, buses and bitrates
itself by listening (see docs/bootloader-settings.md).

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
SETTINGS_MAGIC = 0x4C424653   # "SFBL"
SETTINGS_VERSION = 2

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


def settings_block(board: Board) -> bytes:
    """The 64-byte settings block for a board (little-endian; layout in docs/bootloader-settings.md).
    Holds only the board's CAN IDs: the bootloader detects pins, buses and bitrates by listening."""
    b = bytearray(SETTINGS_SIZE)
    b[0:4] = SETTINGS_MAGIC.to_bytes(4, "little")
    b[4:6] = SETTINGS_VERSION.to_bytes(2, "little")
    b[6:8] = SETTINGS_SIZE.to_bytes(2, "little")
    b[8:12] = board.can.tx_id.to_bytes(4, "little")    # the bootloader receives on the PC's CMD id
    b[12:16] = board.can.rx_id.to_bytes(4, "little")   # and answers on the RESP id
    b[16] = 1 if board.can.extended else 0
    b[60:64] = zlib.crc32(bytes(b[:60])).to_bytes(4, "little")
    return bytes(b)


def read_settings(block: bytes) -> dict | None:
    """Parse a settings block (for tests and for reading one back), or None if it isn't one."""
    if len(block) < SETTINGS_SIZE or int.from_bytes(block[0:4], "little") != SETTINGS_MAGIC:
        return None
    if int.from_bytes(block[60:64], "little") != zlib.crc32(block[:60]):
        return None
    return {"rx_id": int.from_bytes(block[8:12], "little"), "tx_id": int.from_bytes(block[12:16], "little"),
            "extended": bool(block[16] & 1)}


def install_image(bootloader_file: Path, board: Board) -> Segments:
    """The bootloader plus this board's settings block, ready to write."""
    segs = load(bootloader_file)
    check_bootloader(segs)
    return sorted(segs + [(SETTINGS_ADDR, settings_block(board))], key=lambda s: s[0])
