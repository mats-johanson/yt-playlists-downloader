"""Per-playlist outcome types.

Lives in its own module to break a would-be cycle between downloader (which
constructs outcomes) and dashboard (which renders them).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from .failures import Failure


class OutcomeReason(StrEnum):
    """Why a playlist's run ended the way it did. Drives summary + dashboard labels."""

    DONE = "done"
    EMPTY = "empty"          # there were new songs, but not one could be downloaded
    GAVE_UP = "gave-up"      # waited as long as a run may; the rest is for the next run
    STOPPED = "stopped"      # by the user
    ERROR = "error"          # this folder only, e.g. its songs couldn't be written to disk


@dataclass(frozen=True)
class PlaylistOutcome:
    name: str
    songs_done: int
    reason: OutcomeReason
    songs_left: int = 0         # still in the queue when the folder ended early
    songs_failed: int = 0       # tried and not gotten, though the video should be fine
    gave_up: Failure | None = None      # what the waiting was for, with GAVE_UP
