import sqlite3
import subprocess

import pytest

from firmware_manager.github import Release
from firmware_manager.history import History
from firmware_manager.localbuild import LocalBuild, display_tag, find_image, git_info, promotes_to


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
    (r / "build" / "release").mkdir(parents=True)
    (r / "build" / "release" / "VCU.srec").write_text("S0030000FC\n")
    return r


def test_clean_build(repo):
    b = git_info(repo / "build" / "release" / "VCU.srec")
    assert b and len(b.commit) == 40 and b.branch == "main" and not b.dirty
    assert b.tag == f"local:{b.commit[:7]}"
    assert b.describe() == f"local build {b.commit[:7]} (main)"
    assert LocalBuild.loads(b.dumps()) == b


def test_modified_build_never_promotes(repo):
    (repo / "main.c").write_text("int main(void) { return 1; }\n")
    b = git_info(repo / "build" / "release" / "VCU.srec")
    assert b.dirty and b.tag.endswith("+modified")
    rel = Release("v1.0.0", "", None, False, False, "", "", commit=b.commit)
    assert promotes_to(b, [rel]) is None
    assert display_tag(b.tag, b.dumps()) == f"local build {b.short} (modified)"


def test_clean_build_promotes_once_tagged(repo):
    b = git_info(repo / "build" / "release" / "VCU.srec")
    other = Release("v0.9.0", "", None, False, False, "", "", commit="f" * 40)
    assert promotes_to(b, [other]) is None
    rel = Release("v1.0.0", "", None, False, False, "", "", commit=b.commit)
    assert promotes_to(b, [other, rel]) is rel


def test_not_a_git_repo(tmp_path):
    f = tmp_path / "x.srec"
    f.write_text("S0030000FC\n")
    assert git_info(f) is None
    assert display_tag("local:x.srec") == "file x.srec"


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
    b = LocalBuild("a" * 40, "main", False)
    rec = h.record("vcu", b.tag, "VCU.srec", "abc", "can", "x", True, build=b.dumps())
    assert h.current("vcu").build == b.dumps()
    assert rec.to_json()["build"] == b.dumps()
    h.record("vcu", "local:" + "b" * 7, "VCU.srec", "def", "can", "x", True)
    assert len(h.for_board("vcu")) == 2  # every local flash gets its own entry, newest wins
    assert h.current("vcu").sha256 == "def"
