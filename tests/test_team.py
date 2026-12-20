from firmware_manager.team import TeamStore, allowed


def test_roles(tmp_path):
    t = TeamStore(tmp_path / "team.json")
    assert t.role_of("anyone") == "admin"   # no list yet: nobody is locked out
    t.loads('{"members": {"@Adam": "admin", "sam": "programmer", "x": "owner"}}')
    assert t.members == {"adam": "admin", "sam": "programmer"}   # unknown roles dropped
    assert t.role_of("ADAM") == "admin" and t.role_of("sam") == "programmer"
    assert t.role_of("jo") == "viewer" and t.role_of("") == "viewer"
    t.save()
    assert TeamStore(tmp_path / "team.json").members == t.members
    assert allowed("programmer", "program") and not allowed("programmer", "admin")
    assert not allowed("viewer", "program") and allowed("admin", "admin")
