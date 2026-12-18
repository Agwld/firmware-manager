"""Flash by running OpenBLT's BootCommander command line tool and parsing its output."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

from ..config import Settings
from .base import FlashCancelled, FlashError, FlashJob, Reporter, openblt_search_dirs

_PCT = re.compile(r"\[\s*(\d{1,3})%\]")


def find_bootcommander(settings: Settings) -> Path:
    exe = "BootCommander.exe" if sys.platform == "win32" else "BootCommander"
    for d in openblt_search_dirs(settings):
        if (d / exe).exists():
            return d / exe
    found = shutil.which(exe)
    if found:
        return Path(found)
    raise FlashError(f"{exe} not found. Set the OpenBLT folder in Settings.")


def build_args(job: FlashJob) -> list[str]:
    s, b = job.settings, job.board
    args = ["-s=xcp", f"-cm={b.connect_mode}", f"-t4={s.timeout_t4_ms}"]
    if s.transport == "can":
        args += [
            "-t=xcp_can", f"-d={s.can_device}", f"-c={s.can_channel}", f"-b={s.can_bitrate}",
            f"-tid={b.can.tx_id:x}", f"-rid={b.can.rx_id:x}", f"-xid={int(b.can.extended)}",
        ]
    elif s.transport == "usb":
        args += ["-t=xcp_usb"]
    elif s.transport == "rs232":
        args += ["-t=xcp_rs232", f"-d={s.serial_port}", f"-b={s.serial_baud}"]
    elif s.transport == "net":
        args += ["-t=xcp_net", f"-a={s.net_address}", f"-p={s.net_port}"]
    else:
        raise FlashError(f"Unknown transport '{s.transport}'")
    args.append(str(job.firmware))
    return args


class OutputParser:
    """Turns BootCommander's stdout (with backspaces and colour codes) into log lines
    and progress updates."""

    def __init__(self, report: Reporter):
        self.report = report
        self.line = ""
        self.phase = "Connecting"
        self.failed = False
        self._esc = False  # inside an ANSI colour code (may span chunks)

    def feed(self, text: str) -> None:
        for ch in text:
            if self._esc:
                if ch.isalpha():
                    self._esc = False
                continue
            if ch == "\x1b":
                self._esc = True
            elif ch == "\b":
                self.line = self.line[:-1]
            elif ch in "\r\n":
                self._emit_line()
            else:
                self.line += ch
                if ch == "]":
                    self._check_progress()

    def close(self) -> None:
        self._emit_line()

    def _check_progress(self) -> None:
        low = self.line.lower()
        if low.startswith("erasing"):
            self.phase = "Erasing"
        elif low.startswith("programming"):
            self.phase = "Programming"
        m = None
        for m in _PCT.finditer(self.line):
            pass
        if m:
            self.report.progress(self.phase, int(m.group(1)))

    def _emit_line(self) -> None:
        line = _PCT.sub("", self.line).rstrip()
        self.line = ""
        if not line:
            return
        if "[ERROR]" in line or "[ABORT]" in line:
            self.failed = True
        self.report.log(line)


class BootCommanderFlasher:
    name = "bootcommander"

    def __init__(self, settings: Settings):
        self.exe = find_bootcommander(settings)

    def flash(self, job: FlashJob, report: Reporter) -> None:
        cmd = [str(self.exe), *build_args(job)]
        report.log("> " + " ".join(cmd))
        kwargs = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **kwargs)
        parser = OutputParser(report)
        assert proc.stdout is not None
        try:
            while True:
                chunk = proc.stdout.read1(256) if hasattr(proc.stdout, "read1") else proc.stdout.read(1)
                if not chunk:
                    break
                parser.feed(chunk.decode(errors="replace"))
                if report.cancelled():
                    proc.kill()
                    raise FlashCancelled("Cancelled")
            parser.close()
            code = proc.wait()
        finally:
            if proc.poll() is None:
                proc.kill()
        if code != 0 or parser.failed:
            raise FlashError(f"BootCommander failed (exit code {code})")
        report.progress("Done", 100)
