from firmware_manager.github import parse_releases
from firmware_manager.history import History
from firmware_manager.status import State, compute_status


def releases(*tags):
    return parse_releases([
        {"tag_name": t, "name": t, "published_at": f"2026-0{9 - i}-01T00:00:00Z", "assets": []}
        for i, t in enumerate(tags)
    ])


def test_history_current_and_unsynced(tmp_path):
    h = History(tmp_path / "h.db")
    h.record("vcu", "v1.0.0", "VCU.srec", "aa", "can", "libopenblt", True)
    h.record("vcu", "v1.1.0", "VCU.srec", "bb", "can", "libopenblt", False, "timeout")
    assert h.current("vcu").tag == "v1.0.0"
    assert h.last_attempt("vcu").success is False
    assert len(h.unsynced()) == 2
    rec = h.unsynced()[0]
    h.mark_synced(rec.uid)
    assert len(h.unsynced()) == 1
    assert h.insert(rec) is False  # same uid is ignored
    assert h.current("dash") is None


def test_export_csv(tmp_path):
    h = History(tmp_path / "h.db")
    h.record("vcu", "v1", "a", "s", "can", "sim", True)
    out = tmp_path / "x.csv"
    h.export_csv(out)
    assert "vcu" in out.read_text()


def test_status_states(tmp_path):
    h = History(tmp_path / "h.db")
    rels = releases("v1.2.0", "v1.1.0")
    assert compute_status(None, None, rels).state == State.NEVER_FLASHED
    h.record("vcu", "v1.1.0", "", "", "can", "x", True)
    cur = h.current("vcu")
    assert compute_status(cur, cur, rels).state == State.UP_TO_DATE   # older, but no target to judge by
    assert compute_status(cur, cur, None).state == State.UNKNOWN
    h.record("vcu", "v1.2.0", "", "", "can", "x", True)
    cur = h.current("vcu")
    assert compute_status(cur, cur, rels).state == State.UP_TO_DATE
    h.record("vcu", "v1.3.0", "", "", "can", "x", False)
    assert compute_status(cur, h.last_attempt("vcu"), rels).state == State.LAST_FLASH_FAILED
    h.record("vcu", "local:test.srec", "", "", "usb", "x", True)
    cur = h.current("vcu")
    assert compute_status(cur, cur, rels).state == State.LOCAL_BUILD


def test_prerelease_newer_than_latest_counts_as_up_to_date():
    rels = parse_releases([
        {"tag_name": "v2.0-rc1", "published_at": "2026-05-01T00:00:00Z", "prerelease": True, "assets": []},
        {"tag_name": "v1.9", "published_at": "2026-04-01T00:00:00Z", "assets": []},
    ])
    from firmware_manager.history import FlashRecord
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    cur = FlashRecord("u", "vcu", "v2.0-rc1", "", "", "", "", True, "", now, now, "", "")
    assert compute_status(cur, cur, rels).state == State.UP_TO_DATE


def test_simulator_runs_are_never_uploaded(tmp_path):
    h = History(tmp_path / "h.db")
    h.record("vcu", "v1.0.0", "VCU.srec", "aa", "can", "simulated", True)
    assert h.current("vcu").tag == "v1.0.0" and h.unsynced() == []
