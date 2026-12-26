"""Common flashing interface shared by every backend."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

from ..config import Board, Settings


class FlashError(RuntimeError):
    pass


class FlashCancelled(FlashError):
    pass


class NotConnected(FlashError):
    """The board's bootloader never answered: unpowered, unplugged or on another bus."""


@dataclass
class FlashJob:
    board: Board
    firmware: Path  # S-record file
    settings: Settings


class Reporter(Protocol):
    def log(self, text: str) -> None: ...
    def progress(self, phase: str, percent: int) -> None: ...
    def cancelled(self) -> bool: ...


class Flasher(Protocol):
    name: str

    def flash(self, job: FlashJob, report: Reporter) -> None:
        """Program the board. Raises FlashError on failure, returns on success."""
        ...


class PrintReporter:
    """Reporter for scripts and tests."""

    def __init__(self, sink: Callable[[str], None] = print):
        self.sink = sink
        self.phases: list[tuple[str, int]] = []
        self.lines: list[str] = []

    def log(self, text: str) -> None:
        self.lines.append(text)
        self.sink(text)

    def progress(self, phase: str, percent: int) -> None:
        self.phases.append((phase, percent))

    def cancelled(self) -> bool:
        return False


def openblt_search_dirs(settings: Settings) -> list[Path]:
    """Folders that may hold libopenblt, most specific first."""
    dirs: list[Path] = []
    if settings.openblt_dir:
        dirs.append(Path(settings.openblt_dir))
    env = os.environ.get("SUFST_FM_OPENBLT_DIR")
    if env:
        dirs.append(Path(env))
    if getattr(sys, "frozen", False):  # PyInstaller
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
        dirs += [base / "openblt", Path(sys.executable).parent / "openblt"]
    here = Path(__file__).resolve()
    dirs += [here.parents[1] / "vendor" / "openblt", here.parents[3] / "vendor" / "openblt"]
    return [d for d in dirs if d.is_dir()]
