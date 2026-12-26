"""Development environment for a board: clone its repo once, check the toolchain, open it.

The workspace folder for each board is remembered on this PC (Settings.workspaces).
"""

from __future__ import annotations

import base64
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

# What a board's firmware needs to build, and the winget package that provides it on Windows.
TOOLS = [
    ("git", "Git", "Git.Git"),
    ("arm-none-eabi-gcc", "Arm GNU toolchain", "Arm.GnuArmEmbeddedToolchain"),
    ("make", "Make", "ezwinports.make"),
    ("code", "VS Code", "Microsoft.VisualStudioCode"),
]

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass
class Tool:
    command: str
    name: str
    winget: str
    found: bool


def check_tools() -> list[Tool]:
    return [Tool(c, n, w, shutil.which(c) is not None) for c, n, w in TOOLS]


def default_parent() -> Path:
    return Path.home() / "SUFST"


def folder_for(parent: Path, repo: str) -> Path:
    return parent / repo.split("/")[-1]


def is_workspace(path: str | Path | None) -> bool:
    return bool(path) and (Path(path) / ".git").exists()


def clone(repo: str, dest: Path, token: str = "", log=print) -> None:
    """git clone https://github.com/<repo> into dest, using the signed-in token for private repos."""
    git = shutil.which("git")
    if not git:
        raise RuntimeError("Git isn't installed.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = [git]
    if token:  # passed per command, never written into the repo's config
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        cmd += ["-c", f"http.extraHeader=Authorization: Basic {basic}"]
    cmd += ["clone", "--recurse-submodules", f"https://github.com/{repo}.git", str(dest)]
    log(f"Cloning {repo}…")
    out = subprocess.run(cmd, capture_output=True, text=True, creationflags=_NO_WINDOW,
                         env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip().splitlines()[-1] if out.stderr.strip() else "git clone failed")


def install(tool: Tool, log=print) -> None:
    """Install a missing tool with winget (Windows)."""
    winget = shutil.which("winget")
    if not winget:
        raise RuntimeError(f"Install {tool.name} by hand (winget isn't available).")
    log(f"Installing {tool.name}…")
    out = subprocess.run([winget, "install", "-e", "--id", tool.winget, "--silent",
                          "--accept-package-agreements", "--accept-source-agreements"],
                         capture_output=True, text=True, creationflags=_NO_WINDOW)
    if out.returncode != 0:
        raise RuntimeError(f"Couldn't install {tool.name}.")


def open_workspace(path: Path) -> None:
    """Open the folder in VS Code if it's installed, else in the file manager."""
    code = shutil.which("code")
    if code:
        subprocess.Popen([code, str(path)], creationflags=_NO_WINDOW)
    elif sys.platform == "win32":
        os.startfile(path)  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", str(path)])
