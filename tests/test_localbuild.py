import sqlite3
import subprocess
from datetime import datetime, timezone

import pytest

from firmware_manager.github import Release, merge_builds, parse_builds
from firmware_manager.history import History
from firmware_manager.image import hash_file, load, read_elf, write_srec
from firmware_manager.localbuild import LocalBuild, find_image, git_info, inspect, resolve

DATA = bytes((i * 7) & 0xFF for i in range(300))


def _git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "vcu"
    r.mkdir()
    _git(r, "init", "-q", "-b", "main")
    _git(r, "config", "user.email", "t@example.com")
    _git(r, "config", "user.name", "t")
    (r / "main.c").write_text("int main(void) { return 0; }\n")
    (r / ".gitignore").write_text("build/\n")
    _git(r, "add", ".")
    _git(r, "commit", "-qm", "first")
    (r / "build").mkdir()
    write_srec([(0x08008000, DATA)], r / "build" / "VCU.srec")
    return r


def _build(commit, hashes, tag="19/12/26-1"):
    return Release(tag, tag, datetime(2026, 12, 19, tzinfo=timezone.utc), False, False, "", "",
                   commit=commit, kind="build", date_name=tag, hashes=hashes)


# --- images -------------------------------------------------------------------
def test_same_image_same_hash_in_any_format(tmp_path):
    srec = write_srec([(0x08008000, DATA)], tmp_path / "a.srec")
    hexf = tmp_path / "a.hex"
    lines = [":020000040800F2"]
    for off in range(0, len(DATA), 16):
        chunk = DATA[off:off + 16]
        addr = 0x8000 + off
        body = bytes([len(chunk), addr >> 8, addr & 0xFF, 0]) + chunk
        lines.append(":" + (body + bytes([(-sum(body)) & 0xFF])).hex().upper())
    lines.append(":00000001FF")
    hexf.write_text("\n".join(lines))
    assert load(hexf) == load(srec) == [(0x08008000, DATA)]
    assert hash_file(hexf) == hash_file(srec)


def test_elf_load_segments():
    import struct
    ph = struct.pack("<IIIIIIII", 1, 0x100, 0x20000000, 0x08008000, len(DATA), len(DATA), 5, 4)
    hdr = b"\x7fELF\x01\x01\x01" + bytes(9) + struct.pack("<HHIIIIIHHHHHH", 2, 40, 1, 0, 52, 0, 0, 52, 32, 1, 0, 0, 0)
    blob = hdr + ph
    blob += bytes(0x100 - len(blob)) + DATA
    assert read_elf(blob) == [(0x08008000, DATA)]   # load address, not run address


# --- CI builds ------------------------------------------------------------------
def test_builds_named_by_commit_with_uk_date_order():
    def run(n, sha, when, ok="success"):
        return {"id": n, "run_number": n, "head_sha": sha, "conclusion": ok, "created_at": when,
                "head_branch": "main", "head_commit": {"message": f"msg {n}\n\nbody", "author": {"name": "Sam"}},
                "repository": {"full_name": "sufst/vcu"}}
    runs = [run(1, "a" * 40, "2026-12-18T23:30:00Z"), run(2, "b" * 40, "2026-12-19T09:00:00Z"),
            run(3, "c" * 40, "2026-12-19T10:00:00Z", "failure"), run(4, "d" * 40, "2026-12-19T11:00:00Z"),
            run(5, "b" * 40, "2026-12-19T12:00:00Z")]   # rebuild of the same commit: not a new build
    arts = [{"id": 9, "name": "VCU.srec--" + "f" * 64, "workflow_run": {"id": 4}, "size_in_bytes": 10}]
    builds = parse_builds(runs, arts)
    assert [b.tag for b in builds] == ["ddddddd", "ccccccc", "bbbbbbb", "aaaaaaa"]
    assert builds[1].checks == "build_failed"   # a failed commit shows, marked, with nothing to program
    builds = [b for b in builds if b.usable]
    assert [b.date_name for b in builds] == ["19/12/26-2", "19/12/26-1", "18/12/26-1"]
    newest = builds[0]
    assert newest.kind == "build" and newest.message == "msg 4" and newest.author == "Sam"
    assert newest.hashes == {"VCU.srec": "f" * 64}
    assert newest.assets[0].download_url.endswith("/repos/sufst/vcu/actions/artifacts/9/zip")
    assert "msg 4" in newest.tooltip and "Sam" in newest.tooltip


def test_winter_time_and_paging_cut():
    runs = [{"id": i, "run_number": i, "head_sha": str(i) * 40, "conclusion": "success",
             "created_at": t} for i, t in ((1, "2026-12-17T10:00:00Z"), (2, "2026-12-18T10:00:00Z"))]
    assert [b.date_name for b in parse_builds(runs, [], complete=False)] == ["18/12/26-1"]


def test_tag_replaces_date_name():
    b = _build("a" * 40, {"VCU.srec": "x"})
    rel = Release("v2.1", "v2.1", datetime(2026, 12, 20, tzinfo=timezone.utc), False, False, "", "", commit="a" * 40)
    merged = merge_builds([rel], [b])
    assert [r.tag for r in merged] == ["v2.1"] and merged[0].date_name == "19/12/26-1"
    assert merged[0].hashes == {"VCU.srec": "x"}


