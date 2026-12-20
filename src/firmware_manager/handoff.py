"""Program a build straight from the IDE: `SUFST-FirmwareManager --program` in a VS Code task.

The command works out which board a folder belongs to (its git remote matches the board's repo)
and which file to program (the newest build in its build folders), then hands that to the app:
the running copy if there is one, else a new one. The app opens the usual program dialog, so
nothing is ever programmed without a click.

Only one copy of the app runs at a time: a second launch brings the first to the front, since
two copies would fight over the CAN adapter.
"""

from __future__ import annotations

import getpass
import json
import re
from dataclasses import dataclass
from pathlib import Path

from .localbuild import _git, latest_build

SERVER = "sufst-firmware-manager-" + re.sub(r"[^A-Za-z0-9]", "", getpass.getuser() or "user")


@dataclass
class Target:
    board_id: str
    file: Path | None       # None: nothing built yet
    workspace: Path | None  # the repo folder, remembered as the board's workspace


def repo_of(folder: Path) -> tuple[Path, str] | None:
    """(git root, "owner/repo") of the folder's origin remote, or None."""
    try:
        root = Path(_git(folder, "rev-parse", "--show-toplevel").strip())
        url = _git(folder, "remote", "get-url", "origin").strip()
    except Exception:
        return None
    m = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?/?$", url)
    return (root, m.group(1)) if m else None


def resolve(boards, target: str | None, cwd: str, file: str | None = None) -> Target | str:
    """Which board and file `--program [target] [--file f]` means. Returns an error to show if
    it can't tell. target: a board id or name, or a folder in a board's repo (default: cwd)."""
    base = Path(cwd)
    by_name = {k.lower(): b for b in boards for k in (b.id, b.name)}
    board, ws = by_name.get((target or "").lower()), None
    if board is None:
        folder = (base / target) if target else base
        if folder.is_file():
            folder = folder.parent
        found = repo_of(folder) if folder.exists() else None
        if found is None:
            return f"{folder} isn't a board's git repo, and no board is called {target!r}." if target else \
                f"{folder} isn't in a git repo with a GitHub remote."
        ws, repo = found
        board = next((b for b in boards if b.repo.lower() == repo.lower()), None)
        if board is None:
            return f"No board uses {repo}. Add it in the app, or check the board's repo."
    path = (base / file) if file else latest_build(ws) if ws else None
    if file and not path.exists():
        return f"{path} doesn't exist."
    return Target(board.id, path, ws)


def request(program: bool, target: str | None, cwd: str, file: str | None) -> bytes:
    """A plain launch just asks the running copy to come to the front."""
    body = {"program": True, "target": target, "cwd": cwd, "file": file} if program else {"show": True}
    return (json.dumps(body) + "\n").encode()


def send(payload: bytes, timeout_ms: int = 1500) -> bool:
    """Give a request to the running app. False if none is running."""
    from PySide6.QtNetwork import QLocalSocket

    sock = QLocalSocket()
    sock.connectToServer(SERVER)
    if not sock.waitForConnected(timeout_ms):
        return False
    sock.write(payload)
    sock.flush()
    ok = sock.bytesToWrite() == 0 or sock.waitForBytesWritten(timeout_ms)
    sock.disconnectFromServer()
    if sock.state() != QLocalSocket.UnconnectedState:
        sock.waitForDisconnected(timeout_ms)
    return ok


def serve(parent, handle) -> object:
    """Listen for requests from later launches; handle(dict) runs on the UI thread."""
    from PySide6.QtNetwork import QLocalServer

    server = QLocalServer(parent)
    if not server.listen(SERVER):
        QLocalServer.removeServer(SERVER)   # left behind by a crash
        server.listen(SERVER)

    def accept():
        while server.hasPendingConnections():
            sock = server.nextPendingConnection()
            buf = bytearray()

            def read(sock=sock, buf=buf):
                buf += bytes(sock.readAll())
                if b"\n" in buf:
                    line = bytes(buf).split(b"\n", 1)[0]
                    try:
                        handle(json.loads(line or b"{}"))
                    except ValueError:
                        handle({})
                    sock.disconnectFromServer()
            sock.readyRead.connect(read)
    server.newConnection.connect(accept)
    return server
