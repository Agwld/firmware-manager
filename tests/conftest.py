import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Every test gets its own data folder so nothing touches the real one."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("SUFST_FM_HOME", str(home))
    monkeypatch.setenv("SUFST_FM_SIM_ADAPTERS", "peak_pcanusb:0")  # never probe real CAN drivers in tests
    return home


def make_srec(path: Path, base: int, data: bytes, rec_len: int = 16) -> Path:
    """Write `data` at `base` as S3 records (+ S7 terminator)."""
    lines = ["S0030000FC"]
    for off in range(0, len(data), rec_len):
        chunk = data[off:off + rec_len]
        addr = base + off
        body = bytes([len(chunk) + 5]) + addr.to_bytes(4, "big") + chunk
        cs = (~sum(body)) & 0xFF
        lines.append("S3" + body.hex().upper() + f"{cs:02X}")
    body = bytes([5]) + base.to_bytes(4, "big")
    lines.append("S7" + body.hex().upper() + f"{(~sum(body)) & 0xFF:02X}")
    path.write_text("\n".join(lines) + "\n")
    return path


@pytest.fixture
def srec(tmp_path):
    def _make(name="fw.srec", base=0x08010000, data=None):
        data = data if data is not None else bytes((i * 7) & 0xFF for i in range(3000))
        return make_srec(tmp_path / name, base, data)
    return _make
