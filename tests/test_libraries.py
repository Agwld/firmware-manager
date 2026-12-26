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


DBC_A = """
BO_ 593 Wheel_Speeds: 8 VCU
 SG_ WHEEL_FR_SPEED : 48|16@1- (0.01,0) [-327.68|327.67] "m/s" Vector__XXX
 SG_ WHEEL_FL_SPEED : 32|16@1- (0.01,0) [-327.68|327.67] "m/s" Vector__XXX

BO_ 1653 Pedal_Box_Digital: 1 Pedal_Box
 SG_ BSPD_Status : 0|1@1+ (1,0) [0|1] "bool" Vector__XXX

BO_ 263 VCU_Launch_Ctrl: 2 VCU
 SG_ Launch_State : 0|8@1+ (1,0) [0|255] "" Vector__XXX
"""

DBC_B = """
BO_ 593 Wheel_Speeds: 8 VCU
 SG_ WHEEL_FR_SPEED : 48|16@1+ (0.01,0) [0|655.35] "m/s" Vector__XXX
 SG_ WHEEL_FL_SPEED : 32|16@1- (0.01,0) [-327.68|327.67] "m/s" Vector__XXX

BO_ 1653 Pedal_Box_Digital: 1 Pedal_Box
 SG_ BSPD_Status : 0|1@1+ (1,0) [0|1] "" Vector__XXX
"""


def test_dbc_diff_reports_only_what_changes_decoding():
    from firmware_manager.libraries import dbc_diff, parse_dbc

    a, b = parse_dbc(DBC_A), parse_dbc(DBC_B)
    assert a["Wheel_Speeds"][0] == 593 and len(a["Wheel_Speeds"][2]) == 2
    # signedness matters; a unit change ("bool" -> "") doesn't
    assert dbc_diff(a, b, "VCU", "Dashboard") == [
        "VCU_Launch_Ctrl: only in VCU", "Wheel_Speeds: WHEEL_FR_SPEED differ"]


class _Resp:
    def __init__(self, code, data=None, text=""):
        self.status_code, self.ok, self._d, self.text = code, code < 400, data, text

    def json(self):
        return self._d


class _FakeGitHub:
    """Two boards pinning can-defs at different commits; the dash also has lvgl."""
    timeout = 5

    def __init__(self):
        import base64
        b64 = lambda t: base64.b64encode(t.encode()).decode()
        self.files = {
            ("sufst/vcu", "c1", ".gitmodules"): {"content": b64(
                '[submodule "x"]\n path = lib/can-defs\n url = https://github.com/sufst/can-defs\n')},
            ("sufst/vcu", "c1", "lib/can-defs"): {"type": "submodule", "sha": "pinA"},
            ("sufst/dash", "", ".gitmodules"): {"content": b64(
                '[submodule "x"]\n path = can-defs\n url = https://github.com/sufst/can-defs\n'
                '[submodule "y"]\n path = lvgl\n url = https://github.com/lvgl/lvgl\n')},
            ("sufst/dash", "", "can-defs"): {"type": "submodule", "sha": "pinB"},
        }
        self.dbc = {"pinA": DBC_A, "pinB": DBC_B}
        self.session = self

    def get(self, url, timeout=None, headers=None):
        from urllib.parse import parse_qs, urlparse
        u = urlparse(url)
        parts = u.path.split("/")[2:]
        repo, rest = "/".join(parts[:2]), parts[2:]
        ref = parse_qs(u.query).get("ref", [""])[0]
        if rest[0] == "commits":
            path = parse_qs(u.query).get("path", [""])[0]
            date = {"dbc": "2026-10-25T00:00:00Z", "out": "2026-10-20T00:00:00Z"}.get(path, "2026-10-25T00:00:00Z")
            return _Resp(200, [{"sha": "latest", "commit": {"message": "Update", "committer": {"date": date}}}])
        if rest[0] == "compare":
            pin = rest[1].split("...")[0]
            return _Resp(200, {"ahead_by": 0 if pin == "pinA" else 3, "behind_by": 4 if pin == "pinA" else 0})
        path = "/".join(rest[1:])
        if repo == "sufst/can-defs":
            if path == "dbc":
                return _Resp(200, [{"type": "file", "name": "CAN-S.dbc", "path": "dbc/CAN-S.dbc"}])
            return _Resp(200, None, self.dbc[ref])
        d = self.files.get((repo, ref, path))
        return _Resp(200, d) if d else _Resp(404)


def test_fetch_info_compares_what_each_board_was_built_with():
    from firmware_manager.config import Board
    from firmware_manager.libraries import DEFAULTS, fetch_info

    boards = [Board(id="vcu", name="VCU", repo="sufst/vcu"), Board(id="dash", name="Dashboard", repo="sufst/dash")]
    scan = fetch_info(_FakeGitHub(), [Library(**d) for d in DEFAULTS], boards, {"vcu": ("c1", "on the car")})
    info = scan.infos["can-defs"]
    vcu, dash = info.used_by
    assert (vcu.pinned, vcu.behind, vcu.ahead, vcu.where) == ("pinA", 0, 4, "on the car")
    assert (dash.pinned, dash.behind, dash.ahead, dash.where) == ("pinB", 3, 0, "")
    assert info.stale_generated   # dbc/ changed after out/
    [m] = info.mismatches
    assert m.boards == (["vcu"], ["dash"])
    assert m.messages == ["VCU_Launch_Ctrl (CAN-S): only in VCU", "Wheel_Speeds (CAN-S): WHEEL_FR_SPEED differ"]
    assert scan.unlisted == {"lvgl/lvgl": ["dash"]}
