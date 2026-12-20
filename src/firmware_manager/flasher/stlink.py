"""Programming over an ST-Link (SWD) with OpenOCD, which ships inside the app (xPack build,
GPLv2, https://github.com/xpack-dev-tools/openocd-xpack), so nothing else needs installing.

Used for two things: installing a bootloader on a board that has none (whole chip erased, then
the bootloader written at 0x08000000), and programming an application over SWD as a link
alongside CAN, USB, Serial and OTA. An application written this way still needs the checksum
word OpenBLT writes when it programs over CAN, or the bootloader won't start it: see
openblt_checksum().
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from ..image import APP_START, Segments, load, write_srec
from .base import FlashCancelled, FlashError, FlashJob, NotConnected, Reporter

# OpenBLT on the STM32F7 keeps a checksum of the application's first 7 vectors at this offset
CHECKSUM_OFFSET = 0x1C8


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


# OpenOCD target script per chip family (DBGMCU device ID, read at 0xE0042000)
TARGET_CFG = {0x449: "stm32f7x.cfg", 0x451: "stm32f7x.cfg", 0x452: "stm32f7x.cfg",
              0x413: "stm32f4x.cfg", 0x419: "stm32f4x.cfg"}
IDCODE_ADDR = 0xE0042000


def find_openocd() -> Path | None:
    """The OpenOCD executable: bundled with the app, else vendor/openocd in a source checkout,
    else one on the PATH (developers)."""
    exe = "openocd.exe" if sys.platform == "win32" else "openocd"
    env = os.environ.get("SUFST_FM_OPENOCD")
    if env:
        return Path(env)
    dirs = []
    if getattr(sys, "frozen", False):   # PyInstaller
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
        dirs += [base / "openocd", Path(sys.executable).parent / "openocd"]
    here = Path(__file__).resolve()
    dirs += [here.parents[1] / "vendor" / "openocd", here.parents[3] / "vendor" / "openocd"]
    for d in dirs:
        if (d / "bin" / exe).is_file():
            return d / "bin" / exe
    found = shutil.which("openocd")
    return Path(found) if found else None


def _tcl_path(p: Path) -> str:
    return "{" + str(p).replace("\\", "/") + "}"


_NO_PROBE = ("open failed", "No ST-LINK", "unable to find a matching", "couldn't open")
_NO_TARGET = ("unable to connect to the target", "Target not examined", "target voltage may be too low",
              "init mode failed")
_PHASES = (("mass erase", "Erasing", 30), ("Programming Started", "Programming", 40),
           ("Programming Finished", "Programming", 80), ("Verify Started", "Verifying", 85),
           ("Verified OK", "Verifying", 98))


class StLinkFlasher:
    name = "stlink"

    def __init__(self, settings=None, openocd: list[str] | None = None):
        self.openocd = openocd   # command to run, for tests; else the bundled OpenOCD

    def _cmd(self) -> list[str]:
        if self.openocd:
            return list(self.openocd)
        exe = find_openocd()
        if exe is None:
            raise FlashError("OpenOCD is missing from this copy of the app. Reinstall it.")
        return [str(exe)]

    def _run(self, target_cfg: str, commands: list[str], report: Reporter) -> str:
        """Run OpenOCD with the ST-Link and a target script, then `commands`, and shut down."""
        args = ["-f", "interface/stlink.cfg", "-c", "set CPUTAPID 0", "-f", f"target/{target_cfg}",
                "-c", "init"]
        for c in commands + ["shutdown"]:
            args += ["-c", c]
        proc = subprocess.Popen(self._cmd() + args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, errors="replace", bufsize=1,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        lines: list[str] = []
        assert proc.stdout is not None
        for raw in proc.stdout:
            line = raw.rstrip()
            if report.cancelled():
                proc.kill()
                raise FlashCancelled("Cancelled")
            if not line.strip():
                continue
            for key, phase, pct in _PHASES:
                if key.lower() in line.lower():
                    report.progress(phase, pct)
            lines.append(line)
            report.log(line)
        code = proc.wait()
        out = "\n".join(lines)
        if any(s.lower() in out.lower() for s in _NO_PROBE):
            raise NotConnected("No ST-Link found. Check the USB cable.")
        if any(s.lower() in out.lower() for s in _NO_TARGET):
            raise NotConnected("ST-Link found, but no answer from the chip. Check power and the SWD wiring.")
        if "Programming Failed" in out or "Verify Failed" in out or code != 0:
            err = next((ln.split("Error:", 1)[1].strip() for ln in lines if "Error:" in ln), f"exit code {code}")
            raise FlashError(f"OpenOCD: {err}")
        return out

    def device(self, report: Reporter) -> tuple[int, str]:
        """(device ID, family name) of the connected chip."""
        from ..bootloaders import FAMILIES

        report.progress("Connecting", 5)
        out = self._run("stm32f7x.cfg", [f"mdw 0x{IDCODE_ADDR:08x}"], report)
        m = re.search(r"0x[eE]0042000:\s*([0-9a-fA-F]{8})", out)
        if not m:
            raise FlashError("Couldn't read the chip type.")
        dev = int(m.group(1), 16) & 0xFFF
        return dev, FAMILIES.get(dev, f"device 0x{dev:03X}")

    def write(self, image: Path, report: Reporter, erase_all: bool = False, device_id: int = 0x449) -> None:
        cfg = TARGET_CFG.get(device_id)
        if cfg is None:
            raise FlashError(f"Chip 0x{device_id:03X} isn't supported over ST-Link yet.")
        cmds = ["reset halt"]
        if erase_all:
            cmds.append("stm32f2x mass_erase 0")
        cmds += [f"program {_tcl_path(Path(image))} verify", "reset run"]
        report.progress("Connecting", 5)
        self._run(cfg, cmds, report)
        report.progress("Done", 100)

    def flash(self, job: FlashJob, report: Reporter) -> None:
        """Program an application over SWD, with OpenBLT's checksum so the bootloader starts it."""
        segs = openblt_checksum(load(job.firmware))
        fw = write_srec(segs, job.firmware.with_name(job.firmware.stem + "-swd.srec"))
        dev, _name = self.device(report)
        self.write(fw, report, device_id=dev)

    def install_bootloader(self, image: Path, report: Reporter, device_id: int) -> None:
        """Erase the whole chip and write the bootloader. The board has no application after."""
        self.write(image, report, erase_all=True, device_id=device_id)
