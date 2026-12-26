

def test_opens_a_database_from_the_first_version(tmp_path):
    """The first release had no uid/synced/build columns: opening it must not crash."""
    import sqlite3

    from firmware_manager.history import History as H

    path = tmp_path / "old.sqlite3"
    db = sqlite3.connect(path)
    db.executescript("""CREATE TABLE flashes (id INTEGER PRIMARY KEY AUTOINCREMENT, board_id TEXT NOT NULL,
        tag TEXT NOT NULL, asset TEXT NOT NULL, sha256 TEXT NOT NULL, transport TEXT NOT NULL,
        backend TEXT NOT NULL, success INTEGER NOT NULL, message TEXT NOT NULL DEFAULT '',
        started_at TEXT NOT NULL, finished_at TEXT NOT NULL, user TEXT NOT NULL DEFAULT '',
        host TEXT NOT NULL DEFAULT '');
        INSERT INTO flashes (board_id, tag, asset, sha256, transport, backend, success, started_at, finished_at)
        VALUES ('vcu', 'v1.0.0', 'VCU.srec', 'x', 'can', 'libopenblt', 1,
                '2026-12-01T10:00:00+00:00', '2026-12-01T10:01:00+00:00');""")
    db.commit()
    db.close()
    h = H(path)
    recs = h.recent(10)
    assert [r.tag for r in recs] == ["v1.0.0"] and recs[0].uid.startswith("20261201T100100-")
    assert h.unsynced() and h.current("vcu").tag == "v1.0.0"
    h.record("vcu", "v1.1.0", "VCU.srec", "y", "can", "simulated", True)
    assert H(path).current("vcu").tag == "v1.1.0"
