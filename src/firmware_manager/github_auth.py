"""Sign in to GitHub with the OAuth device flow, so nobody has to make a token by hand.

The app shows a short code, opens github.com/login/device, the user types the code and
approves, and the app receives a token. This needs the Client ID of a GitHub OAuth App
with "Enable Device Flow" ticked. A Client ID is public, so it lives in the code.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass

import requests

# The OAuth App that the app signs in through (Settings > Developer settings > OAuth Apps).
CLIENT_ID = os.environ.get("SUFST_FM_GITHUB_CLIENT_ID", "")
SCOPE = "repo"  # private firmware repos and the shared state repo
DEVICE_URL = "https://github.com/login/device/code"
TOKEN_URL = "https://github.com/login/oauth/access_token"


class AuthError(RuntimeError):
    pass


@dataclass
class DeviceCode:
    device_code: str
    user_code: str
    verification_uri: str
    interval: int
    expires_in: int


def available() -> bool:
    return bool(CLIENT_ID)


def start(session: requests.Session | None = None) -> DeviceCode:
    if not CLIENT_ID:
        raise AuthError("GitHub sign-in isn't set up in this build (no OAuth Client ID).")
    s = session or requests.Session()
    r = s.post(DEVICE_URL, data={"client_id": CLIENT_ID, "scope": SCOPE},
               headers={"Accept": "application/json"}, timeout=15)
    r.raise_for_status()
    d = r.json()
    if "device_code" not in d:
        raise AuthError(d.get("error_description") or d.get("error") or "GitHub refused the sign-in request")
    return DeviceCode(d["device_code"], d["user_code"], d.get("verification_uri", "https://github.com/login/device"),
                      int(d.get("interval", 5)), int(d.get("expires_in", 900)))


def wait_for_token(code: DeviceCode, cancelled=lambda: False, session: requests.Session | None = None,
                   sleep=time.sleep) -> str:
    """Poll until the user approves. Returns the access token."""
    s = session or requests.Session()
    interval = code.interval
    deadline = time.monotonic() + code.expires_in
    while time.monotonic() < deadline:
        sleep(interval)
        if cancelled():
            raise AuthError("Sign-in cancelled")
        r = s.post(TOKEN_URL, data={"client_id": CLIENT_ID, "device_code": code.device_code,
                                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code"},
                   headers={"Accept": "application/json"}, timeout=15)
        d = r.json()
        if "access_token" in d:
            return d["access_token"]
        err = d.get("error")
        if err == "authorization_pending":
            continue
        if err == "slow_down":
            interval = int(d.get("interval", interval + 5))
            continue
        if err == "access_denied":
            raise AuthError("Sign-in was declined on GitHub")
        if err == "expired_token":
            break
        raise AuthError(d.get("error_description") or err or "Sign-in failed")
    raise AuthError("The code expired. Try signing in again.")


def whoami(token: str, session: requests.Session | None = None) -> str:
    s = session or requests.Session()
    r = s.get("https://api.github.com/user", headers={"Authorization": f"Bearer {token}",
                                                      "Accept": "application/vnd.github+json"}, timeout=15)
    r.raise_for_status()
    return r.json().get("login", "")


def from_git(timeout: float = 300) -> str:
    """Get a GitHub token from git's credential helper.

    On Windows, Git for Windows ships Git Credential Manager, which opens a browser
    sign-in the first time and remembers it afterwards. Used when this build has no
    OAuth Client ID, or as the quickest route when git is already signed in.
    """
    import shutil
    import subprocess

    git = shutil.which("git")
    if not git:
        raise AuthError("Install Git for Windows to sign in to GitHub from the app.")
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        out = subprocess.run([git, "credential", "fill"], input="protocol=https\nhost=github.com\n\n",
                             capture_output=True, text=True, timeout=timeout, env=env, creationflags=flags)
    except subprocess.TimeoutExpired:
        raise AuthError("Sign-in timed out. Try again.") from None
    fields = dict(line.split("=", 1) for line in out.stdout.splitlines() if "=" in line)
    token = fields.get("password", "")
    if out.returncode != 0 or not token:
        raise AuthError("GitHub sign-in didn't finish.")
    return token


def sign_in_with_git() -> tuple[str, str]:
    """(token, login) via git's credential helper."""
    token = from_git()
    return token, whoami(token)
