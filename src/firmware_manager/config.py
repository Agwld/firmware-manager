"""Board definitions and user settings."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field
from importlib import resources
from pathlib import Path

import yaml

APP_NAME = "SUFST Firmware Manager"
APP_DIR_NAME = "SUFST-FirmwareManager"


def user_data_dir() -> Path:
    """Per-user folder for settings, history and the download cache."""
    override = os.environ.get("SUFST_FM_HOME")
    if override:
        path = Path(override)
    elif sys.platform == "win32":
        path = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / APP_DIR_NAME
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / APP_DIR_NAME
    else:
        path = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / APP_DIR_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


# --------------------------------------------------------------------------- boards

# Bootloader ids on CAN-S: node n -> CMD 0x7E5 + 2n, RESP CMD + 1 (up to 0x7FE).
CAN_ID_BASE = 0x7E5
CAN_ID_LAST = 0x7FE
RESERVED_CAN_IDS = {0x7E4: "app-level discovery / enter-bootloader trigger"}
CAN_NODE_COUNT = (CAN_ID_LAST - CAN_ID_BASE + 1) // 2  # 13 claimable slots, 0..12


def node_of(tx_id: int, rx_id: int) -> int | None:
    """Slot number for an id pair on the CAN-S scheme, or None if it is off-scheme."""
    for n in range(CAN_NODE_COUNT):
        if can_pair_for_node(n) == (tx_id, rx_id):
            return n
    return None


def can_pair_for_node(n: int) -> tuple[int, int]:
    cmd = CAN_ID_BASE + 2 * n
    return cmd, cmd + 1


@dataclass
class CanIds:
    tx_id: int = 0x7E5  # CMD, PC -> board
    rx_id: int = 0x7E6  # RESP, board -> PC
    extended: bool = False


@dataclass
class Board:
    id: str
    name: str
    repo: str
    description: str = ""
    asset: str = "*.srec"
    mcu: str = ""
    color: str = "#2f80ed"
    can: CanIds = field(default_factory=CanIds)
    connect_mode: int = 0
    image: str = ""  # file name inside user_data_dir()/images
    links: list[str] = field(default_factory=lambda: ["can", "usb"])  # how it can be flashed

    def supports(self, transport: str) -> bool:
        return transport == "stlink" or transport in self.links   # every board has SWD

    @property
    def can_slot(self) -> int | None:
        """CAN-S bootloader slot, or None for custom (off-scheme) ids."""
        return None if self.can.extended else node_of(self.can.tx_id, self.can.rx_id)

    def to_dict(self) -> dict:
        d = {
            "id": self.id, "name": self.name, "description": self.description, "repo": self.repo,
            "asset": self.asset, "mcu": self.mcu, "color": self.color,
        }
        if self.can_slot is not None:
            d["can_slot"] = self.can_slot
        else:
            d["can"] = {"tx_id": self.can.tx_id, "rx_id": self.can.rx_id, "extended": self.can.extended}
        d.update({
            "connect_mode": self.connect_mode,
            "links": list(self.links),
        })
        if self.image:
            d["image"] = self.image
        return d

    def image_path(self) -> Path | None:
        if not self.image:
            return None
        p = images_dir() / self.image
        return p if p.exists() else None

    @staticmethod
    def from_dict(d: dict) -> "Board":
        can = d.get("can") or {}
        if d.get("can_slot") is not None:
            slot = int(d["can_slot"])
            if not 0 <= slot < CAN_NODE_COUNT:
                raise ValueError(f"can_slot {slot} for '{d.get('id')}' is outside 0..{CAN_NODE_COUNT - 1}")
            tx, rx = can_pair_for_node(slot)
            can = {"tx_id": tx, "rx_id": rx, "extended": False}
        return Board(
            id=str(d["id"]),
            name=str(d.get("name", d["id"])),
            repo=str(d["repo"]),
            description=str(d.get("description", "")),
            asset=str(d.get("asset", "*.srec")),
            mcu=str(d.get("mcu", "")),
            color=str(d.get("color", "#2f80ed")),
            can=CanIds(
                tx_id=int(can.get("tx_id", 0x7E5)),
                rx_id=int(can.get("rx_id", 0x7E6)),
                extended=bool(can.get("extended", False)),
            ),
            connect_mode=int(d.get("connect_mode", 0)),
            image=str(d.get("image", "") or ""),
            links=[str(x) for x in (d.get("links") or ["can", "usb"])],
        )


def user_boards_file() -> Path:
    return user_data_dir() / "boards.yaml"


def images_dir() -> Path:
    p = user_data_dir() / "images"
    p.mkdir(parents=True, exist_ok=True)
    return p


def boards_to_text(boards: list[Board]) -> str:
    header = (
        "# Boards on the car, edited by SUFST Firmware Manager.\n"
        "# Every board needs its own CAN tx/rx id pair and connect_mode.\n"
    )
    return header + yaml.safe_dump({"boards": [b.to_dict() for b in boards]}, sort_keys=False)


def boards_from_text(text: str) -> list[Board]:
    data = yaml.safe_load(text) or {}
    boards = [Board.from_dict(b) for b in data.get("boards", [])]
    validate_boards(boards)
    return boards


def save_boards(boards: list[Board], path: Path | None = None) -> None:
    validate_boards(boards)
    Path(path or user_boards_file()).write_text(boards_to_text(boards), encoding="utf-8")


def load_boards(path: Path | None = None) -> list[Board]:
    """Load boards from `path`, else the user's copy, else the built-in file."""
    if path is None:
        candidate = user_boards_file()
        if candidate.exists():
            path = candidate
    if path is not None:
        text = Path(path).read_text(encoding="utf-8")
    else:
        text = resources.files("firmware_manager").joinpath("resources/boards.yaml").read_text(encoding="utf-8")
    return boards_from_text(text)


