"""Flashing backends. All talk to the OpenBLT bootloader on the board."""

from __future__ import annotations

from ..config import Settings
from .base import FlashCancelled, FlashError, FlashJob, Flasher, NotConnected, PrintReporter, Reporter


def make_flasher(settings: Settings) -> Flasher:
    if settings.backend == "libopenblt" and settings.transport == "stlink":
        from .stlink import StLinkFlasher

        return StLinkFlasher(settings)
    if settings.backend == "libopenblt":
        from .libopenblt import LibOpenBltFlasher

        return LibOpenBltFlasher(settings)
    if settings.backend == "simulated":
        from .simulated import SimulatedFlasher

        return SimulatedFlasher(settings)
    raise FlashError(f"Unknown backend '{settings.backend}'")


__all__ = [
    "FlashCancelled", "FlashError", "FlashJob", "Flasher", "NotConnected", "PrintReporter", "Reporter", "make_flasher",
]
