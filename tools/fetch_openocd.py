"""Download the xPack OpenOCD build for Windows into vendor/openocd/ (bin/ and openocd/scripts).

    python tools/fetch_openocd.py

The app uses it to program over an ST-Link, so nothing has to be installed on the PC.
OpenOCD is GPLv2 (https://openocd.org); the xPack build is from
https://github.com/xpack-dev-tools/openocd-xpack. Pinned by version and SHA-256.
"""

from __future__ import annotations

import hashlib
import io
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path

VERSION = "0.12.0-6"
URL = (f"https://github.com/xpack-dev-tools/openocd-xpack/releases/download/v{VERSION}/"
       f"xpack-openocd-{VERSION}-win32-x64.zip")
SHA256 = "c57724f87219bafde78f61b54fb7f303f456fed9826a3d0ee2d54d461ad58020"


def main() -> int:
    dest = Path(__file__).resolve().parents[1] / "vendor" / "openocd"
    print(f"{URL} -> {dest}")
    with urllib.request.urlopen(URL, timeout=120) as r:
        data = r.read()
    digest = hashlib.sha256(data).hexdigest()
    if digest != SHA256:
        print(f"SHA-256 mismatch: got {digest}, expected {SHA256}")
        return 1
    if dest.exists():
        shutil.rmtree(dest)
    prefix = f"xpack-openocd-{VERSION}/"
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            if not info.filename.startswith(prefix) or info.is_dir():
                continue
            rel = info.filename[len(prefix):]
            if not (rel.startswith("bin/") or rel.startswith("openocd/scripts/") or rel.startswith("licenses/")):
                continue
            out = dest / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(z.read(info))
    (dest / "VERSION.txt").write_text(f"xPack OpenOCD {VERSION}\n")
    print(f"  {len(data)} bytes, sha256 {digest[:16]}…")
    return 0


if __name__ == "__main__":
    sys.exit(main())
