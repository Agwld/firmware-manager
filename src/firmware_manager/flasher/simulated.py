"""A fake flasher for trying the app without a car or adapter."""

from __future__ import annotations

import os
import time

from .base import FlashCancelled, FlashError, FlashJob, NotConnected, Reporter


def _srec_size(path) -> int:
    total = 0
    with open(path, "r", errors="replace") as f:
        for line in f:
            line = line.strip()
            if len(line) < 4 or line[0] != "S" or line[1] not in "123":
                continue
            count = int(line[2:4], 16)
            addr_len = {"1": 2, "2": 3, "3": 4}[line[1]]
            total += count - addr_len - 1
    return total


class SimulatedFlasher:
    name = "simulated"

    def __init__(self, settings=None, speed_bytes_per_s: float = 200_000):
        self.speed = speed_bytes_per_s

    def flash(self, job: FlashJob, report: Reporter) -> None:
        size = _srec_size(job.firmware)
        if size <= 0:
            raise FlashError(f"{job.firmware.name} has no S1/S2/S3 data records")
        report.log(f"[simulated] {job.board.name}: {size} bytes from {job.firmware.name}")
        offline = {x.strip() for x in os.environ.get("SUFST_FM_SIM_OFFLINE", "").split(",") if x.strip()}
        if job.board.id in offline:  # pretend this board is unpowered
            raise NotConnected("The board didn't respond. Check it is powered and connected.")
        steps = 50
        for phase, factor in (("Connecting", 0.05), ("Erasing", 0.3), ("Programming", 1.0)):
            report.log(f"[simulated] {phase}...")
            for i in range(steps + 1):
                if report.cancelled():
                    raise FlashCancelled("Cancelled")
                report.progress(phase, i * 100 // steps)
                time.sleep(size / self.speed * factor / steps)
        report.log("[simulated] Done, new firmware started")
        report.progress("Done", 100)
