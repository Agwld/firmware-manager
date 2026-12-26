import zipfile

from firmware_manager.github import extract_srec, parse_releases, version_key


def _rel(tag, date, assets=(), pre=False, draft=False):
    return {
        "tag_name": tag, "name": tag, "published_at": date, "prerelease": pre, "draft": draft,
        "body": "", "html_url": f"https://github.com/o/r/releases/{tag}",
        "assets": [{"name": n, "size": 10, "url": f"https://api/{n}", "browser_download_url": ""} for n in assets],
    }


def test_parse_sorts_newest_first():
    rels = parse_releases([
        _rel("v1.0.0", "2026-01-01T00:00:00Z"),
        _rel("v1.2.0", "2026-03-01T00:00:00Z"),
        _rel("v1.1.0", "2026-02-01T00:00:00Z"),
    ])
    assert [r.tag for r in rels] == ["v1.2.0", "v1.1.0", "v1.0.0"]


def test_pick_asset_prefers_pattern_then_srec_then_zip():
    r = parse_releases([_rel("v1", "2026-01-01T00:00:00Z", ["VCU.bin", "VCU.elf", "VCU.zip", "VCU.srec"])])[0]
    assert r.pick_asset("*.srec").name == "VCU.srec"
    assert r.pick_asset("*.elf").name == "VCU.elf"
    r2 = parse_releases([_rel("v1", "2026-01-01T00:00:00Z", ["VCU.bin", "VCU-v1.zip"])])[0]
    assert r2.pick_asset("*.srec").name == "VCU-v1.zip"
    r3 = parse_releases([_rel("v1", "2026-01-01T00:00:00Z", ["VCU.bin"])])[0]
    assert r3.pick_asset("*.srec") is None


def test_version_key():
    assert version_key("v1.10.0") > version_key("v1.9.3")
    assert version_key("stag13-v2.0") > version_key("stag13-v1.9")
    assert version_key("nonsense") == (-1,)


def test_extract_srec_from_zip(tmp_path):
    z = tmp_path / "VCU.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("VCU/VCU.srec", "S00300000FC\n")
        f.writestr("VCU/VCU.bin", b"\x00")
    out = extract_srec(z)
    assert out.read_text() == "S00300000FC\n"


def test_list_commits_lists_each_branch_for_repos_github_does_not_build(monkeypatch):
    from firmware_manager.github import NOT_BUILT, GitHubClient

    def commit(sha, day, msg):
        return {"sha": sha * 40, "html_url": "", "commit": {
            "message": msg, "author": {"name": "Ann"}, "committer": {"date": f"2026-12-{day:02d}T10:00:00Z"}}}
    data = {
        "/repos/o/r": {"default_branch": "main"},
        "/repos/o/r/branches?per_page=100": [{"name": "feature/x"}, {"name": "main"}],
        "/repos/o/r/commits?sha=main&per_page=15": [commit("b", 2, "Two\n\nbody"), commit("a", 1, "One")],
        "/repos/o/r/commits?sha=feature%2Fx&per_page=15": [commit("c", 3, "Three"), commit("b", 2, "Two")],
    }
    g = GitHubClient("")
    monkeypatch.setattr(g, "_get_json", lambda url: data[url.replace("https://api.github.com", "")])
    out = g.list_commits("o/r")
    assert [(r.tag, r.branch, r.message) for r in out] == [
        ("c" * 7, "feature/x", "Three"), ("b" * 7, "main", "Two"), ("a" * 7, "main", "One")]
    assert all(r.checks == NOT_BUILT and not r.taggable and not r.assets for r in out)


def test_zip_builds_prefer_the_srec_over_the_elf(tmp_path):
    z = tmp_path / "VCU.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("VCU.elf", b"\x7fELF")
        f.writestr("VCU.srec", "S0030000FC\n")
    assert extract_srec(z).name.endswith("VCU.srec")
