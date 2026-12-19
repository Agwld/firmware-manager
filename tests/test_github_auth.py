"""Device-flow sign-in, against a fake GitHub."""

import pytest

from firmware_manager import github_auth


class _Resp:
    def __init__(self, data):
        self.data = data

    def json(self):
        return self.data

    def raise_for_status(self):
        pass


class _Session:
    def __init__(self, answers):
        self.answers = list(answers)

    def post(self, *a, **k):
        return _Resp(self.answers.pop(0))


def test_device_flow_waits_until_approved(monkeypatch):
    monkeypatch.setattr(github_auth, "CLIENT_ID", "abc")
    s = _Session([{"device_code": "d", "user_code": "ABCD-1234", "verification_uri": "https://github.com/login/device",
                   "interval": 5, "expires_in": 900},
                  {"error": "authorization_pending"}, {"error": "slow_down", "interval": 10},
                  {"access_token": "gho_x"}])
    code = github_auth.start(s)
    assert code.user_code == "ABCD-1234"
    waits = []
    assert github_auth.wait_for_token(code, session=s, sleep=waits.append) == "gho_x"
    assert waits == [5, 5, 10]


def test_device_flow_declined(monkeypatch):
    monkeypatch.setattr(github_auth, "CLIENT_ID", "abc")
    code = github_auth.DeviceCode("d", "X", "u", 1, 60)
    with pytest.raises(github_auth.AuthError, match="declined"):
        github_auth.wait_for_token(code, session=_Session([{"error": "access_denied"}]), sleep=lambda s: None)
