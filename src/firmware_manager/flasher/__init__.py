"""Flashing backends. All talk to the OpenBLT bootloader on the board."""

from __future__ import annotations

from ..config import Settings
from .base import FlashCancelled, FlashError, FlashJob, Flasher, PrintReporter, Reporter


def make_flasher(settings: Settings) -> Flasher:
    if settings.backend == "libopenblt":
        from .libopenblt import LibOpenBltFlasher

        return LibOpenBltFlasher(settings)
    if settings.backend == "bootcommander":
        from .bootcommander import BootCommanderFlasher

        return BootCommanderFlasher(settings)
    if settings.backend == "simulated":
        from .simulated import SimulatedFlasher

        return SimulatedFlasher(settings)
    raise FlashError(f"Unknown backend '{settings.backend}'")


__all__ = [
    "FlashCancelled", "FlashError", "FlashJob", "Flasher", "PrintReporter", "Reporter", "make_flasher",
]
