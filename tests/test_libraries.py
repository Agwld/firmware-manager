from firmware_manager.libraries import Library, LibraryStore, parse_gitmodules, repo_of_url

GITMODULES = """
[submodule "lib/rtcan"]
\tpath = lib/rtcan
\turl = https://github.com/sufst/rtcan.git
[submodule "can-defs"]
\tpath = src/can-defs
\turl = git@github.com:sufst/can-defs.git
"""


def test_parse_gitmodules():
    mods = parse_gitmodules(GITMODULES)
    paths = {repo_of_url(u): p for p, u in (mods.items() if isinstance(mods, dict) else mods)}
    assert paths == {"sufst/rtcan": "lib/rtcan", "sufst/can-defs": "src/can-defs"}


def test_repo_of_url():
    assert repo_of_url("https://github.com/sufst/rtcan.git") == "sufst/rtcan"
    assert repo_of_url("git@github.com:sufst/can-defs.git") == "sufst/can-defs"
    assert repo_of_url("https://example.com/x/y") in (None, "")


def test_store_roundtrip(tmp_path):
    s = LibraryStore(tmp_path / "l.json")
    assert {l.id for l in s.libraries} >= {"rtcan", "can-defs"}
    s.upsert(Library(id="tools", name="Tools", repo="sufst/tools", description="Scripts"))
    s.save()
    s2 = LibraryStore(tmp_path / "l.json")
    assert s2.get("tools").repo == "sufst/tools"
    s2.delete("tools")
    assert s2.get("tools") is None
