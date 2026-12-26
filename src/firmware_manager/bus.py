"""Talking to the car's CAN bus outside of flashing: which adapters are plugged in, and which
boards are answering (and what they say they run).

Discovery (see docs/discovery.md): the PC sends 0x7E4 [0x01]. Every running app with a
bootloader slot answers on its slot's RESP id with 8 bytes:

    0x81, slot, major, minor, patch, c0, c1, c2

c0..c2 hold the first 5 hex digits of the git commit the firmware was built from (20 bits,
big-endian, in the low bits) and bit 23 is set when the build had uncommitted changes. The
bootloader ignores 0x7E4, so the probe never disturbs a board.

Raw CAN access goes through python-can, which supports the same adapters as LibOpenBLT.
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass

from .config import Board, Settings

# One user of the CAN adapter at a time: most drivers (PCAN included) refuse a second open of a
# channel, so a bus check and programming must never overlap.
BUS_LOCK = threading.Lock()

TRIGGER_ID = 0x7E4
DISCOVER = 0x01
REPLY = 0x81

# LibOpenBLT device name -> python-can interface and how to name channel n
ADAPTERS = {
    "peak_pcanusb": ("pcan", lambda n: f"PCAN_USBBUS{n + 1}"),
    "kvaser_canlib": ("kvaser", lambda n: n),
    "vector_xldriver": ("vector", lambda n: n),
    "ixxat_vcidriver": ("ixxat", lambda n: n),
    "can0": ("socketcan", lambda n: "can0"),
}


@dataclass
class Adapter:
    device: str      # LibOpenBLT device name
    channel: int
    label: str


@dataclass
class Reported:
    """What a board said about itself in reply to discovery."""
    slot: int
    version: str     # "v1.2.3"
    commit: str      # 5 hex digits, "" if the board doesn't know
    dirty: bool

    def matches(self, tag: str) -> bool:
        return tag.lstrip("v") == self.version.lstrip("v")


def decode_reply(data: bytes) -> Reported | None:
    if len(data) < 8 or data[0] != REPLY:
        return None
    raw = (data[5] << 16) | (data[6] << 8) | data[7]
    commit = raw & 0xFFFFF
    return Reported(slot=data[1], version=f"v{data[2]}.{data[3]}.{data[4]}",
                    commit=f"{commit:05x}" if commit else "", dirty=bool(raw & 0x800000))


def encode_reply(slot: int, version: str, commit: str = "", dirty: bool = False) -> bytes:
    """The bytes a board sends; used by the simulator and tests, and documents the format."""
    major, minor, patch = (int(x) for x in version.lstrip("v").split(".")[:3])
    raw = (int(commit[:5], 16) if commit else 0) | (0x800000 if dirty else 0)
    return bytes([REPLY, slot, major, minor, patch, (raw >> 16) & 0xFF, (raw >> 8) & 0xFF, raw & 0xFF])


def _label(device: str, channel: int) -> str:
    from .config import KNOWN_CAN_DEVICES

    name = dict(KNOWN_CAN_DEVICES).get(device, device).split(" (")[0]
    return name if channel == 0 else f"{name} · channel {channel}"


def detect_adapters() -> list[Adapter] | None:
    """Adapters that are plugged in now, or None if this can't be checked here."""
    if os.environ.get("SUFST_FM_SIM_ADAPTERS") is not None:  # simulator / tests
        found = []
        for item in filter(None, os.environ["SUFST_FM_SIM_ADAPTERS"].split(",")):
            dev, _, ch = item.partition(":")
            found.append(Adapter(dev, int(ch or 0), _label(dev, int(ch or 0))))
        return found
    try:
        import can
    except ImportError:
        return None
    found: list[Adapter] = []
    for device, (iface, chan) in ADAPTERS.items():
        try:
            configs = can.detect_available_configs(interfaces=[iface])
        except Exception:
            continue
        for cfg in configs:
            for n in range(16):
                if cfg.get("channel") == chan(n):
                    found.append(Adapter(device, n, _label(device, n)))
                    break
    return found


def discover(settings: Settings, boards: list[Board], timeout: float = 0.3) -> dict[str, Reported]:
    """Ask every board on the bus what it runs. Returns {board_id: Reported} for those that answered.

    Raises RuntimeError if the adapter can't be opened (unplugged, in use, no driver)."""
    by_rx = {b.can.rx_id: b for b in boards}
    if settings.backend == "simulated":
        return _simulated(boards)
    if settings.can_device not in ADAPTERS:
        raise RuntimeError(f"Can't check the bus with {settings.can_device}")
    import can

    iface, chan = ADAPTERS[settings.can_device]
    if not BUS_LOCK.acquire(blocking=False):
        raise BusBusy("Programming")
    try:
        return _discover(can, iface, chan, settings, by_rx, timeout)
    finally:
        BUS_LOCK.release()


class BusBusy(RuntimeError):
    """The adapter is in use by programming: skip this check."""


def _discover(can, iface, chan, settings, by_rx, timeout) -> dict[str, Reported]:
    try:
        bus = can.Bus(interface=iface, channel=chan(settings.can_channel), bitrate=settings.can_bitrate)
    except Exception as exc:
        raise RuntimeError(f"Couldn't open the CAN adapter: {exc}") from exc
    found: dict[str, Reported] = {}
    try:
        bus.send(can.Message(arbitration_id=TRIGGER_ID, data=[DISCOVER], is_extended_id=False))
        end = time.monotonic() + timeout
        while (left := end - time.monotonic()) > 0:
            msg = bus.recv(left)
            if msg is None:
                break
            b = by_rx.get(msg.arbitration_id)
            rep = decode_reply(bytes(msg.data)) if b else None
            if b and rep:
                found[b.id] = rep
    finally:
        bus.shutdown()
    return found


def _simulated(boards: list[Board]) -> dict[str, Reported]:
    """Simulator: every board answers except those in SUFST_FM_SIM_OFFLINE. Versions come from
    SUFST_FM_SIM_VERSIONS ("vcu=v1.2.3,dash=v1.0.0"); boards without one report nothing."""
    offline = set(filter(None, os.environ.get("SUFST_FM_SIM_OFFLINE", "").split(",")))
    versions = dict(x.split("=", 1) for x in filter(None, os.environ.get("SUFST_FM_SIM_VERSIONS", "").split(",")))
    out = {}
    for b in boards:
        if b.id in offline or b.id not in versions:
            continue
        out[b.id] = decode_reply(encode_reply(b.can_slot or 0, versions[b.id], "a1b2c"))
    return out
