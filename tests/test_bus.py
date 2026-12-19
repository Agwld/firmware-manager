"""Discovery replies and the live bus view."""

import pytest

from firmware_manager.bus import decode_reply, detect_adapters, encode_reply


def test_reply_round_trip():
    raw = encode_reply(3, "v2.1.0", "a1b2c9f", dirty=True)
    assert len(raw) == 8 and raw[0] == 0x81
    rep = decode_reply(raw)
    assert (rep.slot, rep.version, rep.commit, rep.dirty) == (3, "v2.1.0", "a1b2c", True)
    assert rep.matches("2.1.0") and not rep.matches("v2.0.9")


def test_reply_without_commit_and_junk():
    assert decode_reply(encode_reply(0, "1.0.0")).commit == ""
    assert decode_reply(b"\x01\x02") is None
    assert decode_reply(bytes(8)) is None


def test_simulated_adapters(monkeypatch):
    monkeypatch.setenv("SUFST_FM_SIM_ADAPTERS", "peak_pcanusb:0,kvaser_canlib:1")
    found = detect_adapters()
    assert [(a.device, a.channel) for a in found] == [("peak_pcanusb", 0), ("kvaser_canlib", 1)]
    assert found[1].label == "Kvaser · channel 1"
    monkeypatch.setenv("SUFST_FM_SIM_ADAPTERS", "")
    assert detect_adapters() == []
