"""yt-dlp's logger interface, writing to the run log.

Every yt-dlp message becomes a `ytdlp` event tagged with what it concerns:
the folder (or search query) and, when the message names a video, that video
and the Spotify song it was picked for — so one grep on a Spotify id shows
why its download failed.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from . import uploads
from .run_log import event

_log = logging.getLogger(__name__)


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
        if video_id := uploads.video_id_in_message(msg):
            about["video"] = video_id
            if spotify := self._spotify_by_video.get(video_id):
                about["spotify"] = spotify
        event(_log, "ytdlp", level=level, context=self._context, **about, msg=msg)
