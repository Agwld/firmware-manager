import pytest

from fake_github import FakeGitHub
from firmware_manager.config import boards_to_text, load_boards
from firmware_manager.history import History
from firmware_manager.sharedstate import (
    BOARDS_PATH, PACKAGES_PATH, ConflictError, StateRepo, _ShaCache,
)


def pc(gh, tmp_path, name):
    hist = History(tmp_path / f"{name}.db")
    repo = StateRepo(gh.repo, "token", session=gh.session(), sha_cache=_ShaCache(tmp_path / f"{name}.json"))
    return hist, repo


def test_two_pcs_share_flash_history(tmp_path):
    gh = FakeGitHub()
    h1, r1 = pc(gh, tmp_path, "pc1")
    h2, r2 = pc(gh, tmp_path, "pc2")

    res = r1.sync(h1)  # empty repo
    assert res.missing == [BOARDS_PATH, PACKAGES_PATH, "libraries.json", "bootloaders.json", "team.json"]

    h1.record("vcu", "v1.0.0", "VCU.srec", "abc", "can", "libopenblt", True)
    res = r1.sync(h1, {"vcu": "VCU"})
    assert res.uploaded == 1 and not h1.unsynced()
    assert gh.commits[-1].startswith("VCU → v1.0.0")

    res = r2.sync(h2)
    assert res.imported == 1
    assert h2.current("vcu").tag == "v1.0.0"

    # both flash at once while offline, then reconnect: no conflicts, both kept
    gh.offline = True
    h1.record("dash", "v2.0", "", "", "can", "x", True)
    h2.record("vcu", "v1.1.0", "", "", "can", "x", False, "timeout")
    with pytest.raises(ConnectionError):
        r1.sync(h1)
    gh.offline = False
    r1.sync(h1)
    r2.sync(h2)
    r1.sync(h1)
    assert len(h1.uids()) == len(h2.uids()) == 3
    assert h1.last_attempt("vcu").success is False
    assert h1.current("vcu").tag == "v1.0.0"


def test_boards_file_conflict_detected(tmp_path):
    gh = FakeGitHub()
    h1, r1 = pc(gh, tmp_path, "pc1")
    h2, r2 = pc(gh, tmp_path, "pc2")
    r1.sync(h1)
    r1.push_file("boards", BOARDS_PATH, boards_to_text(load_boards()), "Add board list")

    res = r2.sync(h2)
    assert res.boards_text is not None  # pc2 pulls it
    r2.push_file("boards", BOARDS_PATH, res.boards_text + "# pc2 edit\n", "edit 2")

    with pytest.raises(ConflictError):  # pc1 is stale
        r1.push_file("boards", BOARDS_PATH, "# pc1 edit\n", "edit 1")
    res = r1.sync(h1)
    assert res.boards_text.endswith("# pc2 edit\n")
    r1.push_file("boards", BOARDS_PATH, res.boards_text + "# pc1 edit\n", "edit 1")
    assert gh.files[BOARDS_PATH].decode().endswith("# pc1 edit\n")


def test_unchanged_files_not_redownloaded(tmp_path):
    gh = FakeGitHub()
    h1, r1 = pc(gh, tmp_path, "pc1")
    r1.sync(h1)
    r1.push_file("packages", PACKAGES_PATH, '{"packages": [], "active_id": ""}', "Add packages")
    assert r1.sync(h1).packages_text is None


def test_empty_repo_reads_as_empty_not_missing(tmp_path):
    gh = FakeGitHub()   # no commits yet: the tree answers 409, the repo itself must still be found
    _h, r = pc(gh, tmp_path, "pc")
    assert r.tree() == {}


@pytest.mark.parametrize("setup, says", [
    (dict(visible=False), "signed in as ann, who can't see team/state. The repo owner must add ann"),
    (dict(push=False), "signed in as ann, who can read team/state but not write to it"),
    (dict(scopes="read:user"), "signed in as ann, but the sign-in has no private repo access"),
])
def test_access_errors_name_the_account_and_what_it_lacks(tmp_path, setup, says):
    from firmware_manager.sharedstate import SyncError

    gh = FakeGitHub()
    for k, v in setup.items():
        setattr(gh, k, v)
    h, r = pc(gh, tmp_path, "pc")
    r.s.headers["Authorization"] = "Bearer x"
    h.record("vcu", "v1.0.0", "VCU.srec", "abc", "can", "libopenblt", True)
    with pytest.raises(SyncError, match=says.replace("(", r"\(")):
        r.sync(h)


def test_packages_saved_as_suites_json_before_the_rename_still_load(tmp_path):
    import json as _json

    from firmware_manager.packages import PackageStore

    old = {"active_id": "a", "suites": [{"id": "a", "name": "Launch control", "versions": {"vcu": "v1"}}]}
    (tmp_path / "suites.json").write_text(_json.dumps(old))
    store = PackageStore(tmp_path / "packages.json")
    assert [p.name for p in store.packages] == ["Launch control"] and store.active_id == "a"
    assert (tmp_path / "packages.json").exists()   # carried over under the new name

    gh = FakeGitHub()
    gh.files["suites.json"] = _json.dumps(old).encode()
    h, r = pc(gh, tmp_path, "pc")
    res = r.sync(h)
    assert PACKAGES_PATH in res.missing and "Launch control" in res.packages_text
