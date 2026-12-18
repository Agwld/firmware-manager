"""Download OpenBLT's prebuilt Windows host binaries into vendor/openblt/.

    python tools/fetch_openblt.py

LibOpenBLT and BootCommander are part of OpenBLT (GPLv3, https://github.com/feaser/openblt).
They are pinned to one commit so every build of the app flashes the same way.
"""

from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path

OPENBLT_COMMIT = "cb5ec4790180432672060ee03a670623246669c7"  # LibOpenBLT 1.06.00
FILES = ["Host/libopenblt.dll", "Host/BootCommander.exe", "Host/libseednkey.dll", "Doc/license.html"]
BASE = f"https://raw.githubusercontent.com/feaser/openblt/{OPENBLT_COMMIT}/"


def main() -> int:
    dest = Path(__file__).resolve().parents[1] / "vendor" / "openblt"
    dest.mkdir(parents=True, exist_ok=True)
    for rel in FILES:
        target = dest / Path(rel).name
        print(f"{rel} -> {target}")
        try:
            with urllib.request.urlopen(BASE + rel, timeout=60) as r:
                data = r.read()
        except Exception as exc:  # license file name may move between versions
            if rel.startswith("Doc/"):
                print(f"  skipped ({exc})")
                continue
            raise
        target.write_bytes(data)
        print(f"  {len(data)} bytes, sha256 {hashlib.sha256(data).hexdigest()[:16]}…")
    (dest / "VERSION.txt").write_text(f"feaser/openblt @ {OPENBLT_COMMIT}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
