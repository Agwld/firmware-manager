"""Which build of the app this is: the git commit and date, not a hand-bumped version number.

CI writes _build.py with the commit it built from. Running from a git checkout reads git
directly. Anything else is a development build.
"""

from __future__ import annotations

import subprocess
from datetime import datetime
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def build_info() -> tuple[str, str]:
    """(short commit, date like '19 Dec 2026'); empty strings when unknown."""
    try:
        from ._build import COMMIT, DATE  # type: ignore[import-not-found]

        return COMMIT[:7], DATE
    except ImportError:
        pass
    try:
        root = Path(__file__).resolve().parent
        out = subprocess.run(["git", "log", "-1", "--format=%h %cs"], cwd=root, capture_output=True, text=True,
                             timeout=3, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        commit, day = out.stdout.split()
        return commit, datetime.strptime(day, "%Y-%m-%d").strftime("%d %b %Y")
    except Exception:
        return "", ""


def build_label() -> str:
    commit, day = build_info()
    if not commit:
        return "Development build"
    return f"Build {commit}" + (f" · {day}" if day else "")