def validate_boards(boards: list[Board]) -> None:
    seen_ids: set[str] = set()
    seen_can: dict[tuple[int, bool], str] = {}
    for b in boards:
        if b.id in seen_ids:
            raise ValueError(f"Duplicate board id '{b.id}' in boards.yaml")
        seen_ids.add(b.id)
        for cid in (b.can.tx_id, b.can.rx_id):
            if not b.can.extended and cid in RESERVED_CAN_IDS:
                raise ValueError(f"CAN id 0x{cid:X} ({b.name}) is reserved for the "
                                 f"{RESERVED_CAN_IDS[cid]}.")
            key = (cid, b.can.extended)
            if key in seen_can and seen_can[key] != b.id:
                raise ValueError(
                    f"CAN id 0x{cid:X} is used by both '{seen_can[key]}' and '{b.id}'. "
                    "Every board needs its own tx/rx pair."
                )
            seen_can[key] = b.id


# --------------------------------------------------------------------------- settings

# Device names LibOpenBLT understands on Windows. On Linux any SocketCAN interface
# name (can0, slcan0, ...) works. The user can also type a name not in this list.
KNOWN_CAN_DEVICES = [
    ("peak_pcanusb", "PEAK PCAN-USB"),
    ("kvaser_canlib", "Kvaser (CANlib)"),
    ("vector_xldriver", "Vector (XL Driver)"),
    ("ixxat_vcidriver", "IXXAT (VCI)"),
    ("lawicel_canusb", "Lawicel CANUSB"),
    ("can0", "SocketCAN can0 (Linux)"),
]

TRANSPORTS = [
    ("can", "CAN"),
    ("usb", "USB"),
    ("rs232", "Serial"),
    ("net", "OTA"),
    ("stlink", "ST-Link"),
]

# How a history record says a board was programmed: the links, plus one for versions someone
# programmed without the app (an ST-Link from the IDE) and recorded afterwards from the board.
EXTERNAL = "external"
LINK_NAMES = {**dict(TRANSPORTS), EXTERNAL: "Outside the app"}

BACKENDS = [
    ("libopenblt", "LibOpenBLT (built in)"),
    ("simulated", "Simulated (no hardware)"),
]


# The team's shared state repo. Only changeable in developer settings.
DEFAULT_STATE_REPO = "Agwld/sufst-car-state"


def _dpapi(data: bytes, encrypt: bool) -> bytes:
    """Windows DPAPI: encrypt/decrypt with the signed-in Windows account's key."""
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(data, len(data))
    src, out = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), Blob()
    fn = ctypes.windll.crypt32.CryptProtectData if encrypt else ctypes.windll.crypt32.CryptUnprotectData
    if not fn(ctypes.byref(src), None, None, None, None, 0x1, ctypes.byref(out)):   # 0x1: no UI
        raise OSError("DPAPI failed")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def protect(token: str) -> str:
    """The token sealed for this Windows account (base64), or "" where that isn't available:
    settings.json then never holds a usable GitHub token in plain text."""
    if not token or sys.platform != "win32":
        return ""
    import base64
    try:
        return base64.b64encode(_dpapi(token.encode(), True)).decode()
    except Exception:
        return ""


def unprotect(sealed: str) -> str:
    """"" if it can't be opened (e.g. settings copied from another PC): sign in again."""
    if sys.platform != "win32":
        return ""
    import base64
    try:
        return _dpapi(base64.b64decode(sealed), False).decode()
    except Exception:
        return ""


@dataclass
class Settings:
    backend: str = "libopenblt"
    transport: str = "can"
    can_device: str = "peak_pcanusb"
    can_channel: int = 0
    can_bitrate: int = 1000000  # CAN-S on the car runs at 1 Mbit/s
    serial_port: str = "COM1"
    serial_baud: int = 57600
    net_address: str = ""
    net_port: int = 1000
    github_token: str = ""
    github_user: str = ""   # login of the signed-in account, for display
    openblt_dir: str = ""  # folder holding libopenblt.dll; blank = bundled with the app
    include_prereleases: bool = True
    state_repo: str = DEFAULT_STATE_REPO  # shared state repo, owner/name; blank = this PC only
    workspaces: dict = field(default_factory=dict)  # board id -> local dev folder (this PC only)
    developer: bool = False   # shows developer settings (shared repo); click the Settings title 20 times
    state_branch: str = "main"
    timeout_t4_ms: int = 10000
    theme: str = "dark"  # "dark" or "light"
    ota_kind: str = "wifi"  # OTA over "wifi" (TCP to the board) or "cellular" (not available yet)

    @staticmethod
    def path() -> Path:
        return user_data_dir() / "settings.json"

    @classmethod
    def load(cls) -> "Settings":
        p = cls.path()
        if not p.exists():
            return cls()
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return cls()
        known = {k: v for k, v in raw.items() if k in cls.__dataclass_fields__}
        if raw.get("github_token_protected"):
            known["github_token"] = unprotect(raw["github_token_protected"])
        # The simulator is for one run (--simulate), never saved: an old copy saved it, which left
        # that PC in the simulator with no way back from the UI.
        known["backend"] = "libopenblt"
        if not known.get("developer") and not known.get("state_repo"):
            known["state_repo"] = DEFAULT_STATE_REPO  # only developers can turn sharing off or point elsewhere
        return cls(**known)

    def save(self) -> None:
        data = asdict(self)
        data["backend"] = "libopenblt"   # see load(): --simulate lasts one run
        sealed = protect(self.github_token)
        if sealed:   # Windows: only this Windows account can read the GitHub token back
            data["github_token"], data["github_token_protected"] = "", sealed
        self.path().write_text(json.dumps(data, indent=2), encoding="utf-8")
