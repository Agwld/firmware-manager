"""Work out whether a board is up to date."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .github import Release
from .history import FlashRecord


class State(Enum):
    UNKNOWN = "unknown"          # releases not loaded (offline, error)
    NEVER_FLASHED = "never"      # no record from this tool yet
    UP_TO_DATE = "ok"
    UPDATE_AVAILABLE = "update"
    LOCAL_BUILD = "local"        # last flash was a file, not a release
    LAST_FLASH_FAILED = "failed"  # last attempt failed, board may be in bootloader


LABELS = {
    State.UNKNOWN: "Unknown",
    State.NEVER_FLASHED: "No record",
    State.UP_TO_DATE: "Up to date",
    State.UPDATE_AVAILABLE: "Update available",
    State.LOCAL_BUILD: "Local build",
    State.LAST_FLASH_FAILED: "Last programming failed",
}

COLORS = {
    State.UNKNOWN: "#6d6d6e",
    State.NEVER_FLASHED: "#6d6d6e",
    State.UP_TO_DATE: "#46d369",
    State.UPDATE_AVAILABLE: "#f5a623",
    State.LOCAL_BUILD: "#a78bfa",
    State.LAST_FLASH_FAILED: "#e50914",
}


@dataclass
class BoardStatus:
    state: State
    current_tag: str | None
    latest_tag: str | None

    @property
    def label(self) -> str:
        return LABELS[self.state]

    @property
    def color(self) -> str:
        return COLORS[self.state]


def latest_release(releases: list[Release] | None) -> Release | None:
    """Newest full release, or the newest prerelease if there are only prereleases."""
    releases = [r for r in releases or [] if getattr(r, "kind", "release") == "release"]  # builds are never "latest"
    if not releases:
        return None
    full = [r for r in releases if not r.prerelease]
    return (full or releases)[0]


def compute_status(current: FlashRecord | None, last_attempt: FlashRecord | None,
                   releases: list[Release] | None) -> BoardStatus:
    latest = latest_release(releases)
    latest_tag = latest.tag if latest else None
    cur_tag = current.tag if current else None

    if last_attempt is not None and not last_attempt.success:
        return BoardStatus(State.LAST_FLASH_FAILED, cur_tag, latest_tag)
    if current is None:
        return BoardStatus(State.NEVER_FLASHED, None, latest_tag)
    if cur_tag and cur_tag.startswith("local:"):
        return BoardStatus(State.LOCAL_BUILD, cur_tag, latest_tag)
    if releases is None:
        return BoardStatus(State.UNKNOWN, cur_tag, None)
    if latest_tag is None or cur_tag == latest_tag:
        return BoardStatus(State.UP_TO_DATE, cur_tag, latest_tag)
    # Flashed something newer than "latest" (e.g. a prerelease)? Still fine.
    tags = [r.tag for r in releases]
    if cur_tag in tags and latest_tag in tags and tags.index(cur_tag) < tags.index(latest_tag):
        return BoardStatus(State.UP_TO_DATE, cur_tag, latest_tag)
    return BoardStatus(State.UPDATE_AVAILABLE, cur_tag, latest_tag)
