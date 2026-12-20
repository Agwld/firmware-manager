"""Programming over an ST-Link (SWD) with ST's STM32CubeProgrammer command-line tool.

Used for two things: installing a bootloader on a board that has none (whole chip erased, then
the bootloader written at 0x08000000), and programming an application over SWD as a link
alongside CAN, USB, Serial and OTA. An application written this way still needs the checksum
word OpenBLT writes when it programs over CAN, or the bootloader won't start it: see
openblt_checksum().
"""

from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from ..image import APP_START, Segments, load, write_srec
from .base import FlashCancelled, FlashError, FlashJob, NotConnected, Reporter

CLI = "STM32_Programmer_CLI"

# Where STM32CubeProgrammer, or the copy inside STM32CubeIDE, usually lives
_WINDOWS = [
    r"C:\Program Files\STMicroelectronics\STM32Cube\STM32CubeProgrammer\bin\STM32_Programmer_CLI.exe",
    r"C:\Program Files (x86)\STMicroelectronics\STM32Cube\STM32CubeProgrammer\bin\STM32_Programmer_CLI.exe",
    r"C:\ST\STM32CubeIDE_*\STM32CubeIDE\plugins\com.st.stm32cube.ide.mcu.externaltools.cubeprogrammer.*"
    r"\tools\bin\STM32_Programmer_CLI.exe",
]
_OTHER = [
    "/Applications/STMicroelectronics/STM32Cube/STM32CubeProgrammer/STM32CubeProgrammer.app/Contents/MacOs/bin/"
    "STM32_Programmer_CLI",
    os.path.expanduser("~/STMicroelectronics/STM32Cube/STM32CubeProgrammer/bin/STM32_Programmer_CLI"),
    "/opt/st/stm32cubeide_*/plugins/com.st.stm32cube.ide.mcu.externaltools.cubeprogrammer.*/tools/bin/"
    "STM32_Programmer_CLI",
]

# OpenBLT on the STM32F7 keeps a checksum of the application's first 7 vectors at this offset
CHECKSUM_OFFSET = 0x1C8

# DBGMCU device IDs STM32CubeProgrammer reports, for picking the bootloader that fits the chip
DEVICES = {
    0x449: "STM32F74x/F75x",
    0x451: "STM32F76x/F77x",
    0x452: "STM32F72x/F73x",
    0x413: "STM32F405/407/415/417",
    0x419: "STM32F42x/F43x",
    0x450: "STM32H74x/H75x",
}


def find_cli() -> list[str] | None:
    """The command to run STM32CubeProgrammer's CLI, or None when it isn't installed."""
    env = os.environ.get("SUFST_FM_STM32_PROGRAMMER")
    if env:
        return [env]
    found = shutil.which(CLI)
    if found:
        return [found]
    for pattern in (_WINDOWS if sys.platform == "win32" else _OTHER):
        hits = sorted(glob.glob(pattern))
        if hits:
            return [hits[-1]]   # the newest CubeIDE when several are installed
    return None


def openblt_checksum(segments: Segments, base: int = APP_START) -> Segments:
    """The image with OpenBLT's vector table checksum filled in, as the bootloader writes it
    after programming over CAN. Unchanged if the image has no vector table at `base`."""
    first = next(((a, d) for a, d in segments if a <= base < a + len(d)), None)
    if first is None or base + 28 > first[0] + len(first[1]):
        return segments
    a, d = first
    off = base - a
    words = [int.from_bytes(d[off + 4 * i: off + 4 * i + 4], "little") for i in range(7)]
    cs = (~sum(words) + 1) & 0xFFFFFFFF
    at = base + CHECKSUM_OFFSET
    out: list[tuple[int, bytes]] = []
    placed = False
    for sa, sd in segments:
        if sa <= at and at + 4 <= sa + len(sd):
            buf = bytearray(sd)
            buf[at - sa: at - sa + 4] = cs.to_bytes(4, "little")
            out.append((sa, bytes(buf)))
            placed = True
        else:
            out.append((sa, sd))
    if not placed:
        out.append((at, cs.to_bytes(4, "little")))
        out.sort(key=lambda s: s[0])
    return out


