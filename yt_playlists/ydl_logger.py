"""yt-dlp's logger interface, writing to the run log.

Every yt-dlp message becomes a `ytdlp` event tagged with what it concerns:
the folder (or search query) and, when the message names a video, that video
and the Spotify song it was picked for — so one grep on a Spotify id shows
why its download failed.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable

from .run_log import event

_log = logging.getLogger(__name__)

# yt-dlp's message prefix for a video: "[youtube] dQw4w9WgXcQ: ...". A log
# string, not an API; unavailable.py parses the same shape.
_VIDEO_ID_RE = re.compile(r"\[youtube\]\s+([A-Za-z0-9_-]{6,}):")


class YDLLogger:
    def __init__(
        self,
        context: str,
        *,
        on_error: Callable[[str], None] | None = None,
        on_warning: Callable[[str], None] | None = None,
        spotify_by_video: dict[str, str] | None = None,
    ):
        """context: the folder being downloaded, or what is being searched.
        on_error, on_warning: also told about every one.
        spotify_by_video: video id → Spotify track id, for tagging lines."""
        self._context = context
        self._on_error = on_error
        self._on_warning = on_warning
        self._spotify_by_video = spotify_by_video or {}

    def debug(self, msg: str) -> None:
        # yt-dlp routes its ordinary screen output through debug() as well;
        # only its "[debug]" lines are verbose detail worth keeping.
        if msg.startswith("[debug]"):
            self._write(logging.DEBUG, msg)

    def info(self, msg: str) -> None:
        if msg.startswith("[debug]"):
            self._write(logging.DEBUG, msg)

    def warning(self, msg: str) -> None:
        self._write(logging.WARNING, msg)
        if self._on_warning is not None:
            self._on_warning(msg)

    def error(self, msg: str) -> None:
        self._write(logging.ERROR, msg)
        if self._on_error is not None:
            self._on_error(msg)

    def _write(self, level: int, msg: str) -> None:
        about: dict[str, str] = {}
        match = _VIDEO_ID_RE.search(msg)
        if match:
            about["video"] = match.group(1)
            if spotify := self._spotify_by_video.get(match.group(1)):
                about["spotify"] = spotify
        event(_log, "ytdlp", level=level, context=self._context, **about, msg=msg)
