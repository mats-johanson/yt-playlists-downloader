from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass
from pathlib import Path

from .failures import Failure, failure_in
from .run_log import event

_log = logging.getLogger(__name__)

# Parses yt-dlp error log lines like "[youtube] dQw4w9WgXcQ: Video unavailable".
# This is yt-dlp's user-facing log format and has been stable through the
# 202x.x line — but it IS a log string, not an API. If yt-dlp ever changes
# the bracket/colon convention, unavailable videos silently stop being captured.
_VIDEO_ID_RE = re.compile(r"\[youtube\]\s+([A-Za-z0-9_-]{6,}):")
# Of the problems a video itself has (`Failure.VIDEO`), the ones we treat as
# PERMANENT, not transient. The whole point of the persistent ledger is to never
# retry these; mis-tagging a transient failure as permanent is the regression
# to watch for. Add phrases here only if a re-attempt cannot help.
_PERMANENT_DEATH_PHRASES = (
    "account associated with this video has been terminated",
    "removed for violating",                # ToS violation
    "removed by the user",
    "Private video",                        # without cookies — treat as permanent
    "confirm your age",                     # needs a YouTube sign-in, which this tool never has
    "copyright",                            # any phrasing of copyright takedown
    "no longer available",                  # generic but always permanent in practice
)


@dataclass(frozen=True)
class UnavailableVideo:
    """One video that failed in the current run. Identified by playlist + URL only."""
    playlist: str
    url: str


class UnavailableTracker:
    """Thread-safe collector of unavailable videos.

    Two layers of state:
      - **Per-run** (`_entries`): cleared by `reset_run_state()`
        at the start of each run; drives the summary report and the
        downloader's cache eviction. Each entry is also an `unavailable` line
        in the run log.
      - **Persistent** (`_dead_ids` + `dead_videos_file`): survives across runs.
        Once a video lands here, `is_known_dead()` returns True forever, and the
        downloader refuses to attempt re-downloading it. Cleared only by the
        user editing the file.
    """

    def __init__(self, *, dead_videos_file: Path | None = None):
        self.dead_videos_file = dead_videos_file
        self._lock = threading.Lock()
        self._entries: list[UnavailableVideo] = []
        self._dead_ids: set[str] = self._load_dead_ids()

    def _load_dead_ids(self) -> set[str]:
        if not self.dead_videos_file or not self.dead_videos_file.exists():
            return set()
        try:
            return {
                line.strip()
                for line in self.dead_videos_file.read_text(encoding="utf-8").splitlines()
                if line.strip() and not line.startswith("#")
            }
        except OSError:
            return set()

    def reset_run_state(self) -> None:
        """Clear per-run state. Does NOT touch the persistent dead-video ledger."""
        with self._lock:
            self._entries.clear()

    def is_known_dead(self, video_id: str) -> bool:
        with self._lock:
            return video_id in self._dead_ids

    def record_error(self, playlist: str, message: str) -> None:
        if failure_in([message]) is not Failure.VIDEO:
            return

        match = _VIDEO_ID_RE.search(message)
        if not match:
            return
        video_id = match.group(1)

        entry = UnavailableVideo(
            playlist=playlist,
            url=f"https://www.youtube.com/watch?v={video_id}",
        )
        with self._lock:
            self._entries.append(entry)
        event(_log, "unavailable", level=logging.WARNING, folder=playlist, video=video_id)

        if self._is_permanent(message):
            self._mark_dead(video_id)

    def _mark_dead(self, video_id: str) -> None:
        """Add to persistent ledger so the next run skips this video entirely."""
        with self._lock:
            if video_id in self._dead_ids:
                return
            self._dead_ids.add(video_id)
            if self.dead_videos_file is not None:
                self.dead_videos_file.parent.mkdir(parents=True, exist_ok=True)
                with self.dead_videos_file.open("a", encoding="utf-8") as f:
                    f.write(f"{video_id}\n")
        event(_log, "marked-dead", level=logging.WARNING, video=video_id, ledger=self.dead_videos_file)

    @staticmethod
    def _is_permanent(message: str) -> bool:
        lowered = message.lower()
        return any(phrase.lower() in lowered for phrase in _PERMANENT_DEATH_PHRASES)

    def count_for(self, playlist: str) -> int:
        with self._lock:
            return sum(1 for e in self._entries if e.playlist == playlist)

    def entries(self) -> list[UnavailableVideo]:
        with self._lock:
            return list(self._entries)