def _chunks(stream):
    buf = ""
    while True:
        c = stream.read(1)
        if not c:
            break
        if c in "\r\n":
            if buf:
                yield buf
            buf = ""
        else:
            buf += c
    if buf:
        yield buf


_PCT = re.compile(r"(\d{1,3})\s*%")
_NO_PROBE = ("No ST-LINK detected", "No debug probe detected", "ST-LINK error (DEV_USB_COMM_ERR)")
_NO_TARGET = ("No STM32 target found", "Unable to get core ID", "Target not found", "DEV_TARGET_NOT_CONNECTED")


class StLinkFlasher:
    name = "stlink"

    def __init__(self, settings=None, cli: list[str] | None = None):
        self.cli = cli

    def _cmd(self) -> list[str]:
        cli = self.cli or find_cli()
        if not cli:
            raise FlashError("STM32CubeProgrammer not found. Install it from st.com (it comes with STM32CubeIDE).")
        return cli

    def _run(self, args: list[str], report: Reporter, phase: str) -> str:
        """Run the CLI, passing its output to the log and its percentages to the progress bar."""
        proc = subprocess.Popen(self._cmd() + args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, errors="replace", bufsize=1,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        lines: list[str] = []
        assert proc.stdout is not None
        for raw in _chunks(proc.stdout):   # progress bars redraw with \r, not new lines
            line = raw.rstrip()
            if report.cancelled():
                proc.kill()
                raise FlashCancelled("Cancelled")
            if not line.strip():
                continue
            low = line.lower()
            if "erasing" in low or "mass erase" in low:
                phase = "Erasing"
            elif "download in progress" in low or "downloading" in low:
                phase = "Programming"
            elif "verifying" in low or "read progress" in low:
                phase = "Verifying"
            m = _PCT.search(line)
            if m and not any(c.isascii() and c.isalpha() for c in line):   # a bare progress bar
                report.progress(phase, int(m.group(1)))
                continue
            lines.append(line)
            report.log(line)
        code = proc.wait()
        out = "\n".join(lines)
        if any(s in out for s in _NO_PROBE):
            raise NotConnected("No ST-Link found. Check the USB cable.")
        if any(s in out for s in _NO_TARGET):
            raise NotConnected("ST-Link found, but no answer from the chip. Check power and the SWD wiring.")
        if code != 0 or "Error:" in out:
            err = next((ln.split("Error:", 1)[1].strip() for ln in lines if "Error:" in ln), f"exit code {code}")
            raise FlashError(f"STM32CubeProgrammer: {err}")
        return out

    def device(self, report: Reporter) -> tuple[int, str]:
        """(device ID, name) of the connected chip."""
        out = self._run(["-c", "port=SWD", "mode=UR"], report, "Connecting")
        m = re.search(r"Device ID\s*:\s*0x([0-9A-Fa-f]+)", out)
        dev = int(m.group(1), 16) if m else 0
        n = re.search(r"Device name\s*:\s*(.+)", out)
        return dev, (n.group(1).strip() if n else DEVICES.get(dev, f"0x{dev:03X}"))

    def write(self, image: Path, report: Reporter, erase_all: bool = False) -> None:
        args = ["-c", "port=SWD", "mode=UR"]
        if erase_all:
            args += ["-e", "all"]
        args += ["-w", str(image), "-v", "-rst"]
        report.progress("Connecting", 0)
        self._run(args, report, "Erasing" if erase_all else "Programming")
        report.progress("Done", 100)

    def flash(self, job: FlashJob, report: Reporter) -> None:
        """Program an application over SWD, with OpenBLT's checksum so the bootloader starts it."""
        segs = openblt_checksum(load(job.firmware))
        fw = write_srec(segs, job.firmware.with_name(job.firmware.stem + "-swd.srec"))
        self.write(fw, report)

    def install_bootloader(self, image: Path, report: Reporter) -> None:
        """Erase the whole chip and write the bootloader. The board has no application after."""
        self.write(image, report, erase_all=True)