def test_tagging_an_old_build_keeps_its_place():
    old = _build("a" * 40, {}, tag="aaaaaaa")
    new = _build("b" * 40, {}, tag="bbbbbbb")
    new.published_at = datetime(2026, 12, 19, 12, tzinfo=timezone.utc)
    rel = Release("v1.0", "v1.0", datetime(2026, 12, 20, tzinfo=timezone.utc), False, False, "", "", commit="a" * 40)
    assert [r.tag for r in merge_builds([rel], [new, old])] == ["bbbbbbb", "v1.0"]


# --- local builds ------------------------------------------------------------------
def test_clean_build_takes_ci_name_only_if_identical(repo):
    image = repo / "build" / "VCU.srec"
    b = inspect(image)
    assert b.source == "local" and not b.dirty and b.branch == "main"
    assert resolve(b, []) == ("pending", None)                     # CI hasn't built it yet
    same = _build(b.commit, {"VCU.srec": b.image})
    assert resolve(b, [same]) == ("ci", same)
    other = _build(b.commit, {"VCU.srec": "0" * 64})
    assert resolve(b, [other])[0] == "untrackable"                 # built differently: can't trace it


def test_uncommitted_changes_kept_with_the_flash(repo):
    (repo / "main.c").write_text("int main(void) { return 1; }\n")
    (repo / "new.c").write_text("x")
    b = inspect(repo / "build" / "VCU.srec")
    assert b.dirty and "return 1" in b.diff and b.untracked == ["new.c"]
    assert resolve(LocalBuild.loads(b.dumps()), [_build(b.commit, {"VCU.srec": b.image})])[0] == "modified"


def test_forwarded_file_matched_by_hash(tmp_path):
    f = write_srec([(0x08008000, DATA)], tmp_path / "from-whatsapp.srec")
    assert git_info(f) is None
    known = _build("e" * 40, {"VCU.srec": hash_file(f)})
    b = inspect(f, [known])
    assert b.source == "ci" and b.commit == "e" * 40
    unknown = inspect(f, [])
    assert unknown.source == "unknown" and resolve(unknown, [])[0] == "unknown"
    assert resolve(unknown, [known]) == ("ci", known)   # CI build turned up later


def test_find_image_in_build_folder(repo):
    assert find_image(repo / "build").name == "VCU.srec"
    assert find_image(repo / "nothing") is None


def test_history_keeps_build_and_upgrades_old_databases(tmp_path):
    path = tmp_path / "h.db"
    db = sqlite3.connect(path)  # a database from before local-build tracking
    db.executescript("""CREATE TABLE flashes (id INTEGER PRIMARY KEY AUTOINCREMENT, uid TEXT NOT NULL UNIQUE,
        synced INTEGER NOT NULL DEFAULT 0, board_id TEXT NOT NULL, tag TEXT NOT NULL, asset TEXT NOT NULL,
        sha256 TEXT NOT NULL, transport TEXT NOT NULL, backend TEXT NOT NULL, success INTEGER NOT NULL,
        message TEXT NOT NULL DEFAULT '', started_at TEXT NOT NULL, finished_at TEXT NOT NULL,
        user TEXT NOT NULL DEFAULT '', host TEXT NOT NULL DEFAULT '');""")
    db.close()
    h = History(path)
    b = LocalBuild("local", "a" * 40, "main", image="i")
    rec = h.record("vcu", b.tag, "VCU.srec", "abc", "can", "x", True, build=b.dumps())
    assert LocalBuild.loads(h.current("vcu").build) == b
    assert rec.to_json()["build"] == b.dumps()
    h.record("vcu", "local:" + "b" * 7, "VCU.srec", "def", "can", "x", True)
    assert len(h.for_board("vcu")) == 2  # every local flash gets its own entry, newest wins
    assert h.current("vcu").sha256 == "def"


def test_failed_and_running_commits_show_but_cant_be_tagged():
    def run(n, sha, ok="success", path=".github/workflows/firmware.yml", wf=1, status="completed"):
        return {"id": n, "run_number": n, "head_sha": sha, "conclusion": ok if status == "completed" else None,
                "status": status, "path": path, "workflow_id": wf, "created_at": f"2026-12-19T1{n}:00:00Z",
                "repository": {"full_name": "sufst/vcu"}}
    tests = ".github/workflows/tests.yml"
    runs = [run(1, "a" * 40), run(2, "b" * 40, "failure"), run(3, "c" * 40),
            run(4, "c" * 40, "failure", tests, 2), run(5, "d" * 40, status="in_progress"),
            run(6, "e" * 40), run(7, "e" * 40, status="queued", path=tests, wf=2),
            run(8, "a" * 40, "failure", tests, 2), run(9, "a" * 40, "success", tests, 2)]   # re-run passed
    arts = [{"id": 20 + n, "name": f"VCU.srec--{n}", "workflow_run": {"id": n}, "size_in_bytes": 1} for n in (1, 3, 6)]
    by = {b.commit[0]: b for b in parse_builds(runs, arts)}
    assert by["a"].checks == "" and by["a"].taggable and by["a"].usable
    assert by["b"].checks == "build_failed" and not by["b"].assets and not by["b"].usable
    assert by["c"].checks == "checks_failed" and by["c"].usable and not by["c"].taggable
    assert by["d"].checks == "building" and not by["d"].usable
    assert by["e"].checks == "checks_running" and not by["e"].taggable
    assert [b.date_name for b in parse_builds(runs, arts)] == ["19/12/26-3", "", "19/12/26-2", "", "19/12/26-1"]
