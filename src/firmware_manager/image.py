"""Firmware images: read .srec / .hex / .elf, write .srec, and fingerprint what gets flashed.

The fingerprint ("image hash") covers only the bytes that land in flash and their addresses,
so the same firmware has the same hash whether it came as an S-record, an Intel HEX or an
ELF, and whoever converted it. CI names each build artifact after it, which is how a file
sent round on WhatsApp is recognised as "build 19/12/26-2".
"""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

Segments = list[tuple[int, bytes]]   # (address, data), sorted, merged when contiguous

FORMATS = (".srec", ".s19", ".s28", ".s37", ".mot", ".hex", ".ihex", ".elf")


class ImageError(ValueError):
    pass


# Every board's OpenBLT bootloader takes the first 32 KiB of flash; applications start after it.
BOOTLOADER_START, APP_START = 0x08000000, 0x08008000


def bootloader_clash(segments: Segments) -> str | None:
    """Why an image can't go through the bootloader, or None. A build still linked at
    0x08000000 (as for an ST-Link) would overwrite the bootloader itself."""
    low = min((a for a, d in segments if d), default=None)
    if low is not None and BOOTLOADER_START <= low < APP_START:
        return (f"This build starts at 0x{low:08X}, where the bootloader lives. Link it to start at "
                f"0x{APP_START:08X} (FLASH ORIGIN in the linker script) to program it through the bootloader.")
    return None


def _merge(chunks: list[tuple[int, bytes]]) -> Segments:
    out: list[tuple[int, bytearray]] = []
    for addr, data in sorted(chunks, key=lambda c: c[0]):
        if not data:
            continue
        if out and out[-1][0] + len(out[-1][1]) == addr:
            out[-1][1].extend(data)
        elif out and addr < out[-1][0] + len(out[-1][1]):
            raise ImageError(f"Overlapping data at 0x{addr:08X}")
        else:
            out.append((addr, bytearray(data)))
    return [(a, bytes(d)) for a, d in out]


def read_srec(text: str) -> Segments:
    chunks = []
    for n, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or not line.startswith("S") or line[1] not in "123":
            continue
        alen = {"1": 2, "2": 3, "3": 4}[line[1]]
        try:
            raw = bytes.fromhex(line[2:])
        except ValueError as exc:
            raise ImageError(f"Line {n} is not valid S-record") from exc
        if len(raw) != raw[0] + 1 or (sum(raw[:-1]) + raw[-1]) & 0xFF != 0xFF:
            raise ImageError(f"Line {n} has a bad length or checksum")
        chunks.append((int.from_bytes(raw[1:1 + alen], "big"), raw[1 + alen:-1]))
    return _merge(chunks)


def read_ihex(text: str) -> Segments:
    chunks, base = [], 0
    for n, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line.startswith(":"):
            continue
        try:
            raw = bytes.fromhex(line[1:])
        except ValueError as exc:
            raise ImageError(f"Line {n} is not valid Intel HEX") from exc
        if len(raw) != raw[0] + 5 or sum(raw) & 0xFF:
            raise ImageError(f"Line {n} has a bad length or checksum")
        count, addr, kind, data = raw[0], int.from_bytes(raw[1:3], "big"), raw[3], raw[4:4 + raw[0]]
        if kind == 0:
            chunks.append((base + addr, data))
        elif kind == 1:
            break
        elif kind == 2:
            base = int.from_bytes(data, "big") << 4
        elif kind == 4:
            base = int.from_bytes(data, "big") << 16
        del count
    return _merge(chunks)


def read_elf(blob: bytes) -> Segments:
    """Loadable segments at their load (physical) addresses: what a programmer writes to flash."""
    if blob[:4] != b"\x7fELF" or blob[4] != 1 or blob[5] != 1:
        raise ImageError("Not a 32-bit little-endian ELF file")
    phoff, = struct.unpack_from("<I", blob, 28)
    phentsize, phnum = struct.unpack_from("<HH", blob, 42)
    chunks = []
    for i in range(phnum):
        p_type, p_offset, _vaddr, p_paddr, p_filesz = struct.unpack_from("<IIIII", blob, phoff + i * phentsize)
        if p_type == 1 and p_filesz:   # PT_LOAD
            chunks.append((p_paddr, blob[p_offset:p_offset + p_filesz]))
    if not chunks:
        raise ImageError("The ELF file has nothing to load")
    return _merge(chunks)


def load(path: Path) -> Segments:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".elf":
        return read_elf(path.read_bytes())
    text = path.read_text(encoding="ascii", errors="replace")
    if suffix in (".hex", ".ihex"):
        return read_ihex(text)
    if suffix in FORMATS:
        return read_srec(text)
    raise ImageError(f"{path.name}: pick an .srec, .hex or .elf file")


def image_hash(segments: Segments) -> str:
    h = hashlib.sha256()
    for addr, data in segments:
        h.update(f"{addr:08x}:{len(data):x};".encode())
        h.update(data)
    return h.hexdigest()


def hash_file(path: Path) -> str:
    return image_hash(load(path))


def write_srec(segments: Segments, path: Path) -> Path:
    """S3 records, 32 data bytes per line, with S0 header and S7 terminator."""
    def rec(kind: str, addr: bytes, data: bytes = b"") -> str:
        body = bytes([len(addr) + len(data) + 1]) + addr + data
        return f"S{kind}{body.hex().upper()}{(~sum(body)) & 0xFF:02X}"

    lines = [rec("0", b"\0\0", b"SUFST")]
    for addr, data in segments:
        for off in range(0, len(data), 32):
            lines.append(rec("3", (addr + off).to_bytes(4, "big"), data[off:off + 32]))
    lines.append(rec("7", (segments[0][0] if segments else 0).to_bytes(4, "big")))
    Path(path).write_text("\n".join(lines) + "\n", encoding="ascii")
    return Path(path)


def as_srec(path: Path, workdir: Path) -> Path:
    """The file itself if it is already an S-record, else a converted copy in `workdir`."""
    path = Path(path)
    if path.suffix.lower() in (".srec", ".s19", ".s28", ".s37", ".mot"):
        return path
    workdir.mkdir(parents=True, exist_ok=True)
    return write_srec(load(path), workdir / (path.stem + ".srec"))
